"""Decides from the picture whether a ship sails: its shape, and a wake in line with it.

`wakes.py` knows how to find a line. This module knows where to look for it: which picture, how a
radar moves the ship away from its wake, and where land or surf would mislead.
"""

from __future__ import annotations

import math

import numpy as np
from numpy.typing import NDArray
from visint_contracts.detector import Satellite
from visint_worker.land import LandMap
from visint_worker.products import Product
from visint_worker.radar import Radar
from visint_worker.scenes import Scene, footprint
from visint_worker.tiling import Tile

from .surf import Shore, line_at, shore_near
from .wakes import RADAR_SIDE, SIDE_PIXELS, Wake, contradicts, find_radar_wake, find_tail, find_wake

Place = tuple[float, float]  # column and row
NEAR_SHORE_M, BESIDE_BEACH_DEG = 1000, 20  # WAK-9
LONGEST_M, UNKNOWN_M = 450, 150
BOAT_WAKE_M = 120


class Trails:
    def __init__(self, scene: Scene, product: Product, land: LandMap | None) -> None:
        self.scene, self.land, self.satellite = scene, land, product.satellite
        self.pixel_m = abs(scene.transform.a)
        self.radar = None
        if self.satellite == Satellite.SENTINEL_1 and product.orbit_direction:
            ring = footprint(product)["coordinates"][0]
            self.radar = Radar.of(ring, product.orbit_direction == "ASCENDING")

    def follow(self, record: dict, column: float, row: float) -> None:
        """Adds the wake of a ship that is known to sail, if it can be seen."""
        length, heading = record["length"], record["heading"]
        if self.satellite == Satellite.SENTINEL_1:
            if self.radar:
                self._follow_radar(record, column, row)
            return
        pixels, corner, place, shore = self._picture(column, row, SIDE_PIXELS)
        if not _along(shore, heading):  # there it is most likely surf (WAK-9)
            wake = find_wake(pixels, *place, self.pixel_m, length, heading)
            wake = wake or find_tail(pixels, *place, heading)
            self._keep(record, wake, corner)

    def measure(self, column: float, row: float) -> dict:
        """What the shape and the wake tell where nothing else is known (WAK-6).

        The shape shows the course, but not which end is the bow. A wake shows that too. The
        length is then not given, because the brightest part of the wake looks like the ship.
        """
        record = {"motion": "standing", "motion_by": "no_wake"}
        pixels, corner, place, shore = self._picture(column, row, SIDE_PIXELS)
        ground = np.isnan(pixels)
        shape = line_at(np.where(ground, 0, pixels), ground, self.pixel_m)
        if shape is None:
            return record | {"motion_by": "no_search"}
        record |= {"length": round(shape.length_m, 1), "heading": round(shape.direction) % 360}
        size = shape.length_m
        if size > LONGEST_M:  # a ship and its bright wake together, or no ship at all
            record["length"], size = None, UNKNOWN_M
        if _along(shore, shape.direction):
            return record
        for way in (shape.direction, shape.direction + 180):
            wake = find_wake(pixels, *place, self.pixel_m, size, way)
            if wake and wake.confidence > record.get("wake", [0])[-1]:
                record |= {"motion": "moving", "length": None, "heading": round(way) % 360}
                self._keep(record, wake, corner)
        return record

    def boat(self, heading: float, column: float, row: float, record: dict) -> bool:
        """Whether this is a boat with a wake, and not the hull of a large ship."""
        pixels, corner, place, shore = self._picture(column, row, SIDE_PIXELS)
        wake = None if _along(shore, heading) else find_tail(pixels, *place, heading)
        if wake is None or math.dist(wake.line[:2], wake.line[2:]) * self.pixel_m < BOAT_WAKE_M:
            return False
        self._keep(record, wake, corner)
        return True

    def _follow_radar(self, record: dict, column: float, row: float) -> None:
        pixels, corner, place, shore = self._picture(column, row, RADAR_SIDE)
        speed, heading = record["speed"], record["heading"]
        ahead = -self.radar.shift(*self.scene.lonlat(column, row), speed, heading)
        track = math.radians(self.radar.track)
        gap = ahead * math.sin(track), ahead * math.cos(track)
        beside_beach = _along(shore, heading)
        wake = find_radar_wake(
            pixels, *place, self.pixel_m, heading, gap, self.radar.track, both=beside_beach
        )
        self._keep(record, wake, corner)
        if beside_beach:
            return
        per_knot = -self.radar.shift(*self.scene.lonlat(column, row), 1, heading)
        other = contradicts(
            pixels, *place, self.pixel_m, heading, speed, per_knot, self.radar.track
        )
        if other:
            self._keep(record, other, corner)
            record["speed"] = None

    def _keep(self, record: dict, wake: Wake | None, corner: tuple[int, int]) -> None:
        if wake is None:
            return
        ends = [value + corner[n % 2] for n, value in enumerate(wake.line)]
        line = [*self.scene.lonlat(*ends[:2]), *self.scene.lonlat(*ends[2:])]
        record |= {"wake": [*line, wake.confidence], "motion_by": "wake"}

    def _picture(
        self, column: float, row: float, size: int
    ) -> tuple[NDArray, tuple[int, int], Place, Shore | None]:
        """One picture without land, its corner, the ship in it, and the shore if it is near."""
        corner = (int(column) - size // 2, int(row) - size // 2)
        pixels = self.scene.look(Tile(*corner, size))
        if self.satellite == Satellite.SENTINEL_1:
            pixels = pixels[0]
        elif self.satellite == Satellite.SENTINEL_2:
            pixels = pixels[:3].mean(axis=0)
        else:  # the sharpest band, on the same scale as Sentinel-2
            pixels = np.where(pixels[-1] > 0, np.maximum(pixels[-1] * 0.2 - 1000, 1), 0)
        place = column - corner[0], row - corner[1]
        if not self.land:
            return pixels, corner, place, None
        lon, lat = self.scene.lonlat(column, row)
        try:
            ground = self.land.grid(lon, lat, (size // 2 + 1) * self.pixel_m, self.pixel_m)
        except KeyError:  # no coastline is known here
            return pixels, corner, place, None
        if not ground.any():
            return pixels, corner, place, None
        ground = ground[1 : size + 1, 1 : size + 1]
        return np.where(ground, np.nan, pixels), corner, place, shore_near(self.land, lon, lat)


def _along(shore: Shore | None, heading: float) -> bool:
    """Whether a wake here would run beside the beach, as breaking waves do."""
    if shore is None or shore.direction is None or shore.distance_m > NEAR_SHORE_M:
        return False
    return abs((heading - shore.direction + 90) % 180 - 90) <= BESIDE_BEACH_DEG
