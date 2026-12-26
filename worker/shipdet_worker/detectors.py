"""The detectors in this release, each behind the shared contract.

Pixel recipes are the published ones: see docs/models.md for where each number
comes from.
"""

from __future__ import annotations

import gzip
import hashlib
from dataclasses import dataclass, replace
from functools import partial
from importlib.resources import files
from pathlib import Path

import numpy as np
import psutil
import torch
from safetensors.torch import load
from shipdet_contracts.detector import DetectorDescription, RawDetection, Satellite, WeightsFile
from torch import Tensor
from torch.nn.functional import avg_pool2d

from .descriptions import FAST_WEIGHTS, LANDSAT, SENTINEL_1, SENTINEL_2
from .fast import FastFeatures
from .nets import ShipClassifier, ShipNet
from .scenes import Pixels


class ModelError(Exception):
    """A model cannot be used. The message is written for the operator."""


def read_approved(folder: Path, file: WeightsFile) -> bytes:
    """Reads a model file only if it is exactly the approved one (SEC-4)."""
    path = folder / file.name
    if not path.is_file():
        raise ModelError(f"The model file {file.name} is missing. Install the model package.")
    data = path.read_bytes()
    # The checked bytes are the loaded bytes, so the file cannot change in between.
    if hashlib.sha256(data).hexdigest() != file.sha256:
        raise ModelError(f"The model file {file.name} is not the approved one and was not loaded.")
    return data


def load_weights(folder: Path, file: WeightsFile) -> dict[str, Tensor]:
    return load(read_approved(folder, file))


@dataclass(frozen=True)
class LearnedPart:
    """What the operator's own training made of the last parts of a detector (DET-9)."""

    folder: str
    file: str
    sha256: str
    version: str


# The names of its weights begin with these. The backbone, nine tenths of a detector, stays.
LEARNED = ("fpn.", "rpn.", "roi_heads.")


