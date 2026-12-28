"""Movement of a ship from the time between Sentinel-2's colours (WAK-5).

The camera records each colour of one place at a slightly different moment, within one second
for the four sharpest bands. A ship that moves is therefore not at quite the same place in each.
The detectors of the camera look ahead and behind in turn, so that the order of the colours is
reversed in every second strip of the image, about 25 km wide.

Checked on the coast of Yemen: for 108 of 109 boats with a visible wake, the wake was behind
the heading measured here.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray
from rasterio.enums import Resampling
from rasterio.features import rasterize
from rasterio.transform import Affine
from visint_worker.products import Container, Product, mask_outlines
from visint_worker.rasters import open_raster
from visint_worker.scenes import Scene
from visint_worker.tiling import Tile

# Seconds after the blue band, in the strips with an odd number (Sentinel-2 MSI specification).
SECONDS = {"B02": 0.0, "B08": 0.264, "B03": 0.527, "B04": 1.005}
KNOTS = 1.9438
SIDE = 64  # pixels of the square around the ship
NEAR = 4  # pixels from the detection to the brightest part of the ship
EDGE = 0.3  # of the brightest part: where the ship ends
LONGEST_M = 500  # what is longer is a ship joined to a cloud or to another ship
STEPS = (0.5, 0.2, 0.08, 0.03)  # pixels, a search that becomes finer
STRIPS_SIDE = 1830  # pixels of 60 m, fine enough for the strips


@dataclass(frozen=True)
class Movement:
    speed_kn: float
    heading_deg: float
    error_m: float  # how badly one steady movement explains the four places


class Strips:
    """Which detector of the camera recorded a pixel, from the product's own description."""

    def __init__(self, product: Product, scene: Scene) -> None:
        self._map = np.zeros((1, 1), np.uint8)
        shape = (STRIPS_SIDE, STRIPS_SIDE)
        self._step = scene.width / STRIPS_SIDE
        container = Container(product.path)
        for name in container.find(r"MSK_DETFOO_B04\.jp2"):
            with open_raster(container.gdal_path(name)) as source:
                self._map = source.read(1, out_shape=shape, resampling=Resampling.nearest)
        for name in container.find(r"MSK_DETFOO_B04\.gml"):
            numbered = [
                ({"type": "Polygon", "coordinates": rings}, int(number[1]))
                for label, _, rings in mask_outlines(container, name)
                if (number := re.search(r"-B04-(\d+)-", label))
            ]
            if numbered:
                grid = scene.transform * Affine.scale(self._step)
                self._map = rasterize(numbered, out_shape=shape, transform=grid, dtype="uint8")

    def order(self, column: float, row: float) -> int:
        """1 or -1 for the order of the colours, 0 if it is not known."""
        x, y = int(column / self._step), int(row / self._step)
        if not (0 <= y < self._map.shape[0] and 0 <= x < self._map.shape[1]):
            return 0
        number = int(self._map[y, x])
        return 0 if number == 0 else 1 if number % 2 else -1


def _wider(mask: NDArray) -> NDArray:
    wide = mask.copy()
    wide[1:] |= mask[:-1]
    wide[:-1] |= mask[1:]
    wide[:, 1:] |= mask[:, :-1]
    wide[:, :-1] |= mask[:, 1:]
    return wide


def _outline(picture: NDArray) -> NDArray:
    """The pixels of the ship: those joined to the brightest spot next to the detection."""
    middle = slice(SIDE // 2 - NEAR, SIDE // 2 + NEAR + 1)
    centre = picture[middle, middle]
    row, column = np.unravel_index(centre.argmax(), centre.shape)
    bright = picture > EDGE * centre.max()
    ship = np.zeros_like(bright)
    ship[middle.start + row, middle.start + column] = True
    while (more := _wider(ship) & bright).sum() > ship.sum():
        ship = more
    return ship


class _Mover:
    """Moves a picture by parts of a pixel."""

    _down = np.fft.fftfreq(SIDE)[:, None]
    _across = np.fft.rfftfreq(SIDE)[None]

    def __init__(self, picture: NDArray) -> None:
        self._waves = np.fft.rfft2(picture)

    def moved(self, dx: float, dy: float) -> NDArray:
        turn = np.exp(-2j * np.pi * (self._across * dx + self._down * dy))
        return np.fft.irfft2(self._waves * turn, s=(SIDE, SIDE))


def _shift(mover: _Mover, picture: NDArray) -> tuple[float, float]:
    """How far the ship in the picture lies from the ship in the mover, in pixels."""

    def likeness(place: tuple[float, float]) -> float:
        other = mover.moved(*place)
        return float((other * picture).sum() / np.sqrt((other * other).sum() + 1e-12))

    best = (0.0, 0.0)
    for step in STEPS:
        around = [
            (best[0] + i * step, best[1] + j * step) for i in range(-3, 4) for j in range(-3, 4)
        ]
        best = max(around, key=likeness)
    return best


def movement(scene: Scene, strips: Strips, column: float, row: float) -> Movement | None:
    """None if the ship is too faint or touches a cloud, or the order of the colours is not known.

    The colours of a cloud lie far apart, because it is high. A ship that touches one would seem
    to sail at 20 knots or more.
    """
    order = strips.order(column, row)
    if order == 0:
        return None
    pixels = scene.read(Tile(int(column) - SIDE // 2, int(row) - SIDE // 2, SIDE))
    names = scene.bands
    middle = slice(SIDE // 2 - NEAR, SIDE // 2 + NEAR + 1)
    layers = []
    for band in SECONDS:
        layer = pixels[names.index(band)]
        layer = layer - np.median(layer)
        top = np.percentile(layer[middle, middle], 97)
        noise = 1.48 * np.median(np.abs(layer))
        if top <= max(5 * noise, 20):
            return None
        layers.append(np.clip(layer / top, 0, None))
    mean = np.mean(layers, axis=0)
    ship = _outline(mean)
    rows, columns = np.nonzero(ship)
    if math.hypot(np.ptp(rows), np.ptp(columns)) * scene.transform.a > LONGEST_M:
        return None
    ship = _wider(_wider(ship))
    mover = _Mover(mean * ship)
    places = np.array([_shift(mover, layer * ship) for layer in layers])
    seconds = np.array(list(SECONDS.values()))
    seconds -= seconds.mean()
    places -= places.mean(axis=0)
    speed = seconds @ places / (seconds @ seconds)  # pixels each second, across and down
    error = np.sqrt(((places - np.outer(seconds, speed)) ** 2).sum(axis=1).mean())
    metres = scene.transform.a
    east, north = order * speed[0] * metres, -order * speed[1] * metres
    return Movement(
        speed_kn=math.hypot(east, north) * KNOTS,
        heading_deg=math.degrees(math.atan2(east, north)) % 360,
        error_m=float(error) * metres,
    )
