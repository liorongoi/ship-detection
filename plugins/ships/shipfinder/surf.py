"""Tells breaking waves near the shore from ships (FLT-7).

A breaking wave is a bright line that runs along the shore: longer, thinner or more bent
than a ship, and often one of several side by side. A ship at a quay also lies along the
shore, so one that the detector is sure of is only taken for a wave if nothing that long
floats. All limits are proposed.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray
from visint_contracts.detector import Satellite
from visint_worker.land import LandMap
from visint_worker.scenes import Scene
from visint_worker.tiling import Tile

SHORE_M = 1000
CLOSE_M = 300  # a ship nearer to the shore than this needs a higher score
STEP_M = 40  # between two places where land is looked up; the coastline has 37 m
LOOK_M = 1400  # half the square in which the coastline is looked at
HALF = 48  # pixels around the detection
SEEN_ABOVE = 0.3  # score; those below are hardly ever shown

LONGEST_SHIP_M = 450
LINE_M, THIN = 80, 5.0  # length, and length for each metre of width
BENT = 0.12  # how far the middle lies beside the straight line, for each metre of length
SIDE_BY_SIDE = 2  # other lines
ALONG_DEG = 30
# The detector is sure of a ship above the first score. Close to the shore it must be
# above the second one to count as a ship at all.
SURE = {Satellite.SENTINEL_1: (0.9, 0.85), Satellite.SENTINEL_2: (0.95, 0.9)}
SURE_LANDSAT = (0.9, 0.85)


@dataclass(frozen=True)
class Shore:
    distance_m: float
    direction: float | None  # of the shoreline, 0 to 180 degrees from north; none in a corner


@dataclass(frozen=True)
class Line:
    """The bright shape at a detection."""

    length_m: float
    width_m: float
    direction: float  # 0 to 180 degrees from north
    bend: float
    beside: int  # other lines in the same direction


def shore_near(land: LandMap, lon: float, lat: float) -> Shore | None:
    """The shore within 1 km. Nothing if it is further away, or not known."""
    try:
        ground = land.grid(lon, lat, LOOK_M, STEP_M)
    except KeyError:
        return None
    ways = np.arange(ground.shape[0]) - ground.shape[0] // 2
    east, south = np.meshgrid(ways * STEP_M, ways * STEP_M)
    away = np.hypot(east, south)
    if not ground.any() or (nearest := away[ground].min()) > SHORE_M:
        return None
    inner = ground.copy()  # land with land on all sides
    inner[1:-1, 1:-1] &= ground[:-2, 1:-1] & ground[2:, 1:-1] & ground[1:-1, :-2] & ground[1:-1, 2:]
    edge = ground & ~inner & (away <= nearest + 350)
    return Shore(float(nearest), _direction(east[edge], -south[edge], 4.0))


def _axis(east: NDArray, north: NDArray) -> tuple[NDArray, NDArray]:
    """Spread along and across, and the direction along, of a cloud of points."""
    points = np.stack([east - east.mean(), north - north.mean()])
    spread, ways = np.linalg.eigh(points @ points.T / points.shape[1])
    return spread[::-1], ways[:, 1]


def _direction(east: NDArray, north: NDArray, least: float) -> float | None:
    if len(east) < 4:
        return None
    (along, across), way = _axis(east, north)
    if along < least * max(across, 1.0):
        return None
    return math.degrees(math.atan2(way[0], way[1])) % 180


def _apart(a: float, b: float) -> float:
    return abs((a - b + 90) % 180 - 90)


def _shapes(bright: NDArray) -> NDArray:
    """Numbers the connected bright areas, corners included."""
    numbers = np.where(bright, np.arange(1, bright.size + 1).reshape(bright.shape), 0)
    while True:
        wide = np.pad(numbers, 1)
        best = numbers
        for y in range(3):
            for x in range(3):
                shifted = wide[y : y + bright.shape[0], x : x + bright.shape[1]]
                best = np.maximum(best, shifted)
        best = np.where(bright, best, 0)
        if (best == numbers).all():
            return numbers
        numbers = best


def line_at(brightness: NDArray, ground: NDArray, pixel_m: float) -> Line | None:
    """Measures the bright shape in the middle of a picture. `ground` marks land."""
    water = ~ground & (brightness > 0)
    if water.sum() < 200:
        return None
    level = np.median(brightness[water])
    noise = 1.4826 * np.median(np.abs(brightness[water] - level)) + 1e-3
    middle = brightness.shape[0] // 2
    core = brightness[middle - 2 : middle + 3, middle - 2 : middle + 3]
    core_water = water[middle - 2 : middle + 3, middle - 2 : middle + 3]
    if not core_water.any():
        return None
    # Halfway to the brightest pixel at the detection, but well above the sea.
    limit = max(level + 5 * noise, level + 0.4 * (core[core_water].max() - level))
    numbers = _shapes(water & (brightness > limit))
    here = numbers[middle - 3 : middle + 4, middle - 3 : middle + 4]
    if not here.any():
        return None
    number = np.bincount(here[here > 0]).argmax()
    own = _measure(numbers == number, pixel_m)
    if own is None:
        return None
    length, width, direction, bend = own
    beside = 0
    for other in np.unique(numbers):
        if other in (0, number):
            continue
        found = _measure(numbers == other, pixel_m)
        if found and found[0] >= LINE_M and found[0] >= 3 * found[1]:
            beside += _apart(found[2], direction) <= ALONG_DEG
    return Line(length, width, direction, bend, beside)


def _measure(shape: NDArray, pixel_m: float) -> tuple[float, float, float, float] | None:
    rows, columns = np.nonzero(shape)
    if len(rows) < 4:
        return None
    east, north = columns * pixel_m, -rows * pixel_m
    _, way = _axis(east, north)
    along = (east - east.mean()) * way[0] + (north - north.mean()) * way[1]
    across = (north - north.mean()) * way[0] - (east - east.mean()) * way[1]
    length = float(np.ptp(along)) + pixel_m
    width = len(rows) * pixel_m**2 / length
    # How the middle line leaves the straight one: the sagitta of a fitted curve.
    curve = np.polyfit(along / length, across, 2)[0] if len(rows) >= 6 else 0.0
    return length, width, math.degrees(math.atan2(way[0], way[1])) % 180, abs(curve) / 4 / length


def is_wave(satellite: Satellite, score: float, shore: Shore, line: Line | None) -> bool:
    sure, enough = SURE.get(satellite, SURE_LANDSAT)
    # A harbour or a headland has no single direction. Boats lie there, and waves break elsewhere.
    if shore.distance_m <= CLOSE_M and score < enough and shore.direction is not None:
        return True
    if line is None or shore.direction is None:
        return False
    if _apart(line.direction, shore.direction) > ALONG_DEG:
        return False
    if line.length_m > LONGEST_SHIP_M:
        return True
    if score >= sure or line.length_m < LINE_M:
        return False
    thin = line.length_m >= THIN * line.width_m
    return thin or line.bend >= BENT or line.beside >= SIDE_BY_SIDE


def looks_like_wave(scene: Scene, land: LandMap, column: float, row: float, score: float) -> bool:
    shore = shore_near(land, *scene.lonlat(column, row))
    if shore is None:
        return False
    return is_wave(scene.satellite, score, shore, line_near(scene, land, column, row))


def line_near(scene: Scene, land: LandMap, column: float, row: float) -> Line | None:
    left, top = int(column) - HALF, int(row) - HALF
    pixels = scene.look(Tile(left, top, 2 * HALF))
    # Foam is as bright in every colour; radar sees it best in its first band.
    brightness = pixels[0] if scene.satellite == Satellite.SENTINEL_1 else pixels[:3].mean(axis=0)
    pixel_m = abs(scene.transform.a)
    # A margin of one cell, because the coastline is coarser than the image.
    ground = land.grid(*scene.lonlat(left + HALF, top + HALF), HALF * pixel_m, pixel_m)
    ground = ground[: 2 * HALF, : 2 * HALF]
    reach = round(STEP_M / pixel_m)
    for axis in (0, 1):
        for shift in range(1, reach + 1):
            ground = ground | np.roll(ground, shift, axis) | np.roll(ground, -shift, axis)
    return line_at(brightness, ground, pixel_m)
