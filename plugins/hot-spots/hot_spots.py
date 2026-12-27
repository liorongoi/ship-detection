"""An example of a command-line tool: reads a GeoTIFF, writes GeoJSON, knows nothing of the app.

    python hot_spots.py input.tif output.geojson

Fires and gas flares shine most in the longest infrared band. This is a simple rule to copy from,
not a tested detector.
"""

import json
import sys

import numpy as np
import rasterio
from rasterio.features import shapes
from rasterio.warp import transform


def main(given, answer):
    with rasterio.open(given) as file:
        red, short, long = file.read()  # B04, B11 and B12, times 10 000
        place, crs = file.transform, file.crs
    hot = (long > 4000) & (long > 1.3 * short) & (long > 2 * red) & (red > 0)
    features = []
    for shape, _ in shapes(hot.astype("uint8"), mask=hot):
        x, y = np.array(shape["coordinates"][0]).T
        rows, columns = slice(int(y.min()), int(y.max())), slice(int(x.min()), int(x.max()))
        heat = float((long / np.maximum(short, 1))[rows, columns].max())
        ring = [place * corner for corner in shape["coordinates"][0]]
        lons, lats = transform(crs, "EPSG:4326", *zip(*ring, strict=True))
        features.append(
            {
                "type": "Feature",
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [list(zip(lons, lats, strict=True))],
                },
                "properties": {"score": min(0.99, heat / 3)},
            }
        )
    with open(answer, "w", encoding="utf-8") as file:
        json.dump({"type": "FeatureCollection", "features": features}, file)


if __name__ == "__main__":
    main(*sys.argv[1:])
