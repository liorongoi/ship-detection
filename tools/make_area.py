"""Makes the area package: coastline, fixed objects and the offline map background.

    python tools/make_area.py FOLDER

Needs the internet once. The result is copied to computers that have none (INS-2).

Sources, which the app must credit:
  ESA WorldCover 2021 v200, CC BY 4.0: land and water, 10 m pixels
  Satlas marine infrastructure, Allen Institute for AI, ODC-BY 1.0: platforms and turbines
  Natural Earth, public domain: the coastline of the rest of the world, borders and places
"""

from __future__ import annotations

import argparse
import json
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import rasterio
from rasterio.features import sieve
from rasterio.transform import from_origin
from visint_worker.land import BLOCK, block_name

COVER = (
    "https://esa-worldcover.s3.eu-central-1.amazonaws.com/v200/2021/map/"
    "ESA_WorldCover_10m_2021_v200_{}_Map.tif"
)
OBJECTS = "https://storage.googleapis.com/satlas-explorer-public/outputs/marine/latest.geojson"
EARTH = "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/v5.1.2/geojson/"
# West, south, east, north, in whole blocks: the seas of the Middle East, and Panama.
AREAS = ((21, 9, 78, 39), (-84, 6, -75, 12))
NO_DATA, WATER = 0, 80
PIXELS = 9000  # for each block, so about 37 m
SMALLEST_ISLAND = 10  # pixels; smaller spots are often targets that lay still for a year
CREDIT = "ESA WorldCover 2021 (contains Copernicus Sentinel data) · Natural Earth · Satlas"


def ask(request: urllib.request.Request) -> bytes | None:
    """The answer, or None if there is no such file. Tries again when the line breaks."""
    for wait in (2, 10, 30, None):
        try:
            with urllib.request.urlopen(request, timeout=120) as answer:
                return answer.read()
        except urllib.error.HTTPError as error:
            if error.code in (403, 404):
                return None
            if (error.code < 500 and error.code != 429) or wait is None:
                raise
        except OSError:  # a lost connection, or no answer in time
            if wait is None:
                raise
        time.sleep(wait)
    raise AssertionError("not reached")


def download(url: str) -> bytes:
    content = ask(urllib.request.Request(url))
    if content is None:
        raise SystemExit(f"{url} is not there any more.")
    return content


def exists(url: str) -> bool:
    return ask(urllib.request.Request(url, method="HEAD")) is not None


def make_block(folder: Path, west: int, south: int) -> str:
    """Writes one block, or nothing if it is all sea. Returns its name."""
    name = block_name(west, south)
    target = folder / f"{name}.tif"
    if target.is_file() or not exists(COVER.format(name)):
        return name
    with rasterio.Env(
        GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",
        GDAL_HTTP_MAX_RETRY="5",
        GDAL_HTTP_RETRY_CODES="ALL",
    ):
        with rasterio.open(f"/vsicurl/{COVER.format(name)}") as source:
            cover = source.read(1, out_shape=(2 * PIXELS, 2 * PIXELS))
    water = (cover == WATER) | (cover == NO_DATA)
    # A pixel is water if any part of it is, so that canals and locks stay open.
    water = water.reshape(PIXELS, 2, PIXELS, 2).any(axis=(1, 3))
    land = sieve((~water).astype("uint8"), SMALLEST_ISLAND)
    land[water] = 0  # filling small ponds is not wanted
    draft = target.with_suffix(".new")
    with rasterio.open(
        draft,
        "w",
        driver="GTiff",
        width=PIXELS,
        height=PIXELS,
        count=1,
        dtype="uint8",
        nbits=1,
        crs="EPSG:4326",
        transform=from_origin(west, south + BLOCK, BLOCK / PIXELS, BLOCK / PIXELS),
        tiled=True,
        blockxsize=512,
        blockysize=512,
        compress="deflate",
        zlevel=9,
    ) as file:
        file.write(land, 1)
        file.build_overviews([4, 16], rasterio.enums.Resampling.nearest)
    draft.replace(target)
    return name


def make_land(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    corners = [
        (west, south)
        for a in AREAS
        for west in range(a[0], a[2], BLOCK)
        for south in range(a[1], a[3], BLOCK)
    ]
    with ThreadPoolExecutor(4) as pool:
        names = list(pool.map(lambda c: make_block(folder, *c), corners))
    (folder / "blocks.json").write_text(json.dumps(sorted(names)), "utf-8")
    print(f"{len(names)} blocks, {len(list(folder.glob('*.tif')))} with land")


def make_objects(path: Path) -> None:
    objects = [
        [
            *(round(v, 6) for v in feature["geometry"]["coordinates"]),
            feature["properties"]["category"].removeprefix("offshore_"),
        ]
        for feature in json.loads(download(OBJECTS))["features"]
    ]
    path.write_text(json.dumps({"name": "satlas-marine", "objects": sorted(objects)}), "utf-8")
    print(f"{len(objects)} fixed objects")


def _round(values: list) -> list:
    if isinstance(values[0], (int, float)):
        return [round(v, 4) for v in values]
    return [_round(v) for v in values]


def make_background(path: Path) -> None:
    """The whole world, coarsely, in one GeoJSON file. Close up, the land blocks take over."""
    features = []
    for kind, name, keep in (
        ("land", "ne_50m_land", ()),
        ("lake", "ne_50m_lakes", ()),
        ("border", "ne_50m_admin_0_boundary_lines_land", ()),
        ("place", "ne_10m_populated_places_simple", ("name", "scalerank")),
        ("sea", "ne_10m_geography_marine_polys", ("name", "scalerank")),
    ):
        for feature in json.loads(download(f"{EARTH}{name}.geojson"))["features"]:
            about = {k.lower(): v for k, v in feature["properties"].items()}
            geometry = feature["geometry"]
            if kind == "sea":  # only its name is shown, in the middle
                points = np.array(
                    max(
                        [geometry["coordinates"]]
                        if geometry["type"] == "Polygon"
                        else geometry["coordinates"],
                        key=lambda polygon: len(polygon[0]),
                    )[0]
                )
                middle = (points.min(axis=0) + points.max(axis=0)) / 2
                geometry = {"type": "Point", "coordinates": middle.tolist()}
            geometry["coordinates"] = _round(geometry["coordinates"])
            properties = {"kind": kind, **{k: about[k] for k in keep if about.get(k) is not None}}
            features.append({"type": "Feature", "properties": properties, "geometry": geometry})
    content = {"type": "FeatureCollection", "credit": CREDIT, "features": features}
    path.write_text(json.dumps(content, ensure_ascii=False, separators=(",", ":")), "utf-8")
    print(f"{len(features)} shapes in the background")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("folder", type=Path)
    folder = parser.parse_args().folder
    folder.mkdir(parents=True, exist_ok=True)
    make_objects(folder / "fixed_objects.json")
    make_background(folder / "background.json")
    make_land(folder / "land")


if __name__ == "__main__":
    main()
