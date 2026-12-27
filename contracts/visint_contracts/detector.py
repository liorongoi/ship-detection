"""What every detector gives, and the few words that all parts of the app share."""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import StrEnum


class Satellite(StrEnum):
    SENTINEL_1 = "S1"
    SENTINEL_2 = "S2"
    LANDSAT_8 = "L8"
    LANDSAT_9 = "L9"


@dataclass(frozen=True)
class Confidence:
    """Turns a score into the share of such detections that are real targets (FLT-5)."""

    slope: float
    offset: float

    def __call__(self, score: float) -> float:
        score = min(max(score, 1e-4), 1 - 1e-4)
        odds = math.log(score / (1 - score))
        return round(1 / (1 + math.exp(-self.slope * odds - self.offset)), 3)


Point = tuple[float, float]
Outline = tuple[tuple[Point, ...], ...]  # the outer ring, then its holes


@dataclass(frozen=True)
class RawDetection:
    """One find. A plug-in counts pixels from the corner of its tile, the app from the image's.

    Only the place and the score are needed. A pixel's middle is at 0.5, 0.5.
    """

    x: float
    y: float
    score: float
    box: tuple[float, float, float, float] | None = None  # left, top, right, bottom
    kind: str | None = None  # one of the plug-in's classes
    outline: Outline | None = None  # for areas
    length_m: float | None = None  # what the plug-in measured; else it follows from the shape
    width_m: float | None = None
    heading: float | None = None  # degrees clockwise from north
    speed_kn: float | None = None
    moving: bool | None = None


@dataclass(frozen=True)
class TargetDetection:
    """One find in the whole image, after tiles are joined, with its place on the map."""

    raw: RawDetection
    lon: float
    lat: float

    @property
    def score(self) -> float:
        return self.raw.score

    @property
    def column(self) -> float:
        return self.raw.x

    @property
    def row(self) -> float:
        return self.raw.y
