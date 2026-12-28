"""Turns an operator's GeoTIFF or MBTiles file into a picture for the map (MAP-3)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import rasterio
from rasterio.enums import ColorInterp, Resampling
from rasterio.errors import RasterioError
from rasterio.warp import transform_bounds
from rasterio.windows import Window

from .picture import BLOCK, save_for_map
from .priority import lower_priority
from .products import ProductError
from .rasters import open_raster

MOST_PIXELS, MOST_BANDS = 4 * 10**9, 16


def make_orthophoto(path: Path, folder: Path) -> list[float]:
    """Writes `picture.tif` and returns its west, south, east and north."""
    lower_priority()
    try:
        with open_raster(path, (_format(path),), MOST_PIXELS, MOST_BANDS) as source:
            if source.crs is None:
                raise ProductError(f"{path.name} does not say where on the map it belongs.")
            if source.count < 1 or source.colorinterp[0] == ColorInterp.palette:
                raise ProductError(f"{path.name} uses a colour table. Export it as RGB.")
            draft = folder / "draft.tif"
            _copy(source, draft)
            bounds = transform_bounds(source.crs, "EPSG:4326", *source.bounds)
    except RasterioError as error:
        raise ProductError(
            f"{path.name} cannot be read. Use a GeoTIFF or an MBTiles file."
        ) from error
    save_for_map(draft, folder / "picture.tif")
    return [round(v, 7) for v in bounds]


def _format(path: Path) -> str:
    """Only these two. Other formats can name further files or addresses to open (SEC-3)."""
    try:
        with path.open("rb") as file:
            return "MBTiles" if file.read(15) == b"SQLite format 3" else "GTiff"
    except OSError as error:
        raise ProductError(f"{path.name} cannot be opened.") from error


def _copy(source: rasterio.DatasetReader, draft: Path) -> None:
    colours = [1, 2, 3] if source.count >= 3 else [1]
    low, high = _range(source, colours)
    options = {
        "driver": "GTiff",
        "width": source.width,
        "height": source.height,
        "count": len(colours) + 1,
        "dtype": "uint8",
        "crs": source.crs,
        "transform": source.transform,
        "tiled": True,
        "compress": "lzw",
        "BIGTIFF": "IF_SAFER",
    }
    with rasterio.open(draft, "w", **options) as file:
        names = [ColorInterp.red, ColorInterp.green, ColorInterp.blue]
        file.colorinterp = [
            *(names if len(colours) == 3 else [ColorInterp.gray]),
            ColorInterp.alpha,
        ]
        for row in range(0, source.height, BLOCK):
            for column in range(0, source.width, BLOCK):
                window = Window(
                    column,
                    row,
                    min(BLOCK, source.width - column),
                    min(BLOCK, source.height - row),
                )
                pixels = source.read(colours, window=window).astype(np.float32)
                shown = np.clip((pixels - low) / (high - low) * 255, 0, 255)
                seen = source.dataset_mask(window=window)
                file.write(np.concatenate([shown.astype(np.uint8), seen[None]]), window=window)


def _range(source: rasterio.DatasetReader, colours: list[int]) -> tuple[float, float]:
    """The values that become black and white. 8-bit pictures stay as they are."""
    if source.dtypes[0] == "uint8":
        return 0.0, 255.0
    shrink = max(1, max(source.width, source.height) // 1024)
    shape = (len(colours), max(1, source.height // shrink), max(1, source.width // shrink))
    sample = source.read(colours, out_shape=shape, masked=True, resampling=Resampling.nearest)
    values = sample.compressed()
    values = values[np.isfinite(values)]
    if not values.size:
        raise ProductError("The picture is empty.")
    low, high = (float(v) for v in np.percentile(values, (1, 99)))
    return low, high if high > low else low + 1
