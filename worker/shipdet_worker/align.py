"""Measures how well two images of the same place lie on each other, from the coast in both.

A radar image and an optical image look nothing alike, but both show the edge between land and
water. So only the direction of each edge is compared, in small squares along the coast. A straight
coast says nothing about a shift along itself. That is why the squares are not judged one by one:
their answers are added up first, and the best shift is looked for in the sum.

Mountains are left out. A radar draws them nearer to the satellite, so only the coast itself, which
lies at sea level, tells where the image really is.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from numpy.typing import NDArray
from rasterio.enums import Resampling
from rasterio.windows import from_bounds

from .land import METRES_PER_DEGREE, LandMap
from .rasters import open_raster

HALF = 20037508.342789244  # half of the map's width, in its own metres
PIXEL = 10.0  # metres on the ground
SIDE = 256  # pixels of a square
REACH = 60  # pixels to each side in which the shift is looked for
SHORE = 6  # pixels around the coast that count
MOST_SQUARES = 60
LEAST_SQUARES = 6
DRAWS = 200
# A shift is believed only if all of this holds.
CLEAR = 6.0  # the peak, in standard deviations of the rest of the sum
MOST_DOUBT_M = 40.0  # half of the range that holds 95 % of the repeated measurements
HALVES_APART_M = 40.0  # between two measurements that share no square

# The view of each satellite in which land is brighter than water.
VIEWS = {"S1": "vv", "S2": "nir", "L8": "nir", "L9": "nir"}


@dataclass(frozen=True)
class Shift:
    """How far the second image shows things from where the first one shows them."""

    east_m: float
    north_m: float
    doubt_m: float  # 95 % of repeated measurements lie within this distance
    halves_m: float  # apart, when each half of the squares is asked alone
    clear: float
    squares: int
    good: bool


def mercator(lon: float, lat: float) -> tuple[float, float]:
    y = math.log(math.tan(math.pi / 4 + math.radians(lat) / 2)) / math.pi * HALF
    return lon / 180 * HALF, y


def coast_squares(
    land: LandMap, box: tuple[float, float, float, float], middle: tuple[float, float]
) -> list[tuple[float, float]]:
    """Places with a coast in the box, the nearest to `middle` first."""
    west, south, east, north = box
    step = SIDE * PIXEL / METRES_PER_DEGREE
    wide = step / math.cos(math.radians((south + north) / 2))
    found = []
    for lat in np.arange(south + step / 2, north - step / 2, step):
        for lon in np.arange(west + wide / 2, east - wide / 2, wide):
            try:
                part = land.grid(lon, lat, SIDE * PIXEL / 2, 80.0)
            except KeyError:
                continue
            if 0.08 < part.mean() < 0.92:
                away = math.hypot((lon - middle[0]) * math.cos(math.radians(lat)), lat - middle[1])
                found.append((away, float(lon), float(lat)))
    return [(lon, lat) for _, lon, lat in sorted(found)[:MOST_SQUARES]]


def _shore(land: LandMap, lon: float, lat: float, side: int) -> NDArray[np.float32]:
    """1 near the coast and 0 elsewhere."""
    grid = land.grid(lon, lat, side * PIXEL / 2, PIXEL)[:side, :side].astype(np.float32)
    share = _blur(grid, SHORE)
    return ((share > 0.02) & (share < 0.98)).astype(np.float32)


def _blur(values: NDArray, reach: float) -> NDArray:
    """A Gaussian blur by way of the frequencies, with the sides carried on beyond the picture.

    Without that, the left side would blur into the right one. The false edges along the sides of
    two pictures fit each other better than any coast.
    """
    more = math.ceil(2 * reach)
    wide = np.pad(values, more, mode="edge")
    down = np.fft.fftfreq(wide.shape[0])[:, None]
    across = np.fft.rfftfreq(wide.shape[1])[None]
    soft = np.exp(-2 * (math.pi * reach / 2) ** 2 * (down**2 + across**2))
    done = np.fft.irfft2(np.fft.rfft2(wide) * soft, wide.shape)
    return done[more:-more, more:-more].astype(np.float32)


def _look(path: Path, lon: float, lat: float, side: int) -> NDArray[np.float32] | None:
    """The square around a place, with north up. None if a part of it is missing."""
    x, y = mercator(lon, lat)
    reach = side / 2 * PIXEL / math.cos(math.radians(lat))
    with open_raster(path, ("GTiff",)) as source:
        window = from_bounds(x - reach, y - reach, x + reach, y + reach, source.transform)
        inside = (
            window.col_off >= 0
            and window.row_off >= 0
            and window.col_off + window.width <= source.width
            and window.row_off + window.height <= source.height
        )
        if not inside:
            return None
        shape = (side, side)
        seen = source.read_masks(1, window=window, out_shape=shape)
        if (seen < 128).mean() > 0.02:
            return None
        return source.read(
            1, window=window, out_shape=shape, resampling=Resampling.bilinear
        ).astype(np.float32)


def _edges(values: NDArray[np.float32]) -> NDArray[np.complex64]:
    """The direction of the steepest rise at each pixel, and only a little of its strength."""
    down, across = np.gradient(_blur(np.log1p(values), 5))
    rise = across + 1j * down
    size = np.abs(rise)
    return (rise / (size + np.median(size) + 1e-6)).astype(np.complex64)


def _agreement(first: NDArray, second: NDArray, shore: NDArray) -> NDArray[np.float64]:
    """How well the edges fit for each shift of the second image. Rows go south, columns east."""
    big = second.shape[0]
    # Slopes that all face the sun would fit at any shift, so their common direction is taken off.
    first = first - (first * shore).sum() / max(1.0, float(shore.sum()))
    part = np.zeros((big, big), np.complex64)
    part[: len(first), : len(first)] = first * shore
    sums = np.fft.ifft2(np.fft.fft2(second) * np.conj(np.fft.fft2(part))).real
    found = sums[: 2 * REACH + 1, : 2 * REACH + 1]
    return found / max(1.0, float(shore.sum()))


def _peak(total: NDArray) -> tuple[float, float]:
    """East and north, in metres, to a part of a pixel."""
    row, column = np.unravel_index(int(total.argmax()), total.shape)

    def finer(line: NDArray, at: int) -> float:
        if not 0 < at < len(line) - 1:
            return float(at)
        before, here, after = line[at - 1 : at + 2]
        bend = before - 2 * here + after
        return at + (0.5 * (before - after) / bend if bend < 0 else 0.0)

    east = finer(total[row], int(column)) - REACH
    south = finer(total[:, column], int(row)) - REACH
    return float(east * PIXEL), float(-south * PIXEL)


def measure(
    first: Path, second: Path, squares: list[tuple[float, float]], land: LandMap
) -> Shift | None:
    """None if too little coast is visible in both images."""
    surfaces = []
    for lon, lat in squares:
        small = _look(first, lon, lat, SIDE)
        large = _look(second, lon, lat, SIDE + 2 * REACH) if small is not None else None
        if small is None or large is None:
            continue
        shore = _shore(land, lon, lat, SIDE)
        if shore.sum() < SIDE:
            continue
        surfaces.append(_agreement(_edges(small), _edges(large), shore))
    if len(surfaces) < LEAST_SQUARES:
        return None
    stack = np.stack(surfaces)
    return judge(stack)


def judge(stack: NDArray) -> Shift:
    """The shift in which all squares agree best, and whether it can be believed."""
    stack = stack.astype(np.float64)
    total = stack.sum(axis=0)
    east, north = _peak(total)
    row, column = np.unravel_index(int(total.argmax()), total.shape)
    rows, columns = np.indices(total.shape)
    rest = total[np.hypot(rows - row, columns - column) > 12]
    clear = float((total[row, column] - rest.mean()) / max(1e-9, rest.std()))
    # The same measurement with other choices of squares, always from the same dice.
    dice = np.random.default_rng(1)
    count = len(stack)
    drawn = [_peak(stack[dice.integers(0, count, count)].sum(axis=0)) for _ in range(DRAWS)]
    doubt = float(np.percentile([math.hypot(e - east, n - north) for e, n in drawn], 95))
    one, other = _peak(stack[::2].sum(axis=0)), _peak(stack[1::2].sum(axis=0))
    halves = math.hypot(one[0] - other[0], one[1] - other[1])
    at_edge = max(abs(east), abs(north)) > (REACH - 2) * PIXEL
    good = bool(
        clear >= CLEAR and doubt <= MOST_DOUBT_M and halves <= HALVES_APART_M and not at_edge
    )
    return Shift(east, north, doubt, halves, clear, count, good)


def compare(order: dict) -> list[dict]:
    """Answers each pair of pictures in the order: `pairs`, `box`, `middle` and `land`."""
    land = LandMap(Path(order["land"]))
    answers = []
    try:
        for pair in order["pairs"]:
            squares = coast_squares(land, tuple(pair["box"]), tuple(order["middle"]))
            found = measure(Path(pair["first"]), Path(pair["second"]), squares, land)
            answers.append({"key": pair["key"], "shift": vars(found) if found else None})
    finally:
        land.close()
    return answers
