"""Pieces of the pictures that the worker made, for the map (MAP-6)."""

from __future__ import annotations

import io
import math
from pathlib import Path

import numpy as np
import rasterio
from PIL import Image
from rasterio.enums import Resampling
from rasterio.windows import Window

SIDE = 512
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
    with rasterio.open(path) as source:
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
