"""Which pieces of a map or of heights cover a place, and how to ask for them (GEO-2)."""

from __future__ import annotations

import math
import re
import urllib.parse
from collections.abc import Iterator

from pyproj import CRS, Transformer
from pyproj.exceptions import ProjError

from .map_addresses import with_query
from .map_model import COPERNICUS, HALF, MERCATOR, Kept, Piece, north_first, unit_m
from .problems import JobProblem

DEEPEST = 22


Box = tuple[float, float, float, float]  # west, south, east, north


def pieces_of(one: Kept, box: Box, pixel_m: float) -> Iterator[Piece]:
    """The requests that cover a box, with pixels of about this size on the ground or smaller.

    One after the other, because a service may cut its map into any number of pieces.
    """
    middle = (box[1] + box[3]) / 2
    if one.id == "copernicus":
        return (_copernicus(lon, lat) for lon in _degrees(box[0], box[2])
                for lat in _degrees(box[1], box[3]))  # fmt: skip
    if one.kind in ("xyz", "online"):
        return _tiles(one, box, pixel_m, middle)
    if one.kind == "wmts":
        return _matrix_tiles(one, box, pixel_m, middle)
    crs = one.about.get("crs") or MERCATOR
    left, bottom, right, top = _project(box, crs)
    flat = CRS.from_user_input(crs).is_geographic
    stretch = math.cos(math.radians(middle))
    across = pixel_m / unit_m(crs) / (stretch if flat or crs == MERCATOR else 1)
    down = pixel_m / unit_m(crs) / (stretch if crs == MERCATOR else 1)
    side = int(one.about.get("side", 2048))
    width = min(side, max(16, math.ceil((right - left) / across)))
    height = min(side, max(16, math.ceil((top - bottom) / down)))
    return iter([_picture(one, crs, (left, bottom, right, top), width, height)])


def _project(box: Box, crs: str) -> Box:
    try:
        return Transformer.from_crs("OGC:CRS84", crs, always_xy=True).transform_bounds(*box)
    except ProjError as error:
        raise JobProblem("This map does not reach the place of the image.") from error


def _picture(one: Kept, crs: str, box: Box, width: int, height: int) -> Piece:
    left, bottom, right, top = box
    if one.kind == "wms":
        new = not one.about["version"].startswith("1.1")
        north = new and north_first(crs)
        corners = (bottom, left, top, right) if north else box
        query = {
            "service": "WMS", "request": "GetMap", "version": "1.3.0" if new else "1.1.1",
            "layers": one.layer, "styles": "", 
            "crs" if new else "srs": one.about["called"],
            "bbox": ",".join(f"{v:.9f}" for v in corners), "width": width, "height": height,
            "format": one.about["format"], "transparent": "true",
        }  # fmt: skip
        url = with_query(one.address, query)
    elif one.kind == "wcs":
        query = {
            "service": "WCS", "request": "GetCoverage", "version": "2.0.1",
            "coverageId": one.layer, "format": "image/tiff",
        }  # fmt: skip
        url = with_query(one.address, query)
        across, up = one.about["axes"]
        url += f"&subset={across}({left:.7f},{right:.7f})&subset={up}({bottom:.7f},{top:.7f})"
    else:
        heights = one.purpose == "heights"
        image = one.about["server"] == "ImageServer"
        query = {
            "bbox": ",".join(f"{v:.3f}" for v in box), "bboxSR": 3857, "imageSR": 3857,
            "size": f"{width},{height}", "f": "image", "format": "tiff" if heights else "jpg",
        }  # fmt: skip
        if heights:
            query["pixelType"] = "F32"
        url = with_query(f"{one.address.rstrip('/')}/{'exportImage' if image else 'export'}", query)
    return Piece(
        url, crs, left, top, (right - left) / width, (top - bottom) / height, width, height
    )


def _tiles(one: Kept, box: Box, pixel_m: float, middle: float) -> Iterator[Piece]:
    whole = 2 * HALF * math.cos(math.radians(middle)) / 256  # metres of a pixel at level 0
    z = math.ceil(math.log2(whole / pixel_m) - 0.2)
    z = min(max(z, 0), int(one.about.get("deepest", 19)))
    left, bottom, right, top = _project(box, MERCATOR)
    size = 2 * HALF / 2**z
    last = 2**z - 1
    return (
        piece
        for y in _steps((HALF - top) / size, (HALF - bottom) / size, last)
        for x in _steps((left + HALF) / size, (right + HALF) / size, last)
        if (piece := map_tile(one, z, x, y))
    )


def _steps(first: float, last: float, most: int) -> range:
    return range(max(0, math.floor(first)), min(most, math.floor(last)) + 1)


def _degrees(low: float, high: float) -> range:
    return range(math.floor(low), math.floor(high) + 1)


