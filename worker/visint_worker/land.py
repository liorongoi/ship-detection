"""Where land is, from the coastline part of the area package (FLT-1).

The package holds one small image for each block of 3 by 3 degrees, named after its
south-west corner, with 1 for land and 0 for water. `blocks.json` lists every block
that was looked at: a listed block without an image is open sea. Outside the listed
blocks the app does not know, and says so instead of guessing.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import rasterio
from rasterio.windows import Window

BLOCK = 3  # degrees
METRES_PER_DEGREE = 111_320


def block_name(lon: float, lat: float) -> str:
    west, south = (math.floor(v / BLOCK) * BLOCK for v in (lon, lat))
    return f"{'S' if south < 0 else 'N'}{abs(south):02}{'W' if west < 0 else 'E'}{abs(west):03}"


class LandMap:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        listing = folder / "blocks.json"
        self.known = set(json.loads(listing.read_text("utf-8"))) if listing.is_file() else set()
        self._open: dict[str, rasterio.DatasetReader | None] = {}

    def close(self) -> None:
        for source in self._open.values():
            if source:
                source.close()
        self._open.clear()

    def _block(self, name: str) -> rasterio.DatasetReader | None:
        if name not in self._open:
            path = self.folder / f"{name}.tif"
            self._open[name] = rasterio.open(path) if path.is_file() else None
        return self._open[name]

    def window(self, west: float, south: float, east: float, north: float) -> list[np.ndarray]:
        """The land pixels in a box, one part for each block. Unknown blocks raise KeyError."""
        parts = []
        for block_south in range(math.floor(south / BLOCK), math.floor(north / BLOCK) + 1):
            for block_west in range(math.floor(west / BLOCK), math.floor(east / BLOCK) + 1):
                lon, lat = block_west * BLOCK, block_south * BLOCK
                name = block_name(lon, lat)
                if name not in self.known:
                    raise KeyError(name)
                source = self._block(name)
                if source is None:
                    parts.append(np.zeros((1, 1), np.uint8))
                    continue
                size = source.width / BLOCK
                left = max(0, math.floor((west - lon) * size))
                right = min(source.width, math.floor((east - lon) * size) + 1)
                top = max(0, math.floor((lat + BLOCK - north) * size))
                bottom = min(source.height, math.floor((lat + BLOCK - south) * size) + 1)
                if right > left and bottom > top:
                    parts.append(
                        source.read(1, window=Window(left, top, right - left, bottom - top))
                    )
        return parts

    def around(self, lon: float, lat: float, metres: float) -> list[np.ndarray]:
        high = metres / METRES_PER_DEGREE
        wide = high / max(0.05, math.cos(math.radians(lat)))
        return self.window(lon - wide, lat - high, lon + wide, lat + high)

    def grid(self, lon: float, lat: float, metres: float, step: float) -> np.ndarray:
        """The land in a square around a place, north up, one value for each `step` metres."""
        ways = np.arange(-metres, metres + step / 2, step)
        lats = lat - ways / METRES_PER_DEGREE
        lons = lon + ways / (METRES_PER_DEGREE * max(0.05, math.cos(math.radians(lat))))
        result = np.zeros((len(ways), len(ways)), bool)
        rows, columns = (np.floor(v / BLOCK).astype(int) for v in (lats, lons))
        for south in np.unique(rows):
            for west in np.unique(columns):
                name = block_name(west * BLOCK, south * BLOCK)
                if name not in self.known:
                    raise KeyError(name)
                if (source := self._block(name)) is None:
                    continue
                size = source.width / BLOCK
                r, c = np.nonzero(rows == south)[0], np.nonzero(columns == west)[0]
                y = ((south + 1) * BLOCK - lats[r]) * size
                x = (lons[c] - west * BLOCK) * size
                y, x = (np.clip(v.astype(int), 0, source.width - 1) for v in (y, x))
                window = Window(x[0], y[0], x[-1] - x[0] + 1, y[-1] - y[0] + 1)
                result[np.ix_(r, c)] = source.read(1, window=window)[np.ix_(y - y[0], x - x[0])]
        return result

    def only_land(self, west: float, south: float, east: float, north: float) -> bool:
        """True if a box is known to hold no water at all."""
        try:
            return all(part.all() for part in self.window(west, south, east, north))
        except KeyError:
            return False

    def only_water(self, west: float, south: float, east: float, north: float) -> bool:
        """True if a box is known to hold no land at all."""
        try:
            return not any(part.any() for part in self.window(west, south, east, north))
        except KeyError:
            return False

    def describe(self, lon: float, lat: float, shore_m: float = 1000, inland_m: float = 40) -> str:
        """'land', 'near_shore', 'sea', or 'unknown' where the package has no coastline.

        A target at a quay touches land on one side, so only a place with land all
        around it counts as land.
        """
        try:
            if all(part.all() for part in self.around(lon, lat, inland_m)):
                return "land"
            near = any(part.any() for part in self.around(lon, lat, shore_m))
        except KeyError:
            return "unknown"
        return "near_shore" if near else "sea"
