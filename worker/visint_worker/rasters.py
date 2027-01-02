"""Opens image files that came from outside (SEC-2, SEC-3).

GDAL knows more than a hundred formats. Some are only a text that names an address, which it then
visits, whatever the app's internet switch says. Even a TIFF can name another file, in a tag or
in a file beside it. So each file is opened as one of a few formats only, files beside it are not
looked at, and one that names another file is refused.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

import numpy as np
import rasterio
from rasterio.enums import Interleaving
from rasterio.errors import RasterioIOError

MOST_BANDS = 3  # the cloud map of Sentinel-2; every other band has a file of its own
IMAGES = ("GTiff", "JP2OpenJPEG")
# Larger than any Sentinel or Landsat band. A block is unpacked whole.
MOST_PIXELS, MOST_IN_BLOCK = 60_000**2, 150 * 10**6  # bytes

# PROJ opens files as well: grids that a map projection names, at any address that it gives.
FILE_IN_CRS = re.compile(
    r"\b(init|file|geoidgrids)=|grids=(?!@null[\s\"])|PARAMETERFILE|PROJ4_GRIDS(?!\",\"@null\")",
    re.IGNORECASE,
)

# For everything that GDAL does in this program. The address leads nowhere.
for name, value in {
    "GDAL_DISABLE_READDIR_ON_OPEN": "EMPTY_DIR",
    "GDAL_PAM_ENABLED": "NO",
    "GDAL_HTTP_PROXY": "127.0.0.1:9",
    "GDAL_HTTPS_PROXY": "127.0.0.1:9",
    "CPL_VSIL_CURL_ALLOWED_EXTENSIONS": "none",
    "GDAL_DRIVER_PATH": "disable",
}.items():
    os.environ[name] = value


def open_raster(
    path: str | Path,
    formats: tuple[str, ...] = IMAGES,
    most_pixels: int = MOST_PIXELS,
    most_bands: int = MOST_BANDS,
) -> rasterio.DatasetReader:
    """Like `rasterio.open`, and with the same error for what is refused."""
    problem: Exception | None = None
    for form in formats:
        try:
            source = rasterio.open(path, driver=form)
        except RasterioIOError as error:
            problem = problem or error
            continue
        try:
            _check(source, most_pixels, most_bands)
        except BaseException:
            source.close()
            raise
        return source
    raise RasterioIOError(f"{path} is not an image of a known kind") from problem


def _check(source: rasterio.DatasetReader, most_pixels: int, most_bands: int) -> None:
    if not 1 <= source.count <= most_bands:
        raise RasterioIOError("This image has no bands, or too many.")
    tags = [source.tags(band, ns="OVERVIEWS") for band in (0, *source.indexes)]
    if any(tags) or source.tags(ns="GEOLOCATION"):
        raise RasterioIOError("This image names another file.")
    for crs in (source.crs, source.gcps[1]):
        if crs and FILE_IN_CRS.search(crs.to_wkt()):
            raise RasterioIOError("The map projection of this image names another file.")
    if source.width * source.height > most_pixels:
        raise RasterioIOError("This image has too many pixels.")
    height, width = source.block_shapes[0]
    size = height * width * np.dtype(source.dtypes[0]).itemsize
    if source.interleaving != Interleaving.band:  # one block holds all bands
        size *= source.count
    if size > MOST_IN_BLOCK:
        raise RasterioIOError("This image is not divided into pieces.")
