"""Makes the copies of an image that the map shows (MAP-6).

Each view is one 8-bit file on the map's own grid with smaller copies inside, so any
piece at any zoom is one quick read. The original is never needed for the map again.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path

import numpy as np
import rasterio
from rasterio.enums import ColorInterp
from rasterio.shutil import copy
from rasterio.transform import GCPTransformer
from rasterio.windows import Window
from visint_contracts.detector import Satellite

from .priority import lower_priority
from .products import Product
from .scenes import (
    LandsatScene,
    Pixels,
    Scene,
    Sentinel1Scene,
    Sentinel2Scene,
    at_sea_level,
    read_window,
)
from .tiling import Tile

BLOCK = 1024
STEP = 64


class _Sentinel2(Sentinel2Scene):
    every = ("B04", "B03", "B02", "B08")


class _Landsat(LandsatScene):
    every = ("B4", "B3", "B2", "B5", "B8")


class _Sentinel1(Sentinel1Scene):
    """The same grid as the detector uses, read in a quicker way.

    The bending through the control points is worked out for every 64th pixel and is almost
    straight in between. The detector needs GDAL's own cubic pixels, but the eye does not.
    """

    def __init__(self, product: Product) -> None:
        super().__init__(product)
        self._files = [self._source(product.bands[band]) for band in ("VV", "VH")]
        points, _ = self._files[0].gcps
        points = at_sea_level(points, self._files[0].width, product.sea_level)
        self._bent = GCPTransformer(points, tps=True)

    def read(self, tile: Tile) -> Pixels:
        ways = np.arange(0, tile.size + STEP, STEP)
        columns, rows = np.meshgrid(tile.column + ways + 0.5, tile.row + ways + 0.5)
        lons, lats = self.lonlat(columns.ravel(), rows.ravel())
        found = self._bent.rowcol(lons, lats, op=np.asarray)
        # From the middle of the pixels, which lies at a half.
        y, x = (_between(np.reshape(v, columns.shape), tile.size) - 0.5 for v in found)
        top, left = int(np.floor(y.min())), int(np.floor(x.min()))
        height, width = int(y.max()) - top + 2, int(x.max()) - left + 2
        across, down = x.astype(np.int64) - (x < 0), y.astype(np.int64) - (y < 0)
        right, below = (x - across).astype(np.float32), (y - down).astype(np.float32)
        at = (down - top) * width + across - left
        layers = []
        for file in self._files:
            raw = read_window(file, left, top, width, height).ravel()
            corners = [raw[at + move].astype(np.float32) for move in (0, 1, width, width + 1)]
            upper = corners[0] * (1 - right) + corners[1] * right
            lower = corners[2] * (1 - right) + corners[3] * right
            layer = upper * (1 - below) + lower * below
            layers.append(np.where(np.minimum.reduce(corners) > 0, layer, 0))
        return np.stack(layers)


def _between(coarse: np.ndarray, size: int) -> np.ndarray:
    """Values for every pixel from those of every 64th, along straight lines."""
    ways = np.arange(size) / STEP
    first = ways.astype(int)
    part = ways - first
    wide = coarse[:, first] * (1 - part) + coarse[:, first + 1] * part
    return wide[first] * (1 - part)[:, None] + wide[first + 1] * part[:, None]


def _sentinel1(pixels: Pixels) -> dict[str, Pixels]:
    # The square root keeps a dark sea visible beside very bright targets.
    vv, vh = np.sqrt(pixels / np.array([900, 400], np.float32)[:, None, None])
    return {"vv": vv[None], "vh": vh[None]}


def _sentinel2(pixels: Pixels) -> dict[str, Pixels]:
    red, green, blue, infrared = pixels / 3000
    return {"true": np.stack([red, green, blue]), "nir": np.stack([infrared, red, green])}


def _landsat(pixels: Pixels) -> dict[str, Pixels]:
    red, green, blue, infrared, sharp = np.clip(pixels - 5000, 1, None) / 12000
    # The 15 m band gives the detail and the 30 m bands give the colour.
    gain = np.clip(sharp / ((red + green) / 2), 0.3, 3)
    red, green, blue, infrared = (band * gain for band in (red, green, blue, infrared))
    return {"true": np.stack([red, green, blue]), "nir": np.stack([infrared, red, green])}


RECIPES: dict[Satellite, tuple[Callable[[Product], Scene], Callable[[Pixels], dict]]] = {
    Satellite.SENTINEL_1: (_Sentinel1, _sentinel1),
    Satellite.SENTINEL_2: (_Sentinel2, _sentinel2),
    Satellite.LANDSAT_8: (_Landsat, _landsat),
    Satellite.LANDSAT_9: (_Landsat, _landsat),
}
VIEWS = {
    Satellite.SENTINEL_1: ("vv", "vh"),
    Satellite.SENTINEL_2: ("true", "nir"),
    Satellite.LANDSAT_8: ("true", "nir"),
    Satellite.LANDSAT_9: ("true", "nir"),
}


def make_picture(product: Product, folder: Path) -> None:
    """Writes `<view>.tif` for each view. A file appears only when it is complete."""
    lower_priority()
    folder.mkdir(parents=True, exist_ok=True)
    opener, recipe = RECIPES[product.satellite]
    views = VIEWS[product.satellite]
    drafts = {view: folder / f"{view}.draft.tif" for view in views}
    with opener(product) as scene:
        files = {}
        try:
            for view in views:
                files[view] = _draft(drafts[view], scene, 1 if view in ("vv", "vh") else 3)
            for row in range(0, scene.height, BLOCK):
                for column in range(0, scene.width, BLOCK):
                    _fill(scene, recipe, files, column, row)
        finally:
            for file in files.values():
                file.close()
    for view in views:
        save_for_map(drafts[view], folder / f"{view}.tif")


def save_for_map(draft: Path, target: Path) -> None:
    """Moves a picture to the map's grid, with smaller copies inside, and deletes the draft."""
    new = target.with_suffix(".new.tif")
    copy(
        draft,
        new,
        driver="COG",
        TILING_SCHEME="GoogleMapsCompatible",
        COMPRESS="JPEG",
        QUALITY="88",
        WARP_RESAMPLING="BILINEAR",
        OVERVIEW_RESAMPLING="AVERAGE",
        NUM_THREADS="2",
        BIGTIFF="IF_SAFER",
    )
    draft.unlink()
    os.replace(new, target)


