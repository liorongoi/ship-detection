"""Runs the heavy part of a network with OpenVINO, for computers without an NVIDIA card.

OpenVINO is much faster than PyTorch on a processor, and faster again on the Intel graphics
that most laptops have. The results are the same as those of PyTorch except for rounding.
The files are made once by `tools/make_fast_models.py`.
"""

from __future__ import annotations

import numpy as np
import openvino
import torch
from torch import Tensor

# Largest difference allowed between Intel graphics and the processor. The values
# themselves reach 24 to 37, and a good driver differs by about 0.0001.
LARGEST_DIFFERENCE = 0.01
PROCESSOR = "CPU"


class FastFeatures:
    """Stands in for `ShipNet.features`.

    `example` is the shape of one tile. Intel graphics are used only after they have given
    the same answer as the processor on a made-up tile, because old drivers can be wrong.
    """

    def __init__(
        self,
        model: bytes,
        weights: bytes,
        example: tuple[int, int, int],
        threads: int | None = None,
        allow_graphics: bool = True,
    ) -> None:
        self._core = openvino.Core()
        self._model = self._core.read_model(model, weights)
        self._threads = threads
        self.device = PROCESSOR
        self._run = self._compile(PROCESSOR)
        if allow_graphics:
            self._try_graphics(example)

    @property
    def on_graphics(self) -> bool:
        return self.device != PROCESSOR

    def _graphics(self) -> list[str]:
        return [
            device
            for device in self._core.available_devices
            if device.startswith("GPU")
            and "intel" in self._core.get_property(device, "FULL_DEVICE_NAME").lower()
        ]

    def _compile(self, device: str) -> openvino.CompiledModel:
        settings: dict[str, str | int] = {
            "PERFORMANCE_HINT": "LATENCY",
            # Less exact numbers would be faster, but they move ships by a pixel.
            "INFERENCE_PRECISION_HINT": "f32",
        }
        if self._threads and device == PROCESSOR:
            settings["INFERENCE_NUM_THREADS"] = self._threads
        return self._core.compile_model(self._model, device, settings)

    def _try_graphics(self, example: tuple[int, int, int]) -> None:
        tile = np.random.default_rng(0).random((1, *example), dtype=np.float32)
        try:
            devices = self._graphics()
            if not devices:
                return
            run = self._compile(devices[0])
            pairs = zip(self._levels(run, tile), self._levels(self._run, tile), strict=True)
            # A comparison with "not a number" is false, so such a result is refused too.
            if all(np.abs(ours - right).max() <= LARGEST_DIFFERENCE for ours, right in pairs):
                self._run, self.device = run, devices[0]
        except RuntimeError:
            return  # the processor stays in use

    @staticmethod
    def _levels(run: openvino.CompiledModel, tile: np.ndarray) -> list[np.ndarray]:
        found = run(tile)
        return [found[i].copy() for i in range(len(found))]

    def _features(self, tile: np.ndarray) -> list[np.ndarray]:
        try:
            return self._levels(self._run, tile)
        except RuntimeError:
            if not self.on_graphics:
                raise
        # The graphics driver failed during a job. The processor finishes it.
        self._run, self.device = self._compile(PROCESSOR), PROCESSOR
        return self._levels(self._run, tile)

    def __call__(self, tiles: Tensor) -> tuple[Tensor, ...]:
        # One tile at a time: it already uses the whole device.
        parts = [self._features(tile[None].numpy()) for tile in tiles]
        return tuple(torch.from_numpy(np.concatenate(level)) for level in zip(*parts, strict=True))
