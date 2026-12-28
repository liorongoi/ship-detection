"""Warns where the sea around a ship makes detections doubtful (FLT-3).

Nothing is removed here. The limits come from dusty days over the Red Sea and from sun
glint over the Arabian Sea in summer 2026 (docs/models.md).
"""

from __future__ import annotations

import numpy as np
from visint_contracts.detector import Satellite
from visint_worker.scenes import OpticalScene, Pixels, Scene
from visint_worker.tiling import Tile

AROUND = 128  # pixels
# Reflectance times 10 000. A clear sea has about 500 in red and 200 to 400 in short-wave infrared.
GLINT_INFRARED = 800
DUST_RED = 1200
DUST_INFRARED = 500  # muddy or shallow water stays far below this
# Glint is as bright in short-wave as in near infrared; dust is darker there.
AS_BRIGHT = 0.93

STRIPE_AROUND, STRIPE_STEP = 512, 16  # pixels
STRIPE_BRIGHTER, STRIPE_CLEAR = 1.4, 6.0  # than the sea beside it, and times its unevenness
LEANS_DEG = 12  # of the flight path, from north


def sea_flags(scene: Scene, column: float, row: float, ascending: bool | None) -> list[str]:
    if isinstance(scene, OpticalScene):
        return _optical(scene, column, row)
    return ["interference"] if _stripe(scene, column, row, ascending) else []


def _optical(scene: OpticalScene, column: float, row: float) -> list[str]:
    pixels = _reflectance(scene, Tile(int(column) - AROUND // 2, int(row) - AROUND // 2, AROUND))
    seen = (pixels > 0).all(axis=0)
    if seen.mean() < 0.5:
        return []
    red, near, short = (np.median(band[seen]) for band in pixels)
    if short > GLINT_INFRARED and short >= AS_BRIGHT * near:
        return ["glint"]
    if red > DUST_RED and short > DUST_INFRARED:
        return ["dust"]
    return []


def _reflectance(scene: OpticalScene, tile: Tile) -> Pixels:
    """Red, near and short-wave infrared, times 10 000. Zero where there is no data."""
    pixels = scene.read(tile)
    if scene.satellite == Satellite.SENTINEL_2:
        return pixels[[0, 6, 7]]
    # The height of the sun is not used: these numbers only tell haze and glint from sea.
    pixels = pixels[[2, 3, 4]]
    return np.where(pixels > 0, np.maximum(pixels * 0.2 - 1000, 1), 0) / 0.8


def _stripe(scene: Scene, column: float, row: float, ascending: bool | None) -> bool:
    """Whether the ship lies on a bright stripe across the flight path, from another radar or radio.

    A stripe is narrow and crosses the whole picture. Wind changes slowly, and ships are small.
    """
    if scene.satellite != Satellite.SENTINEL_1 or ascending is None:
        return False
    half = STRIPE_AROUND // 2
    pixels = scene.look(Tile(int(column) - half, int(row) - half, STRIPE_AROUND))[1]
    count = STRIPE_AROUND // STRIPE_STEP
    cells = pixels.reshape(count, STRIPE_STEP, count, STRIPE_STEP).swapaxes(1, 2)
    if (cells == 0).mean() > 0.2:
        return False
    sea = np.median(cells.reshape(count, count, -1), axis=2)
    rows, columns = np.mgrid[:count, :count] - (count - 1) / 2
    lean = np.radians(-LEANS_DEG if ascending else LEANS_DEG)
    along = np.round(-rows * np.cos(lean) + columns * np.sin(lean)).astype(int)
    lines = range(-count // 2 + 3, count // 2 - 2)
    # The lower quarter, so that a line counts only if nearly all of it is bright.
    levels = np.array([np.quantile(sea[along == n], 0.25) for n in lines])
    here = max(levels[abs(np.array(lines)) <= 1])
    usual = np.median(levels)
    uneven = 1.4826 * np.median(abs(levels - usual)) + 0.01 * usual
    return bool(here > STRIPE_BRIGHTER * usual and here > usual + STRIPE_CLEAR * uneven)
