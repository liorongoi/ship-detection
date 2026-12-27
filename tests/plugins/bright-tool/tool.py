"""A command-line tool for the tests: a point in degrees for each pixel above 9000."""

import json
import sys

import numpy as np
import rasterio
from rasterio.warp import transform

with rasterio.open(sys.argv[1]) as file:
    pixels = file.read(1)
    rows, columns = np.nonzero(pixels > 9000)
    xs, ys = file.transform * (columns + 0.5, rows + 0.5)
    lons, lats = transform(file.crs, "EPSG:4326", xs, ys) if len(rows) else ([], [])
features = [
    {
        "type": "Feature",
        "geometry": {"type": "Point", "coordinates": place},
        "properties": {"score": 0.9, "class": "tank", "length_m": 40},
    }
    for place in zip(lons, lats, strict=True)
]
with open(sys.argv[2], "w", encoding="utf-8") as file:
    json.dump({"type": "FeatureCollection", "features": features}, file)
