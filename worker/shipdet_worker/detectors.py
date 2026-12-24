"""The detectors in this release, each behind the shared contract.

Pixel recipes are the published ones: see docs/models.md for where each number
comes from.
"""

from __future__ import annotations

import gzip
import hashlib
from functools import partial
from importlib.resources import files
from pathlib import Path

import numpy as np
import psutil
import torch
from safetensors.torch import load
from shipdet_contracts.detector import (
    DetectorDescription,
    EarlierImage,
    RawDetection,
    Satellite,
    WeightsFile,
)
from torch import Tensor
from torch.nn.functional import avg_pool2d

from .fast import FastFeatures
from .nets import ShipClassifier, ShipNet
from .scenes import Pixels

APACHE = "Apache-2.0"
SKYLIGHT = "https://github.com/allenai/rslearn_projects"

SENTINEL_1 = DetectorDescription(
    name="skylight-s1",
    version="20261107",
    satellites=(Satellite.SENTINEL_1,),
    products=("IW_GRDH",),
    bands=("VV", "VH"),
    pixel_size_m=10,
    tile_size=512,
    overlap=64,
    score_cutoff=0.7,
    smallest_ship_m=25,
    weights=(
        WeightsFile(
            "skylight-s1.safetensors",
            "c6b73ac4e867e5431f27d1a490244f46ec38da2be2cd1a16022d93f2e3793900",
        ),
    ),
    licence=APACHE,
    source=SKYLIGHT,
    # Trained on images 30 to 90 days older, and used by its makers with 30 to 60.
    earlier_image=EarlierImage(
        ideal_age_days=60, oldest_days=90, newest_days=30, same_orbit_direction=True
    ),
)
SENTINEL_2 = DetectorDescription(
    name="skylight-s2",
    version="20250213",
    satellites=(Satellite.SENTINEL_2,),
    products=("MSIL1C",),
    bands=("B04", "B03", "B02", "B05", "B06", "B07", "B08", "B11", "B12"),
    pixel_size_m=10,
    tile_size=512,
    overlap=64,
    score_cutoff=0.8,
    smallest_ship_m=15,
    weights=(
        WeightsFile(
            "skylight-s2.safetensors",
            "3928406819f9360e7984d737b9d929d83427814c5983d70d2015b0793c113dd1",
        ),
    ),
    licence=APACHE,
    source=SKYLIGHT,
)
LANDSAT = DetectorDescription(
    name="skylight-landsat",
    version="20240924",
    satellites=(Satellite.LANDSAT_8, Satellite.LANDSAT_9),
    products=("L1TP", "L1GT", "L1GS"),
    bands=("B2", "B3", "B4", "B5", "B6", "B7", "B8"),
    pixel_size_m=15,
    tile_size=512,
    overlap=64,
    score_cutoff=0.7,
    smallest_ship_m=30,
    weights=(
        WeightsFile(
            "skylight-landsat.safetensors",
            "9f295258c97785e7e0acc36320cfdba894d3d4ff6ec1a943c34d59bcce29abc1",
        ),
        WeightsFile(
            "skylight-landsat-check.safetensors",
            "a1380a4072483f7d4a63784c3ea5be78e6fea5b163756e1424a061af7cd007d7",
        ),
    ),
    licence=APACHE,
    source=SKYLIGHT,
)
DESCRIPTIONS = (SENTINEL_1, SENTINEL_2, LANDSAT)

# The weights above in OpenVINO's form, made by tools/make_fast_models.py. They belong
# to the network descriptions in the folder `networks`.
FAST_WEIGHTS = {
    "skylight-s1": WeightsFile(
        "skylight-s1-cpu.bin", "1641fd14f40d9d1e72c1883e0311f87ca3edfa731a45dfc9423eacb6c441bffd"
    ),
    "skylight-s2": WeightsFile(
        "skylight-s2-cpu.bin", "89734f8e6aeaa0b2462585019673f77365372ca6f809e6d588a2ccf80446637f"
    ),
    "skylight-landsat": WeightsFile(
        "skylight-landsat-cpu.bin",
        "210829fc530b95898d198a311f2fba019e198d65d6202abcc3b81475d72cb074",
    ),
}


class ModelError(Exception):
    """A model cannot be used. The message is written for the operator."""


def describe(satellite: Satellite) -> DetectorDescription:
    return next(d for d in DESCRIPTIONS if satellite in d.satellites)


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


class SkylightDetector:
    description: DetectorDescription
    # Set when OpenVINO does the heavy part, on the processor or on Intel graphics.
    fast: FastFeatures | None = None

    def __init__(self, net: ShipNet, models: Path, device: torch.device) -> None:
        net.load_state_dict(load_weights(models, self.description.weights[0]))
        self.device = device
        self.net = net.eval().to(device)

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
    def work_ahead(self, tiles: Tensor) -> tuple[Tensor, ...] | None:
        """Does the heavy part early, while the processor looks for ships in other tiles.

        Only with Intel graphics: without them, both parts would compete for the processor.
        """
        return self.fast(tiles) if self.fast and self.fast.on_graphics else None

    @torch.inference_mode()
    def predict(
        self, tiles: Tensor, maps: tuple[Tensor, ...] | None = None
    ) -> list[list[RawDetection]]:
        """`maps` is what `work_ahead` gave for these tiles."""
        found = []
        if self.fast:
            results = self.net.ships(tiles, maps or self.fast(tiles))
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
) -> SkylightDetector:
    detector: SkylightDetector
    if satellite == Satellite.SENTINEL_1:
        detector = Sentinel1Detector(models, device)
    elif satellite == Satellite.SENTINEL_2:
        detector = Sentinel2Detector(models, device)
    else:
        detector = LandsatDetector(models, device)
    if fast and device.type == "cpu":
        detector.speed_up(models, threads, allow_graphics)
    return detector