def map_tile(one: Kept, z: int, x: int, y: int) -> Piece | None:
    """One piece of a web map, for the map background or to compare with."""
    size = 2 * HALF / 2**z
    left, top = x * size - HALF, HALF - y * size
    if one.kind in ("xyz", "online"):
        if z > int(one.about.get("deepest", 19)):
            return None
        url = one.address
        for key, value in {"{z}": z, "{x}": x, "{y}": y, "{-y}": 2**z - 1 - y}.items():
            url = url.replace(key, str(value))
        return Piece(url, MERCATOR, left, top, size / 256, size / 256, 256, 256)
    if one.kind == "wmts":
        if one.about["crs"] != MERCATOR:
            return None
        for level in one.about["levels"]:
            span = level["pixel"] * level["side"][0]
            if abs(span / size - 1) < 1e-3 and abs(level["left"] + HALF) < span / 100:
                return _matrix_tile(one, level, x, y)
        return None
    if one.about.get("crs", MERCATOR) != MERCATOR:
        return None
    return _picture(one, MERCATOR, (left, top - size, left + size, top), 256, 256)


def _matrix_tiles(one: Kept, box: Box, pixel_m: float, middle: float) -> Iterator[Piece]:
    crs, levels = one.about["crs"], sorted(one.about["levels"], key=lambda v: -v["pixel"])
    unit = unit_m(crs) * (math.cos(math.radians(middle)) if crs == MERCATOR else 1)
    level = next((v for v in levels if v["pixel"] * unit <= pixel_m * 1.15), levels[-1])
    left, bottom, right, top = _project(box, crs)
    wide, high = (level["pixel"] * s for s in level["side"])
    return (
        _matrix_tile(one, level, x, y)
        for y in _steps((level["top"] - top) / high, (level["top"] - bottom) / high,
                        level["count"][1] - 1)
        for x in _steps((left - level["left"]) / wide, (right - level["left"]) / wide,
                        level["count"][0] - 1)
    )  # fmt: skip


def _matrix_tile(one: Kept, level: dict, x: int, y: int) -> Piece:
    about = one.about
    if about["template"]:
        url = about["template"]
        for key, value in {
            "Style": about["style"], "TileMatrixSet": about["set"], "TileMatrix": level["name"],
            "TileRow": y, "TileCol": x,
        }.items():  # fmt: skip
            url = re.sub(f"{{{key}}}", lambda _, v=value: urllib.parse.quote(str(v), safe=":"), url,
                         flags=re.IGNORECASE)  # fmt: skip
    else:
        url = with_query(
            about["kvp"] or one.address,
            {"service": "WMTS", "request": "GetTile", "version": "1.0.0", "layer": one.layer,
             "style": about["style"], "format": about["format"], "tilematrixset": about["set"],
             "tilematrix": level["name"], "tilerow": y, "tilecol": x},
        )  # fmt: skip
    wide, high = level["side"]
    pixel = level["pixel"]
    return Piece(
        url, about["crs"], level["left"] + x * wide * pixel, level["top"] - y * high * pixel,
        pixel, pixel, wide, high,
    )  # fmt: skip


def _copernicus(lon: int, lat: int) -> Piece:
    place = (f"{'S' if lat < 0 else 'N'}{abs(lat):02}_00_"
             f"{'W' if lon < 0 else 'E'}{abs(lon):03}_00")  # fmt: skip
    name = f"Copernicus_DSM_COG_30_{place}_DEM"
    # The file itself says where it lies, because its pixels get wider towards the poles.
    return Piece(f"{COPERNICUS}/{name}/{name}.tif", "EPSG:4326", lon, lat + 1, 0, 0, 0, 0)


def deepest(one: Kept) -> int | None:
    """The last level at which a source can lie under the images. None if its grid does not fit."""
    if one.purpose != "map" or one.kind == "folder":
        return None
    if one.kind in ("xyz", "online"):
        return int(one.about.get("deepest", 19))
    if one.kind == "wmts":
        return max((z for z in range(DEEPEST + 1) if map_tile(one, z, 0, 0)), default=None)
    return 20 if one.about.get("crs", MERCATOR) == MERCATOR else None


def look_at(one: Kept) -> Box:
    """A place for the small picture of a check."""
    if one.kind == "wcs":
        lon, lat = one.about["middle"]
        return (lon - 0.01, lat - 0.01, lon + 0.01, lat + 0.01)
    if one.kind == "wmts" and one.about["levels"]:
        level = min(one.about["levels"], key=lambda v: v["count"][0] * v["count"][1])
        x = level["left"] + level["pixel"] * level["side"][0] * level["count"][0] / 2
        y = level["top"] - level["pixel"] * level["side"][1] * level["count"][1] / 2
        lon, lat = Transformer.from_crs(one.about["crs"], "OGC:CRS84", always_xy=True).transform(
            x, y
        )
        if math.isfinite(lon) and math.isfinite(lat):
            return (lon - 0.01, lat - 0.01, lon + 0.01, lat + 0.01)
    return (-60.0, -50.0, 60.0, 60.0)
