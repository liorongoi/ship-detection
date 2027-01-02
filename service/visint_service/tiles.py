"""Pieces of the pictures that the worker made, for the map (MAP-6)."""

from __future__ import annotations

import io
import math
from pathlib import Path

import numpy as np
from PIL import Image
from rasterio import DatasetReader
from rasterio.enums import Resampling
from rasterio.windows import Window
from visint_worker.land import BLOCK, LandMap, block_name
from visint_worker.rasters import open_raster

SIDE = 512
CROP = 256  # pixels, at least
# How far above the middle of the sea its noise reaches, and the smallest range to stretch.
NOISE, LEAST_RANGE = 7, 30
# The darkest place is shown this much above black, and the middle of the picture at least so.
FLOOR, MIDDLE, TINT = 0.12, 0.25, 0.25
HALF = 20037508.342789244  # half of the map's width, in metres


def _span(start: float, length: int, scale: float) -> tuple[int, int]:
    """First and last pixel of the tile that lie inside the picture, along one side."""
    return (
        max(0, math.ceil(-start * scale - 1e-6)),
        min(SIDE, math.floor((length - start) * scale + 1e-6)),
    )


STRETCH = r"\d{1,3}-\d{1,3}(,\d{1,3}-\d{1,3}){0,2}@\d{2,3}"


Move = tuple[float, float]  # metres to the east and to the north
STILL: Move = (0.0, 0.0)


def _on_map(move: Move, y: float) -> Move:
    """The same move in the metres of the map, which grow with the latitude."""
    grows = math.cosh(y / HALF * math.pi)
    return move[0] * grows, move[1] * grows


def piece(
    path: Path, z: int, x: int, y: int, stretch: str | None = None, move: Move = STILL
) -> bytes | None:
    """One 512-pixel map tile as WebP, or None if the picture does not reach it.

    `stretch` names for each colour the values to show as black and as white, and
    after the @ a curve, in percent, that lifts the dark values if it is below 100. `move` is how
    far the image lies from where its files say.
    """
    if not (0 <= z <= 22 and 0 <= x < 2**z and 0 <= y < 2**z):
        return None
    size = 2 * HALF / 2**z
    left, top = x * size - HALF, HALF - y * size
    east, north = _on_map(move, top - size / 2)
    left, top = left - east, top - north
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
        if scale > 1:
            part, covered = _smooth(source, across, down, scale, (x0, x1), (y0, y1))
        else:
            window = Window(
                across + x0 / scale, down + y0 / scale, (x1 - x0) / scale, (y1 - y0) / scale
            )
            shape = (y1 - y0, x1 - x0)
            part = source.read(
                out_shape=(source.count, *shape), window=window, resampling=Resampling.average
            )
            covered = source.read_masks(1, out_shape=shape, window=window)
    pixels = np.zeros((len(part), SIDE, SIDE), np.uint8)
    seen = np.zeros((SIDE, SIDE), np.uint8)
    pixels[:, y0:y1, x0:x1], seen[y0:y1, x0:x1] = part, covered
    if not seen.any():
        return None
    colours = pixels[:1] if len(pixels) < 3 else pixels[:3]
    if stretch:
        colours = _stretched(colours, stretch)
    colours = np.repeat(colours, 3, axis=0) if len(colours) < 3 else colours
    layers = np.concatenate([colours, np.where(seen > 127, 255, 0).astype(np.uint8)[None]])
    result = io.BytesIO()
    Image.fromarray(np.moveaxis(layers, 0, -1), "RGBA").save(result, "WEBP", quality=85, method=1)
    return result.getvalue()


def _smooth(
    source: DatasetReader,
    across: float,
    down: float,
    scale: float,
    columns: tuple[int, int],
    rows: tuple[int, int],
) -> tuple[np.ndarray, np.ndarray]:
    """Enlarges with bilinear resampling, and the mask with it.

    GDAL would not look beyond the tile, which shows as a line between two tiles. So the pixels
    around it are read too.
    """

    def places(start: float, span: tuple[int, int], length: int) -> tuple:
        at = np.clip(start + (np.arange(*span) + 0.5) / scale - 0.5, 0, length - 1)
        first = np.minimum(at.astype(int), max(0, length - 2))
        return first, (at - first).astype(np.float32)

    column, right = places(across, columns, source.width)
    row, below = places(down, rows, source.height)
    left, top = int(column[0]), int(row[0])
    window = Window(left, top, int(column[-1]) - left + 2, int(row[-1]) - top + 2)
    window = window.intersection(Window(0, 0, source.width, source.height))
    layers = np.concatenate([source.read(window=window), source.read_masks(1, window=window)[None]])
    layers = layers.astype(np.float32)
    column, row = column - left, row - top
    next_column = np.minimum(column + 1, layers.shape[2] - 1)
    next_row = np.minimum(row + 1, layers.shape[1] - 1)
    wide = layers[:, :, column] * (1 - right) + layers[:, :, next_column] * right
    below = below[:, None]
    done = np.rint(wide[:, row] * (1 - below) + wide[:, next_row] * below).astype(np.uint8)
    return done[:-1], done[-1]


