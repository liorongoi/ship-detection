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
from rasterio.windows import Window
from shipdet_contracts.detector import Satellite

from .priority import lower_priority
from .products import Product
from .scenes import LandsatScene, Pixels, Scene, Sentinel1Scene, Sentinel2Scene
from .tiling import Tile

BLOCK = 1024


class _Sentinel2(Sentinel2Scene):
    order = ("B04", "B03", "B02", "B08")


class _Landsat(LandsatScene):
    order = ("B4", "B3", "B2", "B5", "B8")


def _sentinel1(pixels: Pixels) -> dict[str, Pixels]:
    # The square root keeps a dark sea visible beside very bright ships.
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
    Satellite.SENTINEL_1: (Sentinel1Scene, _sentinel1),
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
