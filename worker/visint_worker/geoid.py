"""How high the sea really lies, above the smooth ellipsoid that satellite positions refer to.

`egm96.npz` holds the public EGM96 model of the United States, a height every half degree from 90
north and 0 east, in centimetres. `tools/make_geoid.py` makes it.
"""

from __future__ import annotations

from functools import cache
from pathlib import Path

import numpy as np
from numpy.typing import NDArray

FILE = Path(__file__).with_name("egm96.npz")
PER_DEGREE = 2


@cache
def _grid() -> NDArray[np.int16]:
    with np.load(FILE, allow_pickle=False) as file:
        return file["cm"]


def sea_height(lon: float, lat: float) -> float:
    """Metres, from -107 south of India to 85 at New Guinea."""
    grid = _grid()
    down, across = (90 - lat) * PER_DEGREE, (lon % 360) * PER_DEGREE
    row, column = min(int(down), len(grid) - 2), int(across)
    y, x = down - row, across - column
    near = grid[row : row + 2][:, [column % grid.shape[1], (column + 1) % grid.shape[1]]] / 100
    return float(np.array([1 - y, y]) @ near @ np.array([1 - x, x]))
