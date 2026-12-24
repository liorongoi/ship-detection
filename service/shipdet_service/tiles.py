"""Pieces of the pictures that the worker made, for the map (MAP-6)."""

from __future__ import annotations

import io
import math
from pathlib import Path

import numpy as np
from PIL import Image
from rasterio.enums import Resampling
from rasterio.windows import Window
from shipdet_worker.land import BLOCK, LandMap, block_name
from shipdet_worker.rasters import open_raster

SIDE = 512
CROP = 256  # pixels, at least
HALF = 20037508.342789244  # half of the map's width, in metres


def _span(start: float, length: int, scale: float) -> tuple[int, int]:
    """First and last pixel of the tile that lie inside the picture, along one side."""
    return (
        max(0, math.ceil(-start * scale - 1e-6)),
        min(SIDE, math.floor((length - start) * scale + 1e-6)),
    )


def piece(path: Path, z: int, x: int, y: int) -> bytes | None:
    """One 512-pixel map tile as WebP, or None if the picture does not reach it."""
    if not (0 <= z <= 22 and 0 <= x < 2**z and 0 <= y < 2**z):
        return None
    size = 2 * HALF / 2**z
    left, top = x * size - HALF, HALF - y * size
    with open_raster(path, ("GTiff",)) as source:
        # The part of this tile that the picture covers, in tile pixels and picture pixels.
        # A read beyond the edge would be simpler, but it skips the smaller copies.
        scale = source.transform.a * SIDE / size  # tile pixels for each picture pixel
        across = (left - source.bounds.left) / source.transform.a
        down = (source.bounds.top - top) / source.transform.a
        x0, x1 = _span(across, source.width, scale)
        y0, y1 = _span(down, source.height, scale)
        if x1 <= x0 or y1 <= y0:
            return None
        window = Window(
            across + x0 / scale, down + y0 / scale, (x1 - x0) / scale, (y1 - y0) / scale
        )
        # Close up, ships should look like pixels and not like blurred spots.
        method = Resampling.nearest if scale >= 1 else Resampling.average
        part = source.read(
            out_shape=(source.count, y1 - y0, x1 - x0), window=window, resampling=method
        )
        covered = source.read_masks(1, out_shape=(y1 - y0, x1 - x0), window=window)
    pixels = np.zeros((len(part), SIDE, SIDE), np.uint8)
    seen = np.zeros((SIDE, SIDE), np.uint8)
    pixels[:, y0:y1, x0:x1], seen[y0:y1, x0:x1] = part, covered
    if not seen.any():
        return None
    colours = np.repeat(pixels[:1], 3, axis=0) if len(pixels) < 3 else pixels[:3]
    layers = np.concatenate([colours, np.where(seen > 127, 255, 0).astype(np.uint8)[None]])
    result = io.BytesIO()
    Image.fromarray(np.moveaxis(layers, 0, -1), "RGBA").save(result, "WEBP", quality=85, method=1)
    return result.getvalue()


def crop(path: Path, lon: float, lat: float, metres: float) -> bytes | None:
    """A square of the picture with one ship in the middle, for the gallery (REV-2)."""
    x = math.radians(lon) * HALF / math.pi
    y = math.asinh(math.tan(math.radians(lat))) * HALF / math.pi
    side = metres / math.cos(math.radians(lat))  # the map stretches with the latitude
    with open_raster(path, ("GTiff",)) as source:
        window = source.window(x - side / 2, y - side / 2, x + side / 2, y + side / 2)
        part = source.read(window=window, boundless=True, fill_value=0)
        if not part[-1].any():
            return None
    colours = np.repeat(part[:1], 3, axis=0) if len(part) < 3 else part[:3]
    picture = Image.fromarray(np.moveaxis(colours, 0, -1), "RGB")
    if picture.width < CROP:
        picture = picture.resize((CROP, CROP), Image.Resampling.NEAREST)
    result = io.BytesIO()
    picture.save(result, "WEBP", quality=85, method=1)
    return result.getvalue()


LAND_COLOURS = {"light": ((227, 221, 207), (185, 207, 217)), "dark": ((52, 62, 74), (20, 38, 60))}


def land_piece(folder: Path, theme: str, z: int, x: int, y: int) -> bytes | None:
    """Land and water as a map tile, from the coastline that the filters use (MAP-3)."""
    if not (0 <= z <= 22 and 0 <= x < 2**z and 0 <= y < 2**z):
        return None
    steps = (np.arange(SIDE) + 0.5) / SIDE
    lons = (x + steps) / 2**z * 360 - 180
    lats = np.degrees(np.arctan(np.sinh(np.pi * (1 - 2 * (y + steps) / 2**z))))
    known = LandMap(folder).known
    shade = np.zeros((SIDE, SIDE), np.uint8)  # 0 unknown, 1 land, 2 water
    wests, souths = np.floor(lons / BLOCK) * BLOCK, np.floor(lats / BLOCK) * BLOCK
    for south in np.unique(souths):
        for west in np.unique(wests):
            name = block_name(west, south)
            if name in known:
                rows, columns = np.flatnonzero(souths == south), np.flatnonzero(wests == west)
                water = _water(folder / f"{name}.tif", lons[columns] - west, lats[rows] - south)
                shade[np.ix_(rows, columns)] = 1 + water
    if not shade.any():
        return None
    land, water = LAND_COLOURS[theme]
    colours = np.array([(0, 0, 0, 0), (*land, 255), (*water, 255)], np.uint8)
    result = io.BytesIO()
    Image.fromarray(colours[shade], "RGBA").save(result, "WEBP", lossless=True, method=0)
    return result.getvalue()


def _water(path: Path, across: np.ndarray, up: np.ndarray) -> np.ndarray:
    """Whether each place in a block is water. Positions are degrees from its corner."""
    if not path.is_file():
        return np.ones((len(up), len(across)), bool)
    with open_raster(path, ("GTiff",)) as source:
        side = source.width / BLOCK
        columns = np.clip(across * side, 0, source.width - 1)
        rows = np.clip((BLOCK - up) * side, 0, source.height - 1)
        left, top = int(columns[0]), int(rows[0])
        width, height = int(columns[-1]) - left + 1, int(rows[-1]) - top + 1
        # From far away, one of the smaller copies is enough.
        shrink = max(1.0, width / len(across), height / len(up))
        shape = (max(1, round(height / shrink)), max(1, round(width / shrink)))
        land = source.read(1, window=Window(left, top, width, height), out_shape=shape)
    r = np.minimum(((rows - top) * shape[0] / height).astype(int), shape[0] - 1)
    c = np.minimum(((columns - left) * shape[1] / width).astype(int), shape[1] - 1)
    return land[np.ix_(r, c)] == 0
