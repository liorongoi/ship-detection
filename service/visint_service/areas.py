"""Reads the area to search from a file (SRC-1): shapefile, GeoPackage, GeoJSON or KML."""

from __future__ import annotations

import json
import math
import re
import sqlite3
import struct
import time
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path

import pyproj
import shapefile
from defusedxml.ElementTree import parse
from visint_contracts.api import LoadedArea

from .jobs import JobProblem

Point = tuple[float, float]
MOST_BYTES = 50 * 10**6
MOST_CORNERS = 900
SECONDS_FOR_FILE = 60
UNREADABLE = (
    "This file cannot be read. Choose a shapefile, GeoPackage, GeoJSON or KML with an area."
)


def load(path: Path) -> LoadedArea:
    if not path.is_file():
        raise JobProblem("The file is not there any more.")
    if path.stat().st_size > MOST_BYTES:
        raise JobProblem("The file is too large. Choose one with only the area.")
    readers = {".shp": _shapefile, ".gpkg": _geopackage, ".kml": _kml}
    try:
        rings, system = readers.get(path.suffix.lower(), _geojson)(path)
        rings = [ring for ring in rings if len(ring) >= 3]
        if system is not None and not system.equals(pyproj.CRS(4326), ignore_axis_order=True):
            change = pyproj.Transformer.from_crs(system, 4326, always_xy=True).transform
            rings = [[change(*point) for point in ring] for ring in rings]
    except JobProblem:
        raise
    except Exception as error:  # whatever a foreign file can cause
        raise JobProblem(UNREADABLE) from error
    if not rings:
        raise JobProblem("There is no area in this file, only points or lines.")
    if not all(abs(x) <= 180 and abs(y) <= 90 for ring in rings for x, y in ring):
        raise JobProblem("The coordinates in this file are not on the map. Is its .prj file there?")
    exact = len(rings) == 1 and len(rings[0]) <= MOST_CORNERS
    ring = rings[0] if exact else _around([point for ring in rings for point in ring])
    if ring[0] != ring[-1]:
        ring = [*ring, ring[0]]
    return LoadedArea(
        area={"type": "Polygon", "coordinates": [[list(point) for point in ring]]},
        parts=len(rings),
        exact=exact,
    )


def _around(points: list[Point]) -> list[Point]:
    """The tightest outline without dents around all points."""
    points = sorted({(round(x, 6), round(y, 6)) for x, y in points})
    halves = []
    for ordered in (points, points[::-1]):
        half: list[Point] = []
        for p in ordered:
            while len(half) > 1 and _turn(half[-2], half[-1], p) <= 0:
                half.pop()
            half.append(p)
        halves += half[:-1]
    # A smooth outline of a big country can still have many corners.
    return halves[:: math.ceil(len(halves) / MOST_CORNERS)]


def _turn(a: Point, b: Point, c: Point) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _outer(geometry: dict) -> Iterator[list[Point]]:
    """The outer rings of any GeoJSON geometry."""
    kind = geometry.get("type")
    if kind == "GeometryCollection":
        for part in geometry["geometries"]:
            yield from _outer(part)
    elif kind in ("Polygon", "MultiPolygon"):
        shapes = geometry["coordinates"]
        for shape in [shapes] if kind == "Polygon" else shapes:
            yield [(float(p[0]), float(p[1])) for p in shape[0]]


def _geojson(path: Path) -> tuple[list, None]:
    content = json.loads(path.read_text("utf-8-sig"))
    features = content["features"] if content["type"] == "FeatureCollection" else [content]
    shapes = [f["geometry"] if f["type"] == "Feature" else f for f in features]
    return [ring for shape in shapes if shape for ring in _outer(shape)], None


# Names of files in a projection, which PROJ would open. The worker refuses them in images too.
FILE = re.compile(r"(init|file|grids)=|PARAMETERFILE|PROJ4_GRIDS", re.IGNORECASE)


