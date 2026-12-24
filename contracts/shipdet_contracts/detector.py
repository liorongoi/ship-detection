"""The contract every ship detector follows.

The rest of the app knows only this file. A new model is added by describing it
here-style and supplying `prepare` and `predict`; the interface, filters and
output do not change.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Protocol


class Satellite(StrEnum):
    SENTINEL_1 = "S1"
    SENTINEL_2 = "S2"
    LANDSAT_8 = "L8"
    LANDSAT_9 = "L9"


@dataclass(frozen=True)
class EarlierImage:
    """The older image of the same place that a detector compares with (DET-5)."""

    ideal_age_days: int
    oldest_days: int
    newest_days: int
    same_orbit_direction: bool


@dataclass(frozen=True)
class WeightsFile:
    """A weights file and the checksum it must have before it is loaded (SEC-4)."""

    name: str
    sha256: str


@dataclass(frozen=True)
class Confidence:
    """Turns a score into the share of such detections that are real ships (FLT-5)."""

    slope: float
    offset: float

    def __call__(self, score: float) -> float:
        score = min(max(score, 1e-4), 1 - 1e-4)
        odds = math.log(score / (1 - score))
        return round(1 / (1 + math.exp(-self.slope * odds - self.offset)), 3)


@dataclass(frozen=True)
class DetectorDescription:
    name: str
    version: str
    satellites: tuple[Satellite, ...]
    products: tuple[str, ...]
    bands: tuple[str, ...]
    pixel_size_m: float
    tile_size: int
    overlap: int
    score_cutoff: float
    smallest_ship_m: float
    confidence: Confidence
    weights: tuple[WeightsFile, ...]
    licence: str
    source: str
    earlier_image: EarlierImage | None = None
    confidence_alone: Confidence | None = None  # without an earlier image

    def __post_init__(self) -> None:
        if not 0 <= self.overlap < self.tile_size:
            raise ValueError("overlap must be smaller than the tile")


@dataclass(frozen=True)
class RawDetection:
    """One ship in one tile, in pixels from the tile's top left corner."""

    x: float
    y: float
    score: float
    box: tuple[float, float, float, float] | None = None


@dataclass(frozen=True)
class ShipDetection:
    """One ship in the whole image, after tiles are joined."""

    column: float
    row: float
    lon: float
    lat: float
    score: float
    box: tuple[float, float, float, float] | None = None
    flags: tuple[str, ...] = field(default=())


class Detector(Protocol):
    description: DetectorDescription

    def prepare(self, pixels: Any) -> Any:
        """Turns stored pixel values into the values the model was trained on."""
        ...

    def predict(self, tiles: Any) -> list[list[RawDetection]]:
        """Finds ships in a group of prepared tiles, one list per tile."""
        ...
