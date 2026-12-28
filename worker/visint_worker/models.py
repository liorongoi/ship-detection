"""Runs a model file (ONNX), so that a plug-in needs only the file and its settings.

OpenVINO runs it on the processor or on Intel graphics. An NVIDIA card is used if the package
`onnxruntime-gpu` is installed beside the app.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Iterator, Sequence
from importlib.util import find_spec

import numpy as np
import openvino
import torch
from numpy.typing import NDArray
from rasterio.features import rasterize, shapes
from shapely.geometry import shape as as_shape
from visint_contracts.detector import Outline, RawDetection
from visint_contracts.plugin import Model

from .plugins import ModelError, Piece, Setup
from .tiling import around

PROCESSOR = "CPU"
# Of the largest value in the answer. A good driver differs from the processor by far less.
LARGEST_DIFFERENCE = 0.001
LOWEST_SCORE = 0.05
SMALLEST_AREA = 4  # pixels
OVERLAPS = 0.5  # share of two boxes from which on they are one target


class ModelFile:
    at_once = 1  # one tile already uses the whole device

    def __init__(self, setup: Setup, classes: tuple[str, ...]) -> None:
        self._setup, self._classes = setup, classes
        self._about: Model = setup.detector.run
        self._content = self._checked()
        self.ran_on = "Processor"
        bands = len(setup.detector.bands) * (2 if setup.detector.earlier_image else 1)
        self._shape = (1, bands, setup.detector.tile_size, setup.detector.tile_size)
        try:
            self._run = self._on_card() or self._on_openvino()
        except RuntimeError as error:
            raise ModelError(
                f"The model file {self._about.file} cannot be used: {str(error).splitlines()[0]}"
            ) from error

    def _checked(self) -> bytes:
        """The file, read once and compared with its checksum before anything uses it (SEC-4)."""
        try:
            content = (self._setup.folder / self._about.file).read_bytes()
        except OSError as error:
            raise ModelError(f"The model file {self._about.file} is missing.") from error
        if hashlib.sha256(content).hexdigest() != self._about.sha256:
            raise ModelError(f"The model file {self._about.file} is not the approved one.")
        return content

    # ---- where it runs ----

    def _on_card(self) -> Callable | None:
        if self._setup.device.type != "cuda" or find_spec("onnxruntime") is None:
            return None
        import onnxruntime

        if "CUDAExecutionProvider" not in onnxruntime.get_available_providers():
            return None
        session = onnxruntime.InferenceSession(self._content, providers=["CUDAExecutionProvider"])
        if "CUDAExecutionProvider" not in session.get_providers():
            return None
        name = session.get_inputs()[0].name
        self.ran_on = torch.cuda.get_device_name(self._setup.device)
        return lambda pixels: session.run(None, {name: pixels})

    def _on_openvino(self) -> Callable:
        core = openvino.Core()
        model = core.read_model(self._content)
        if len(model.inputs) != 1:
            raise ModelError(f"The model file {self._about.file} needs more than one input.")
        model.reshape(self._shape)
        settings: dict = {
            "PERFORMANCE_HINT": "LATENCY",
            "INFERENCE_PRECISION_HINT": "f32",  # the same numbers on every computer
        }

        def compiled(device: str) -> Callable:
            limit = {"INFERENCE_NUM_THREADS": self._setup.threads}
            limited = device == PROCESSOR and self._setup.threads
            ready = core.compile_model(model, device, settings | (limit if limited else {}))
            count = len(ready.outputs)

            def run(pixels: NDArray) -> list[NDArray]:
                found = ready(pixels)
                return [found[n].copy() for n in range(count)]

            return run

        self._processor = compiled(PROCESSOR)
        return (self._setup.allow_graphics and self._graphics(core, compiled)) or self._processor

    def _graphics(self, core: openvino.Core, compiled: Callable) -> Callable | None:
        """Intel graphics, if they give the same as the processor. Old drivers can be wrong."""
        try:
            for device in core.available_devices:
                if not device.startswith("GPU") or (
                    "intel" not in core.get_property(device, "FULL_DEVICE_NAME").lower()
                ):
                    continue
                run = compiled(device)
                test = np.random.default_rng(0).random(self._shape, np.float32)
                if all(
                    ours.shape == right.shape
                    and np.abs(ours - right).max(initial=0)
                    <= LARGEST_DIFFERENCE * max(1, np.abs(right).max(initial=0))
                    for ours, right in zip(run(test), self._processor(test), strict=True)
                ):
                    self.ran_on = "Intel graphics"
                    return run
        except RuntimeError:
            pass  # the processor stays in use
        return None

    # ---- one tile ----

    def _prepared(self, pixels: NDArray[np.float32]) -> NDArray[np.float32]:
        about = self._about
        if about.most is not None:
            pixels = np.minimum(pixels, about.most)
        low, high = (
            np.array(values, np.float32)[:, None, None] for values in (about.subtract, about.divide)
        )
        return ((pixels - low) / high)[None].astype(np.float32)

    def _answer(self, pixels: NDArray[np.float32]) -> list[NDArray]:
        try:
            return self._run(pixels)
        except RuntimeError:
            if self.ran_on != "Intel graphics":
                raise
        # The graphics driver failed during a job. The processor finishes it.
        self._run, self.ran_on = self._processor, "Processor"
        return self._run(pixels)

    def find(self, tiles: Sequence[Piece]) -> list[list[RawDetection]]:
        read = {"boxes": self._boxes, "yolo": self._yolo, "mask": self._mask}[self._about.output]
        try:
            return [read(self._answer(self._prepared(piece.pixels))) for piece in tiles]
        except (IndexError, ValueError) as error:
            raise ModelError(
                f"The answer of the model file {self._about.file} does not have the shape of "
                f'"{self._about.output}".'
            ) from error

    def _kind(self, number: int) -> str | None:
        return self._classes[number] if self._classes else None

    def _boxes(self, answer: list[NDArray]) -> list[RawDetection]:
        corners = answer[0].reshape(-1, 4)
        scores = answer[1].reshape(-1)
        kinds = answer[2].reshape(-1).astype(int) if self._classes else np.zeros(len(scores), int)
        return self._best(corners, scores, kinds)

    def _yolo(self, answer: list[NDArray]) -> list[RawDetection]:
        [table] = answer[0]
        x, y, wide, high = table[:4]
        corners = np.stack([x - wide / 2, y - high / 2, x + wide / 2, y + high / 2], axis=1)
        return self._best(corners, table[4:].max(axis=0), table[4:].argmax(axis=0))

    def _best(self, corners: NDArray, scores: NDArray, kinds: NDArray) -> list[RawDetection]:
        """Drops boxes that mostly cover a better one of the same class."""
        if not len(corners) == len(scores) == len(kinds):
            raise ValueError("as many boxes as scores")
        kept: list[int] = []
        for n in np.argsort(-scores, kind="stable").tolist():
            if not scores[n] > LOWEST_SCORE:
                break
            others = [k for k in kept if kinds[k] == kinds[n]]
            if not others or _overlap(corners[n], corners[others]).max() < OVERLAPS:
                kept.append(n)
        return [
            RawDetection(
                float(corners[n][0] + corners[n][2]) / 2,
                float(corners[n][1] + corners[n][3]) / 2,
                min(float(scores[n]), 1.0),
                tuple(corners[n].tolist()),
                self._kind(int(kinds[n])),
            )
            for n in kept
        ]

    def _mask(self, answer: list[NDArray]) -> list[RawDetection]:
        about = self._about
        [values] = answer[0].astype(np.float32)
        if about.activation == "sigmoid":
            values = 1 / (1 + np.exp(-values))
        elif about.activation == "softmax":
            powers = np.exp(values - values.max(axis=0))
            values = powers / powers.sum(axis=0)
        if values.shape[1:] != self._shape[2:]:
            raise ValueError("a mask as large as the tile")
        first = int(about.background)
        if len(values) - first != max(1, len(self._classes)):
            raise ValueError("one layer for each class")
        best = values.argmax(axis=0)
        found = []
        for layer in range(first, len(values)):
            here = (best == layer) & (values[layer] >= about.threshold)
            for outline, score in areas(here, values[layer]):
                find = RawDetection(0, 0, score, kind=self._kind(layer - first))
                found.append(around(find, outline))
        return found


def _overlap(box: NDArray, others: NDArray) -> NDArray:
    low, high = np.maximum(box[:2], others[:, :2]), np.minimum(box[2:], others[:, 2:])
    shared = np.clip(high - low, 0, None).prod(axis=1)
    sizes = (others[:, 2:] - others[:, :2]).prod(axis=1) + (box[2:] - box[:2]).prod()
    return shared / np.maximum(sizes - shared, 1e-6)


def areas(mask: NDArray[np.bool_], chance: NDArray) -> Iterator[tuple[Outline, float]]:
    """The outline of each connected area of a mask, and the mean chance inside it."""
    found = [shape for shape, _ in shapes(mask.astype("uint8"), mask=mask)]
    if not found:
        return
    numbers = rasterize(
        [(shape, n) for n, shape in enumerate(found, 1)], out_shape=mask.shape, dtype="int32"
    ).ravel()
    sizes = np.bincount(numbers, minlength=len(found) + 1)
    sums = np.bincount(numbers, chance.ravel(), minlength=len(found) + 1)
    for n, shape in enumerate(found, 1):
        if sizes[n] < SMALLEST_AREA:
            continue
        # Smooths the steps of the pixels, by less than one pixel.
        area = as_shape(shape).simplify(0.75)
        if area.area:
            rings = (area.exterior, *area.interiors)
            yield tuple(tuple(ring.coords) for ring in rings), float(sums[n] / sizes[n])