def levels(
    path: Path, west: float, south: float, east: float, north: float, move: Move = STILL
) -> str | None:
    """How to show a part of the picture at its best, in the words that `piece` takes.

    None if the picture is not in this part. Each colour has its own range, because the sea is
    dark in red and bright in blue.
    """
    left, right = (math.radians(lon) * HALF / math.pi for lon in (west, east))
    bottom, top = (math.asinh(math.tan(math.radians(v))) * HALF / math.pi for v in (south, north))
    across, up = _on_map(move, (bottom + top) / 2)
    left, right, bottom, top = left - across, right - across, bottom - up, top - up
    with open_raster(path, ("GTiff",)) as source:
        edge = source.bounds
        left, right = max(left, edge.left), min(right, edge.right)
        bottom, top = max(bottom, edge.bottom), min(top, edge.top)
        if right - left < source.transform.a or top - bottom < source.transform.a:
            return None
        window = source.window(left, bottom, right, top)
        shrink = max(1.0, window.width / SIDE, window.height / SIDE)
        shape = (max(1, round(window.height / shrink)), max(1, round(window.width / shrink)))
        # The same smaller copies as on the map, so that the values are the ones that are seen.
        part = source.read(
            out_shape=(source.count, *shape), window=window, resampling=Resampling.average
        )
        seen = source.read_masks(1, out_shape=shape, window=window) > 127
    if not seen.any():
        return None
    colours = part[:1] if len(part) < 3 else part[:3]
    ranges, middles = [], []
    darkest = min(np.percentile(band[seen], 1) for band in colours)
    for band in colours:
        dark, middle, upper, bright, top = np.percentile(band[seen], (1, 50, 84, 99.7, 100))
        # The sea is mostly noise. Stretched to the full range it would hide small targets, so
        # what stands out from it gets most of the range, as far as there is anything.
        targets = min(top, middle + NOISE * (upper - middle))
        low = min(255 - LEAST_RANGE, dark)
        high = min(255, max(bright, targets, low + LEAST_RANGE))
        # A little of the difference between the colours stays, so that the sea looks blue.
        low = max(0, low - FLOOR * (high - low) - TINT * (low - darkest))
        ranges.append(f"{low:.0f}-{high:.0f}")
        middles.append(min(0.99, max(0.01, (middle - low) / (high - low))))
    # Beside bright land the sea would be black. A curve lifts it.
    curve = min(1, max(0.5, math.log(MIDDLE) / math.log(sum(middles) / len(middles))))
    return f"{','.join(ranges)}@{100 * curve:.0f}"


def _stretched(pixels: np.ndarray, words: str) -> np.ndarray:
    ranges, curve = words.split("@")
    limits = [[int(v) for v in one.split("-")] for one in ranges.split(",")]
    limits = (limits * len(pixels))[: len(pixels)]
    steps = np.arange(256, dtype=np.float32)
    return np.stack(
        [
            (np.clip((steps - low) / max(1, high - low), 0, 1) ** (int(curve) / 100) * 255).astype(
                np.uint8
            )[band]
            for band, (low, high) in zip(pixels, limits, strict=True)
        ]
    )


def crop(path: Path, lon: float, lat: float, metres: float, move: Move = STILL) -> bytes | None:
    """A square of the picture with one target in the middle, for the gallery (REV-2)."""
    x = math.radians(lon) * HALF / math.pi
    y = math.asinh(math.tan(math.radians(lat))) * HALF / math.pi
    east, north = _on_map(move, y)
    x, y = x - east, y - north
    side = metres / math.cos(math.radians(lat))  # the map stretches with the latitude
    with open_raster(path, ("GTiff",)) as source:
        window = source.window(x - side / 2, y - side / 2, x + side / 2, y + side / 2)
        part = source.read(window=window, boundless=True, fill_value=0)
        if not part[-1].any():
            return None
    colours = np.repeat(part[:1], 3, axis=0) if len(part) < 3 else part[:3]
    picture = Image.fromarray(np.moveaxis(colours, 0, -1), "RGB")
    if picture.width < CROP:
        picture = picture.resize((CROP, CROP), Image.Resampling.BILINEAR)
    result = io.BytesIO()
    picture.save(result, "WEBP", quality=85, method=1)
    return result.getvalue()


# The map around the tiles has the same colours: COLOURS in interface/src/chart.ts.
LAND_COLOURS = {
    "light": ((248, 214, 130), (207, 232, 244)),
    "dark": ((77, 26, 58), (11, 58, 66)),
}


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