def _draft(path: Path, scene: Scene, colours: int) -> rasterio.io.DatasetWriter:
    file = rasterio.open(
        path,
        "w",
        driver="GTiff",
        width=scene.width,
        height=scene.height,
        count=colours + 1,
        dtype="uint8",
        crs=scene.crs.to_wkt(),
        transform=scene.transform,
        tiled=True,
        blockxsize=512,
        blockysize=512,
        compress="lzw",
        BIGTIFF="IF_SAFER",
    )
    grey, rgb = [ColorInterp.gray], [ColorInterp.red, ColorInterp.green, ColorInterp.blue]
    file.colorinterp = [*(grey if colours == 1 else rgb), ColorInterp.alpha]
    return file


def _fill(scene: Scene, recipe: Callable, files: dict, column: int, row: int) -> None:
    pixels = scene.read(Tile(column, row, BLOCK))
    seen = pixels.all(axis=0) if len(pixels) > 2 else pixels.any(axis=0)
    if not seen.any():
        return
    width, height = min(BLOCK, scene.width - column), min(BLOCK, scene.height - row)
    window = Window(column, row, width, height)
    for view, values in recipe(pixels).items():
        shown = np.clip(values * 255, 0, 255).astype(np.uint8)
        layers = np.concatenate([shown, np.where(seen, 255, 0).astype(np.uint8)[None]])
        files[view].write(layers[:, :height, :width], window=window)
