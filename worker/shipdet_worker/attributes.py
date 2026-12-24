"""Estimates what a detected ship is like: length, width, course, speed and type (DET-8).

The networks were trained by Skylight on ships whose AIS reports are known. They see a square
of 1.28 km around the ship, so they also use its wake, and for Sentinel-2 the small shift
between colour bands. This is a self-contained version of the published models; see NOTICE.
"""

from __future__ import annotations

import math
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import torch
from numpy.typing import NDArray
from shipdet_contracts.detector import Satellite, WeightsFile
from torch import Tensor, nn

from .bands import Movement, Strips, movement
from .detectors import load_weights
from .land import LandMap
from .nets import BACKBONE_CHANNELS, swin_features
from .products import Product
from .radar import Radar
from .scenes import Scene, footprint
from .surf import Shore, shore_near
from .tiling import Tile
from .wakes import RADAR_SIDE, SIDE_PIXELS, find_radar_wake, find_wake

Place = tuple[float, float]  # column and row
CROP = 128
TYPES = (
    "cargo",
    "tanker",
    "passenger",
    "service",
    "tug",
    "pleasure",
    "fishing",
    "enforcement",
    "sar",
)
OUTPUTS = {"length": 1, "width": 1, "speed": 1, "heading_x": 1, "heading_y": 1, "ship_type": 9}


@dataclass(frozen=True)
class Description:
    length_m: float
    width_m: float
    speed_kn: float
    heading_deg: float
    ship_type: str
    type_score: float


class Answer(nn.Module):
    """One question about the ship, answered from the coarsest feature map."""

    def __init__(self, channels: int, outputs: int) -> None:
        super().__init__()
        self.look = nn.Conv2d(channels, 128, 3, padding=1)
        self.think = nn.Sequential(nn.Linear(128, 512), nn.ReLU(), nn.Linear(512, 512), nn.ReLU())
        self.answer = nn.Linear(512, outputs)

    def forward(self, features: Tensor) -> Tensor:
        return self.answer(self.think(torch.relu(self.look(features)).amax(dim=(2, 3))))


class DescribeNet(nn.Module):
    """`neck` is the coarsest level of a feature pyramid, which the Sentinel-2 model has."""

    def __init__(self, channels: int, neck: int | None) -> None:
        super().__init__()
        deepest = BACKBONE_CHANNELS[-1]
        self.backbone = swin_features(channels)
        self.neck = (
            nn.Sequential(nn.Conv2d(deepest, neck, 1), nn.Conv2d(neck, neck, 3, padding=1))
            if neck
            else nn.Identity()
        )
        self.answers = nn.ModuleDict({k: Answer(neck or deepest, n) for k, n in OUTPUTS.items()})

    def forward(self, crops: Tensor) -> dict[str, Tensor]:
        features = self.neck(self.backbone(crops).permute(0, 3, 1, 2))
        return {name: answer(features) for name, answer in self.answers.items()}


# Bands, the size of the neck, and what the pixel values are divided by.
SETTINGS = {Satellite.SENTINEL_1: (2, None, 250.0), Satellite.SENTINEL_2: (9, 128, 10_000.0)}
WEIGHTS = {
    Satellite.SENTINEL_1: WeightsFile(
        "skylight-s1-describe.safetensors",
        "69d3c2a8b7d3b150b79ac8882015aa84a50784e98b6ea89c93fef11d7af5e89d",
    ),
    Satellite.SENTINEL_2: WeightsFile(
        "skylight-s2-describe.safetensors",
        "1c8ec6aef8fbb9de7ba30df55cefd2e4a5c51135e9e50c9ac7a8519fe6d37506",
    ),
}