def projection(text: str) -> pyproj.CRS:
    if FILE.search(text):
        raise JobProblem("The map projection of this file names another file.")
    return pyproj.CRS(text)


def _shapefile(path: Path) -> tuple[list, pyproj.CRS | None]:
    about = path.with_suffix(".prj")
    system = projection(about.read_text("latin-1")) if about.is_file() else None
    with path.open("rb") as shp, closing(shapefile.Reader(shp=shp)) as reader:
        rings = [
            ring
            for shape in reader.iterShapes()
            if shape.shapeType != shapefile.NULL
            for ring in _outer(shape.__geo_interface__)
        ]
    return rings, system


def _kml(path: Path) -> tuple[list, None]:
    rings = []
    for outline in parse(path).iterfind(".//{*}Polygon/{*}outerBoundaryIs//{*}coordinates"):
        points = [p.split(",") for p in (outline.text or "").split()]
        rings.append([(float(p[0]), float(p[1])) for p in points])
    return rings, None


@contextmanager
def open_geopackage(path: Path, seconds: float = SECONDS_FOR_FILE) -> Iterator[sqlite3.Connection]:
    """Read only, and no question may go on for ever."""
    with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)) as db:
        db.execute("PRAGMA trusted_schema = OFF")
        db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, MOST_BYTES)
        end = time.monotonic() + seconds
        db.set_progress_handler(lambda: time.monotonic() > end, 100_000)
        for table in ("gpkg_geometry_columns", "gpkg_spatial_ref_sys"):
            only_table(db, table)
        yield db


def only_table(db: sqlite3.Connection, name: str) -> None:
    """Refuses a view, which can hold a question that never ends."""
    row = db.execute(
        "SELECT type, sql FROM sqlite_schema WHERE name = ? COLLATE NOCASE", (name,)
    ).fetchone()
    if row is None or row[0] != "table" or not row[1].upper().startswith("CREATE TABLE"):
        raise ValueError(f"{name} is not a table")


def _geopackage(path: Path) -> tuple[list, pyproj.CRS | None]:
    rings: list = []
    with open_geopackage(path) as db:
        layers = db.execute(
            "SELECT table_name, column_name, srs_id FROM gpkg_geometry_columns"
        ).fetchall()
        for table, column, number in layers:
            only_table(db, table)
            name, shape = (text.replace('"', '""') for text in (table, column))
            found = [
                ring
                for (blob,) in db.execute(f'SELECT "{shape}" FROM "{name}"')  # noqa: S608
                if blob
                for ring in _binary(blob)
            ]
            if not found:
                continue
            row = db.execute(
                "SELECT definition FROM gpkg_spatial_ref_sys WHERE srs_id = ?", (number,)
            ).fetchone()
            return found, projection(row[0]) if row and row[0] != "undefined" else None
    return rings, None


def _binary(blob: bytes) -> Iterator[list[Point]]:
    """The outer rings in a GeoPackage geometry: a short header, then well-known binary."""
    if blob[:2] != b"GP":
        raise ValueError("not a GeoPackage geometry")
    box = (0, 32, 48, 48, 64)[blob[3] >> 1 & 7]
    yield from _parts(blob, 8 + box)[0]


def _parts(blob: bytes, at: int) -> tuple[list[list[Point]], int]:
    order = "<" if blob[at] else ">"
    code, count = struct.unpack_from(f"{order}II", blob, at + 1)
    kind, more = code % 1000, code // 1000
    at += 9
    rings: list[list[Point]] = []
    if kind == 3:
        size = 2 + (more in (1, 2)) + 2 * (more == 3)  # height, measure or both follow
        for number in range(count):
            (points,) = struct.unpack_from(f"{order}I", blob, at)
            numbers = struct.unpack_from(f"{order}{points * size}d", blob, at + 4)
            at += 4 + 8 * size * points
            if number == 0:
                rings.append(list(zip(numbers[::size], numbers[1::size], strict=True)))
    elif kind in (6, 7):
        for _ in range(count):
            found, at = _parts(blob, at)
            rings += found
    return rings, at