class SkylightDetector:
    description: DetectorDescription
    # Set when OpenVINO does the heavy part, on the processor or on Intel graphics.
    fast: FastFeatures | None = None

    def __init__(self, net: ShipNet, models: Path, device: torch.device) -> None:
        net.load_state_dict(load_weights(models, self.description.weights[0]))
        self.device = device
        self.net = net.eval().to(device)

    def use(self, learned: LearnedPart) -> None:
        """Puts the operator's own training in the place of the published last parts."""
        weights = load_weights(Path(learned.folder), WeightsFile(learned.file, learned.sha256))
        wanted = {k: v.shape for k, v in self.net.state_dict().items() if k.startswith(LEARNED)}
        if {name: value.shape for name, value in weights.items()} != wanted:
            raise ModelError("The trained version does not belong to this detector.")
        self.net.load_state_dict(weights, strict=False)
        # Kept with the results. It also stops a job from going on with another detector.
        self.description = replace(self.description, version=learned.version)

    def prepare(self, pixels: Pixels) -> Tensor:
        raise NotImplementedError

    def may_hold_ship(self, pixels: Pixels) -> bool:
        """A quick look that saves running the model on tiles that cannot hold a ship."""
        return True

    def speed_up(self, models: Path, threads: int | None, allow_graphics: bool) -> None:
        """Hands the heavy part to OpenVINO if its weights are in the model package."""
        name = self.description.name
        weights = FAST_WEIGHTS[name]
        if not (models / weights.name).is_file():
            return
        network = files(__package__).joinpath("networks", f"{name}.xml.gz").read_bytes()
        side = self.description.tile_size
        self.fast = FastFeatures(
            gzip.decompress(network),
            read_approved(models, weights),
            (self.net.dates * self.net.channels, side, side),
            threads,
            allow_graphics,
        )
        # PyTorch waits for all its threads, so with one for every core it stalls for
        # seconds whenever another thread, such as the one reading the image, needs a core.
        half = max(1, (psutil.cpu_count(logical=False) or 2) // 2)
        torch.set_num_threads(min(half, torch.get_num_threads()))
        # OpenVINO has its own copy of these weights.
        self.net.backbone = self.net.fpn = None

    @torch.inference_mode()
    def predict(self, tiles: Tensor) -> list[list[RawDetection]]:
        found = []
        if self.fast:
            results = self.net.ships(tiles, self.fast(tiles))
        else:
            results = self.net(tiles.to(self.device, non_blocking=True))
        for result in results:
            boxes, scores = result["boxes"].cpu().tolist(), result["scores"].cpu().tolist()
            found.append(
                [
                    RawDetection((x1 + x2) / 2, (y1 + y2) / 2, score, (x1, y1, x2, y2))
                    for (x1, y1, x2, y2), score in zip(boxes, scores, strict=True)
                ]
            )
        return found


class Sentinel1Detector(SkylightDetector):
    description = SENTINEL_1

    # Smallest brightness of a spot, against the sea around it, that is worth a look.
    # The weakest of 1142 detections in the test images measured 1.99.
    quiet_below = 1.95

    def __init__(self, models: Path, device: torch.device) -> None:
        super().__init__(ShipNet(channels=2, dates=2, fpn_channels=256), models, device)

    def may_hold_ship(self, pixels: Pixels) -> bool:
        """False for open sea without a single bright spot in either polarisation."""
        image = torch.from_numpy(pixels[:2])[None]
        smooth = partial(avg_pool2d, stride=1, count_include_pad=False)
        spot = smooth(image, 3, padding=1)
        # The sea changes slowly, so averages of 32-pixel blocks describe it well enough.
        sea = smooth(avg_pool2d(image, 32), 3, padding=1).clamp(min=1)
        sea = sea.repeat_interleave(32, dim=2).repeat_interleave(32, dim=3)
        return bool((spot > self.quiet_below * sea).any())

    def prepare(self, pixels: Pixels) -> Tensor:
        """Takes VV and VH of the image, then VV and VH of the earlier one if there is one."""
        if len(pixels) == 2:
            # An empty earlier image finds as many ships, with more false alarms. Repeating
            # the image itself would make the model take every ship for a fixed object.
            pixels = np.concatenate([pixels, np.zeros_like(pixels)])
        return torch.from_numpy(np.clip(pixels / 250, 0, 4))


class Sentinel2Detector(SkylightDetector):
    description = SENTINEL_2
    _scale = np.array([3000] * 3 + [8160] * 6, dtype=np.float32)[:, None, None]

    def __init__(self, models: Path, device: torch.device) -> None:
        super().__init__(ShipNet(channels=9), models, device)

    def prepare(self, pixels: Pixels) -> Tensor:
        return torch.from_numpy(np.clip(pixels / self._scale, 0, 1))


class LandsatDetector(SkylightDetector):
    """A detector, then a second look that removes things that are not ships."""

    description = LANDSAT
    check_cutoff = 0.85
    # Better detections skip the second look, which would drop one in four real ships
    # (docs/models.md).
    sure_above = 0.9
    crop_size = 32

    def __init__(self, models: Path, device: torch.device) -> None:
        super().__init__(ShipNet(channels=7), models, device)
        checker = ShipClassifier()
        checker.load_state_dict(load_weights(models, self.description.weights[1]))
        self.checker = checker.eval().to(device)

    def prepare(self, pixels: Pixels) -> Tensor:
        # The models were trained on 8-bit copies, so round down as those did.
        eight_bit = np.clip((pixels - 5000) * (255 / 12000), 0, 255).astype(np.uint8)
        return torch.from_numpy(eight_bit.astype(np.float32) / 255)

    @torch.inference_mode()
    def check(self, crops: Tensor) -> list[float]:
        """Probability of a ship for prepared crops, in the detector's band order."""
        panchromatic_first = crops[:, [6, 0, 1, 2, 3, 4, 5]]
        return self.checker(panchromatic_first.to(self.device)).cpu().tolist()


def load_detector(
    satellite: Satellite,
    models: Path,
    device: torch.device,
    threads: int | None = None,
    fast: bool = True,
    allow_graphics: bool = True,
    learned: LearnedPart | None = None,
) -> SkylightDetector:
    detector: SkylightDetector
    if satellite == Satellite.SENTINEL_1:
        detector = Sentinel1Detector(models, device)
    elif satellite == Satellite.SENTINEL_2:
        detector = Sentinel2Detector(models, device)
    else:
        detector = LandsatDetector(models, device)
    if learned:
        detector.use(learned)
        fast = False  # OpenVINO's copy holds a part that has learned since
    if fast and device.type == "cpu":
        detector.speed_up(models, threads, allow_graphics)
    return detector
