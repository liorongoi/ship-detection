"""Where a Sentinel-1 image shows a moving target, and where the target really was."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Self

from .land import METRES_PER_DEGREE

KNOT = 0.514444  # metres in a second


@dataclass
class Radar:
    """What is needed to undo the shift of moving targets in a Sentinel-1 image (AIS-6).

    A radar finds the place along its track from the change of the distance to the target.
    A target that sails towards the radar is therefore drawn ahead of its true place, and one
    that sails away behind it.
    """

    track: float  # direction of flight, in degrees
    near: float  # metres across the track, from the origin, of the near and far edge
    far: float
    origin: tuple[float, float]
    first: float  # metres along the track where the image begins
    last: float

    SPEED = 7600.0  # of the satellite, metres in a second
    SECONDS = 25.0  # to fly along one image

    @classmethod
    def of(cls, ring: list, ascending: bool) -> Self:
        lon = sum(p[0] for p in ring) / len(ring)
        lat = sum(p[1] for p in ring) / len(ring)
        # The angle at which an orbit of 98.18 degrees crosses this latitude.
        lean = math.degrees(math.asin(-0.1423 / max(0.2, math.cos(math.radians(lat)))))
        lean -= 3.5 * math.cos(math.radians(lat))  # the earth turns below it
        track = lean % 360 if ascending else (180 - lean) % 360
        made = cls(track, 0, 0, (lon, lat), 0, 0)
        places = [made.place(*point[:2]) for point in ring]
        along, across = zip(*places, strict=True)
        made.first, made.last = min(along), max(along)
        made.near, made.far = min(across), max(across)
        return made

    def place(self, lon: float, lat: float) -> tuple[float, float]:
        """Metres along the track and to the right of it, where the radar looks."""
        east = (lon - self.origin[0]) * math.cos(math.radians(self.origin[1])) * METRES_PER_DEGREE
        north = (lat - self.origin[1]) * METRES_PER_DEGREE
        angle = math.radians(self.track)
        return (
            east * math.sin(angle) + north * math.cos(angle),
            east * math.cos(angle) - north * math.sin(angle),
        )

    def seconds(self, lon: float, lat: float) -> float:
        """After the beginning of the image."""
        along, _ = self.place(lon, lat)
        part = (along - self.first) / max(1.0, self.last - self.first)
        return self.SECONDS * min(1.0, max(0.0, part))

    def shift(self, lon: float, lat: float, speed: float, course: float) -> float:
        """Metres ahead of its true place, along the track."""
        _, across = self.place(lon, lat)
        part = min(1.0, max(0.0, (across - self.near) / max(1.0, self.far - self.near)))
        incidence = math.radians(30.0 + 16.0 * part)
        distance = 800_000 + 160_000 * part
        away = speed * KNOT * math.cos(math.radians(course - self.track - 90))
        return -away * math.sin(incidence) * distance / self.SPEED