class Describer:
    def __init__(self, satellite: Satellite, models: Path, device: torch.device) -> None:
        channels, neck, self._scale = SETTINGS[satellite]
        self._optical = satellite == Satellite.SENTINEL_2
        self.net = DescribeNet(channels, neck)
        self.net.load_state_dict(load_weights(models, WEIGHTS[satellite]))
        self.net.eval().to(device)
        self.device = device

    def crop(self, scene: Scene, column: float, row: float) -> Tensor:
        corner = (int(column) - CROP // 2, int(row) - CROP // 2)
        pixels = scene.look(Tile(*corner, CROP)) / self._scale
        return torch.from_numpy(np.clip(pixels, 0, 1) if self._optical else pixels)

    @torch.inference_mode()
    def describe(self, crops: Tensor) -> list[Description]:
        found = {k: v.float().cpu() for k, v in self.net(crops.to(self.device)).items()}
        kinds = torch.softmax(found["ship_type"], dim=1)
        # The networks learned hundreds of metres and of knots, and angles from the east.
        angles = torch.rad2deg(torch.atan2(found["heading_y"], found["heading_x"]))
        return [
            Description(
                length_m=max(1.0, 100 * found["length"][n].item()),
                width_m=max(1.0, 100 * found["width"][n].item()),
                speed_kn=max(0.0, 100 * found["speed"][n].item()),
                heading_deg=math.fmod(450 - angles[n].item(), 360),
                ship_type=TYPES[int(kinds[n].argmax())],
                type_score=kinds[n].max().item(),
            )
            for n in range(len(crops))
        ]


def available(satellite: Satellite, models: Path) -> bool:
    return satellite in WEIGHTS and (models / WEIGHTS[satellite].name).is_file()


# Measured on the anchorage and the traffic lanes off Fujairah (docs/models.md).
MOVING_ABOVE_KN = 3.0  # estimated by the network, which gives anchored ships about 0.3
SHIFTING_ABOVE_KN = 4.5  # measured between the colours
STEADY_BELOW_KN = 3.5
STEADY_ERROR_M = 1.0
CLEAR_ABOVE = 3.3  # knots for each metre of disagreement between the colours
SURE_OF_TYPE = 0.5
# The hull and the bridge of a large ship differ in colour, which looks like a movement along it.
# Of 41 ships longer than this that seemed to move by their colours, the network gave 35 less
# than 1 knot, and nearly all of these lay at anchor. It gave the other six 3 knots or more.
LARGE_M = 60
STILL_BELOW_KN = 1.0
# A cloud or an aircraft seems to fly along the track of the satellite, because it is high.
HIGH_ABOVE_KN = 18
TRACK_DEG, TRACK_WIDTH_DEG = 8, 15
NEAR_SHORE_M, BESIDE_BEACH_DEG = 1000, 20  # WAK-9
BATCH = 8


def describe_ships(
    scene: Scene,
    product: Product,
    models: Path,
    device: torch.device,
    places: list[Place],
    land: LandMap | None = None,
) -> Iterator[list[dict]]:
    """What to record about the ships at these pixels, a few at a time."""
    describer = Describer(product.satellite, models, device)
    strips = Strips(product, scene) if product.satellite == Satellite.SENTINEL_2 else None
    wakes = Wakes(scene, product, land)
    for start in range(0, len(places), BATCH):
        some = places[start : start + BATCH]
        crops = torch.stack([describer.crop(scene, *place) for place in some])
        records = []
        for about, place in zip(describer.describe(crops), some, strict=True):
            record = _record(about, movement(scene, strips, *place) if strips else None)
            if record["motion"] == "moving":
                wakes.add(record, *place)
            records.append(record)
        yield records


class Wakes:
    """Adds the wake of a moving ship, if it can be seen."""

    def __init__(self, scene: Scene, product: Product, land: LandMap | None) -> None:
        self.scene, self.land = scene, land
        self.pixel_m = abs(scene.transform.a)
        self.radar = None
        if product.satellite == Satellite.SENTINEL_1 and product.orbit_direction:
            ring = footprint(product)["coordinates"][0]
            self.radar = Radar.of(ring, product.orbit_direction == "ASCENDING")

    def add(self, record: dict, column: float, row: float) -> None:
        size = RADAR_SIDE if self.radar else SIDE_PIXELS
        corner = (int(column) - size // 2, int(row) - size // 2)
        pixels = self.scene.look(Tile(*corner, size))
        pixels = pixels[0] if self.radar else pixels[:3].mean(axis=0)
        lon, lat = self.scene.lonlat(column, row)
        place = column - corner[0], row - corner[1]
        shore = None
        if self.land:
            pixels, shore = self._without_land(pixels, lon, lat, place)
        if self.radar:
            ahead = -self.radar.shift(lon, lat, record["speed"], record["heading"])
            track = math.radians(self.radar.track)
            gap = ahead * math.sin(track), ahead * math.cos(track)
            wake = find_radar_wake(
                pixels,
                *place,
                self.pixel_m,
                record["heading"],
                gap,
                self.radar.track,
                both=_along(shore, record["heading"]),
            )
        elif _along(shore, record["heading"]):
            return  # most likely surf (WAK-9)
        else:
            wake = find_wake(pixels, *place, self.pixel_m, record["length"], record["heading"])
        if wake:
            ends = [value + corner[n % 2] for n, value in enumerate(wake.line)]
            line = [*self.scene.lonlat(*ends[:2]), *self.scene.lonlat(*ends[2:])]
            record |= {"wake": [*line, wake.confidence], "motion_by": "wake"}

    def _without_land(
        self, pixels: NDArray, lon: float, lat: float, place: Place
    ) -> tuple[NDArray, Shore | None]:
        half = pixels.shape[0] // 2
        try:
            ground = self.land.grid(lon, lat, (half + 1) * self.pixel_m, self.pixel_m)
        except KeyError:  # no coastline known here
            return pixels, None
        if not ground.any():
            return pixels, None
        # The ship is in the middle of the ground, and at `place` in the picture.
        rows = np.arange(pixels.shape[0]) - int(place[1]) + ground.shape[0] // 2
        columns = np.arange(pixels.shape[1]) - int(place[0]) + ground.shape[1] // 2
        ground = ground[np.ix_(rows, columns)]
        return np.where(ground, np.nan, pixels), shore_near(self.land, lon, lat)


def _along(shore: Shore | None, heading: float) -> bool:
    """Whether a wake here would run beside the beach, as breaking waves do."""
    if shore is None or shore.direction is None or shore.distance_m > NEAR_SHORE_M:
        return False
    return abs((heading - shore.direction + 90) % 180 - 90) <= BESIDE_BEACH_DEG


def _record(about: Description, shift: Movement | None) -> dict:
    found = {
        "length": round(about.length_m, 1),
        "width": round(about.width_m, 1),
        "speed": round(about.speed_kn, 1),
        "heading": round(about.heading_deg) % 360,
        "motion": "moving" if about.speed_kn >= MOVING_ABOVE_KN else "standing",
        "motion_by": "model",
    }
    if about.type_score >= SURE_OF_TYPE:
        found["type"] = about.ship_type
    if shift is None:
        return found
    clear = shift.speed_kn >= CLEAR_ABOVE * shift.error_m
    anchored = about.length_m > LARGE_M and about.speed_kn < STILL_BELOW_KN
    if clear and shift.speed_kn >= SHIFTING_ABOVE_KN and not anchored:
        found |= {"motion": "moving", "motion_by": "bands", "speed": round(shift.speed_kn, 1)}
        found["heading"] = round(shift.heading_deg) % 360
        off = abs((shift.heading_deg - TRACK_DEG + 90) % 180 - 90)
        if shift.speed_kn > HIGH_ABOVE_KN and off <= TRACK_WIDTH_DEG:
            found["flags"] = ["high_object"]
    elif shift.speed_kn < STEADY_BELOW_KN and shift.error_m < STEADY_ERROR_M:
        found |= {"motion": "standing", "motion_by": "bands", "speed": 0.0}
    return found  # in between, the network decides
