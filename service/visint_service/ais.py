"""Imports AIS files of any supplier (AIS-1 to AIS-4).

Each supplier names its columns differently, so the app suggests what they mean and the
operator checks it. The answer is kept for the next file with the same columns.
"""

from __future__ import annotations

import csv
import json
import logging
import sqlite3
import struct
import uuid
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta, timezone
from itertools import islice
from pathlib import Path
from typing import Any, TextIO

import pyproj
import shapefile
from visint_contracts.api import AisColumns, AisFile, AisImport, AisLayer

from .areas import only_table, open_geopackage, projection
from .jobs import JobProblem
from .store import Store

log = logging.getLogger("visint")
SAVED_COLUMNS = "ais-columns.json"
MOST_BYTES = 20 * 10**9
MOST_BYTES_JSON = 10**8  # is read whole, and takes twenty times as much memory
LONGEST_LINE = 1_000_000
SECONDS_FOR_FILE = 3600  # with many millions of positions
LOOKED_AT = 200  # rows, to tell what a file holds
MOST_ON_MAP = 50_000
AT_ONCE = 20_000  # rows in one transaction, so that a running job can save in between
UNREADABLE = "This file cannot be read. Choose a CSV, shapefile, GeoPackage or GeoJSON."

# What suppliers call their columns, in letters and digits only. The likeliest comes first.
KNOWN = {
    "mmsi": ("mmsi", "sourcemmsi", "shipmmsi", "vesselmmsi", "mmsinumber", "userid"),
    "lon": ("lon", "longitude", "long", "londd", "longitudedd", "lng", "x"),
    "lat": ("lat", "latitude", "latdd", "latitudedd", "y"),
    "time": (
        "basedatetime", "timestamputc", "timeutc", "utc", "datetimeutc", "dtposutc", "dtutc",
        "timestamp", "datetime", "positiontime", "positiontimestamp", "msgtime", "receivedtime",
        "ts", "time", "date", "epoch", "unixtime", "t",
    ),
    "speed": ("sog", "speedoverground", "speedknots", "speedkn", "speedkts", "speed"),
    "course": ("cog", "courseoverground", "course", "coursedeg"),
    "length": ("length", "lengthm", "loa", "lengthoverall", "shiplength", "vessellength"),
}  # fmt: skip
FORMATS = (
    ("%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M", "%d-%m-%Y %H:%M:%S", "%d-%m-%Y %H:%M"),
    ("%m/%d/%Y %H:%M:%S", "%m/%d/%Y %H:%M", "%m-%d-%Y %H:%M:%S", "%m-%d-%Y %H:%M"),
    ("%d.%m.%Y %H:%M:%S", "%d.%m.%Y %H:%M", "%Y/%m/%d %H:%M:%S", "%Y/%m/%d %H:%M",
     "%d-%b-%Y %H:%M:%S", "%d %b %Y %H:%M:%S", "%Y%m%d%H%M%S"),
)  # fmt: skip


@dataclass
class Table:
    names: list[str]
    rows: Iterator[dict]
    has_places: bool = False  # each row then has its place under the empty name


def _plain(name: str) -> str:
    return "".join(c for c in name.lower() if c.isalnum())


# ---- reading ----


def _csv(path: Path) -> Iterator[Table]:
    encoding = "utf-8-sig"
    with path.open("rb") as file:
        beginning = file.read(200_000)
        try:
            beginning[: beginning.rfind(b"\n") + 1].decode(encoding)
        except UnicodeDecodeError:
            encoding = "cp1252"
    with path.open(encoding=encoding, errors="replace", newline="") as file:
        head = _line(file).replace("\0", "")
        separator = max(",;\t|", key=head.count)
        if separator not in head:
            raise JobProblem(UNREADABLE)
        [names] = csv.reader([head.strip("\r\n")], delimiter=separator)
        names = [name.strip().lstrip("# ") for name in names]
        lines = csv.reader(
            (line.replace("\0", "") for line in iter(lambda: _line(file), "")), delimiter=separator
        )
        yield Table(names, (dict(zip(names, line, strict=False)) for line in lines))


def _line(file: TextIO) -> str:
    line = file.readline(LONGEST_LINE)
    if len(line) == LONGEST_LINE:
        raise JobProblem(UNREADABLE)
    return line


def _shapefile(path: Path) -> Iterator[Table]:
    files = {".shp": path, ".shx": path.with_suffix(".shx"), ".dbf": path.with_suffix(".dbf")}
    if not files[".dbf"].is_file():
        raise JobProblem(f"{files['.dbf'].name} is missing. It belongs next to the .shp file.")
    move = _mover(path.with_suffix(".prj"))
    with (
        path.open("rb") as shp,
        files[".dbf"].open("rb") as dbf,
        closing(shapefile.Reader(shp=shp, dbf=dbf, encodingErrors="replace")) as reader,
    ):
        names = [one[0] for one in reader.fields if one[0] != "DeletionFlag"]

        def rows() -> Iterator[dict]:
            for one in reader.iterShapeRecords():
                if one.shape.shapeType != shapefile.NULL and one.shape.points:
                    yield dict(zip(names, one.record, strict=True)) | {
                        "": move(*one.shape.points[0][:2])
                    }

        yield Table(names, rows(), True)


def _mover(about: Path) -> Callable[[float, float], tuple[float, float]]:
    system = projection(about.read_text("latin-1")) if about.is_file() else None
    return _to_map(system)


def _to_map(system: pyproj.CRS | None) -> Callable[[float, float], tuple[float, float]]:
    if system is None or system.equals(pyproj.CRS(4326), ignore_axis_order=True):
        return lambda x, y: (x, y)
    return pyproj.Transformer.from_crs(system, 4326, always_xy=True).transform


def _geojson(path: Path) -> Iterator[Table]:
    if path.stat().st_size > MOST_BYTES_JSON:
        raise JobProblem("This GeoJSON is too large. Export it as CSV, which can be any size.")
    features = json.loads(path.read_text("utf-8-sig"))["features"]
    names = list(dict.fromkeys(n for f in features[:LOOKED_AT] for n in f["properties"] or {}))
    points = (f for f in features if (f.get("geometry") or {}).get("type") == "Point")
    yield Table(
        names,
        ((f["properties"] or {}) | {"": tuple(f["geometry"]["coordinates"][:2])} for f in points),
        True,
    )


def _geopackage(path: Path) -> Iterator[Table]:
    with open_geopackage(path, SECONDS_FOR_FILE) as db:
        for table, column, number in db.execute(
            "SELECT table_name, column_name, srs_id FROM gpkg_geometry_columns"
        ).fetchall():
            only_table(db, table)
            title = table.replace('"', '""')
            row = db.execute(
                "SELECT definition FROM gpkg_spatial_ref_sys WHERE srs_id = ?", (number,)
            ).fetchone()
            move = _to_map(projection(row[0]) if row and row[0] != "undefined" else None)
            found = db.execute(f'SELECT * FROM "{title}"')  # noqa: S608
            all_names = [one[0] for one in found.description]
            if (
                all_names.count(column) != 1
                or not db.execute(
                    f'SELECT 1 FROM "{title}" LIMIT 1'  # noqa: S608
                ).fetchone()
            ):
                continue

            def rows(
                found: sqlite3.Cursor = found,
                names: list[str] = all_names,
                column: str = column,
                move: Callable = move,
            ) -> Iterator[dict]:
                for values in found:
                    row = dict(zip(names, values, strict=True))
                    place = _point(row.pop(column))
                    if place:
                        yield row | {"": move(*place)}

            yield Table([name for name in all_names if name != column], rows(), True)
            return
    raise JobProblem("There are no positions in this file.")


def _point(blob: bytes | None) -> tuple[float, float] | None:
    if not blob or blob[:2] != b"GP":
        return None
    at = 8 + (0, 32, 48, 48, 64)[blob[3] >> 1 & 7]
    order = "<" if blob[at] else ">"
    if struct.unpack_from(f"{order}I", blob, at + 1)[0] % 1000 != 1:
        return None
    return struct.unpack_from(f"{order}2d", blob, at + 5)


@contextmanager
def _open(path: Path) -> Iterator[Table]:
    """The first table with positions. What goes wrong while it is read is told in plain words."""
    if not path.is_file():
        raise JobProblem("The file is not there any more.")
    if path.stat().st_size > MOST_BYTES:
        raise JobProblem("This file is too large. Export only the days and the sea you need.")
    readers = {
        ".shp": _shapefile, ".gpkg": _geopackage, ".geojson": _geojson, ".json": _geojson,
    }  # fmt: skip
    try:
        yield from readers.get(path.suffix.lower(), _csv)(path)
    except (JobProblem, sqlite3.IntegrityError):
        raise
    except sqlite3.OperationalError as error:
        raise JobProblem(UNREADABLE) from error
    except Exception as error:  # whatever a foreign file can cause
        log.warning("AIS file", exc_info=error)
        raise JobProblem(UNREADABLE) from error


# ---- understanding ----


def number(value: object, least: float, most: float) -> float | None:
    """Empty for everything that AIS or a supplier writes for "not known"."""
    try:
        found = float(str(value).replace(",", "."))
    except ValueError:
        return None
    return found if least <= found <= most else None


@dataclass
class Clock:
    """Reads the times of one file."""

    day_first: bool = True
    zone: timezone | None = None
    _last: list[str] = field(default_factory=list)

    def read(self, value: object) -> datetime | None:
        """In UTC. A time without a zone is taken in the zone of the file, or else in UTC."""
        found = self.parse(value)
        if found is None:
            return None
        if found.tzinfo is None:
            found = found.replace(tzinfo=self.zone or UTC)
        try:
            return found.astimezone(UTC)
        except (OverflowError, ValueError):
            return None

    def parse(self, value: object) -> datetime | None:
        text = value.isoformat() if hasattr(value, "isoformat") else str(value or "").strip()
        if not text:
            return None
        seconds = number(text, 1e8, 1e14) if len(text) != 14 else None  # not 20241221070219
        if seconds is not None:
            if seconds > 1e11:
                seconds /= 1000
            return datetime.fromtimestamp(seconds, UTC)
        try:
            return datetime.fromisoformat(text.removesuffix(" UTC"))
        except ValueError:
            pass
        text = text.removesuffix(" UTC").split(".")[0] if text.count(".") == 1 else text
        ours, other = (0, 1) if self.day_first else (1, 0)
        for form in (*self._last, *FORMATS[ours], *FORMATS[2], *FORMATS[other]):
            try:
                found = datetime.strptime(text, form)
            except ValueError:
                continue
            if form not in FORMATS[other]:
                self._last = [form]
            return found
        return None


def _is_utc(name: str, clock: Clock, values: list) -> bool:
    if "utc" in _plain(name) or "gmt" in _plain(name):
        return True
    times = [t for v in values if (t := clock.parse(v))]
    return bool(times) and (
        all(t.tzinfo for t in times) or all(str(v).endswith(" UTC") for v in values if v)
    )


def _unsure(values: list) -> bool:
    """True if the days and the months of all these dates could be exchanged."""
    first, second = Clock(True), Clock(False)
    pairs = [(first.parse(v), second.parse(v)) for v in values if v]
    pairs = [(a, b) for a, b in pairs if a and b]
    return any(a != b for a, b in pairs) and all(a.day <= 12 and b.day <= 12 for a, b in pairs)


def _suggest(names: list[str], has_places: bool) -> AisColumns:
    plain = {_plain(name): name for name in reversed(names)}
    found = {}
    for what, known in KNOWN.items():
        if has_places and what in ("lon", "lat"):
            continue
        found[what] = next((plain[k] for k in known if k in plain), None)
    return AisColumns(**found)


@dataclass(frozen=True)
class Report:
    mmsi: str
    time: datetime | None
    lon: float
    lat: float
    speed: float | None
    course: float | None
    length: float | None


def _report(row: dict, columns: AisColumns, clock: Clock) -> Report | None:
    """One row, or nothing if it has no target or no place."""
    if "" in row:
        lon, lat = number(row[""][0], -180, 180), number(row[""][1], -90, 90)
    else:
        lon = number(row.get(columns.lon or ""), -180, 180)
        lat = number(row.get(columns.lat or ""), -90, 90)
    if lon is None or lat is None or (lon == 0 and lat == 0):
        return None
    target = str(row.get(columns.mmsi or "", "")).strip().removesuffix(".0")
    if columns.mmsi and not (target.isdigit() and 1 <= len(target) <= 9):
        return None
    time = clock.read(row.get(columns.time)) if columns.time else None
    if columns.time and time is None:
        return None
    speed = number(row.get(columns.speed), 0, 102.2) if columns.speed else None
    course = number(row.get(columns.course), 0, 359.99) if columns.course else None
    length = number(row.get(columns.length), 1, 600) if columns.length else None
    return Report(target.zfill(9) if target else "", time, lon, lat, speed, course, length)


class Ais:
    def __init__(self, store: Store, folder: Path, changed: Callable[[], None]) -> None:
        self.store, self.saved, self._changed = store, folder / SAVED_COLUMNS, changed
        with store.transaction() as db:  # left by a crash during an import
            db.execute("DELETE FROM ais_layer WHERE positions IS NULL")

    def _kept(self) -> dict[str, dict]:
        try:
            return json.loads(self.saved.read_text("utf-8"))
        except (OSError, ValueError):
            return {}

    def look(self, path: Path, columns: AisColumns | None, day_first: bool = True) -> AisFile:
        """What is in a file, as far as its first rows show it."""
        with _open(path) as table:
            rows = list(islice(table.rows, LOOKED_AT))
            names, places = table.names, table.has_places
        if columns is None:
            kept = self._kept().get("|".join(sorted(names)))
            columns = AisColumns(**kept) if kept else _suggest(names, places)
        times = [row.get(columns.time) for row in rows] if columns.time else []
        unsure = _unsure(times)
        first = next((r for row in rows if (r := _report(row, columns, Clock(day_first)))), None)
        shown = {}
        if first:
            shown = {
                "Target": first.mmsi,
                "Place": f"{first.lat:.4f}, {first.lon:.4f}",
                "Time": f"{first.time:%d %b %Y, %H:%M}" if first.time else "",
                "Speed": "" if first.speed is None else f"{first.speed:g} knots",
                "Course": "" if first.course is None else f"{first.course:g}°",
                "Length": "" if first.length is None else f"{first.length:g} m",
            }
        return AisFile(
            names=names,
            has_places=places,
            columns=columns,
            first={k: v for k, v in shown.items() if v},
            zone_known=bool(columns.time) and _is_utc(columns.time, Clock(), times),
            order_unsure=unsure,
        )

    def add(self, request: AisImport) -> AisLayer:
        path, columns = Path(request.path), request.columns
        about = self.look(path, columns)
        if not about.has_places and not (columns.lon and columns.lat):
            raise JobProblem("Choose the columns with the longitude and the latitude.")
        if columns.time and not columns.mmsi:
            raise JobProblem("Choose the column with the target number (MMSI).")
        if columns.time and not about.zone_known and request.minutes_from_utc is None:
            raise JobProblem("This file does not say its time zone. Choose it.")
        shift = timedelta(minutes=request.minutes_from_utc or 0)
        clock = Clock(request.day_first, None if about.zone_known else timezone(shift))
        layer = uuid.uuid4().hex
        with self.store.transaction() as db:
            db.execute(
                "INSERT INTO ais_layer (id, name, source_path, column_mapping) VALUES (?, ?, ?, ?)",
                (layer, path.stem, str(path), columns.model_dump_json()),
            )
        try:
            self._fill(layer, path, columns, clock)
        except BaseException:
            with self.store.transaction() as db:
                db.execute("DELETE FROM ais_layer WHERE id = ?", (layer,))
            raise
        kept = self._kept() | {"|".join(sorted(about.names)): columns.model_dump()}
        self.saved.write_text(json.dumps(kept, indent=1), "utf-8")
        self._changed()
        return next(one for one in self.layers() if one.id == layer)

    def _fill(self, layer: str, path: Path, columns: AisColumns, clock: Clock) -> None:
        with _open(path) as table:
            reports = (r for row in table.rows if (r := _report(row, columns, clock)))
            some = False
            while part := list(islice(reports, AT_ONCE)):
                some = True
                with self.store.transaction() as db:
                    db.executemany(
                        """INSERT INTO ais_position (layer_id, mmsi, time_utc, lon, lat, speed_kn,
                                                     course_deg, length_m)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                        [
                            (
                                layer,
                                r.mmsi,
                                r.time and r.time.strftime("%Y-%m-%dT%H:%M:%SZ"),
                                r.lon,
                                r.lat,
                                r.speed,
                                r.course,
                                r.length,
                            )
                            for r in part
                        ],
                    )
            if not some:
                raise JobProblem(
                    "No positions could be read with these columns. Check the columns."
                )
        with self.store.transaction() as db:
            db.execute(
                """UPDATE ais_layer SET (first_utc, last_utc, targets, positions) =
                     (SELECT min(time_utc), max(time_utc), count(DISTINCT mmsi), count(*)
                        FROM ais_position WHERE layer_id = ais_layer.id)
                   WHERE id = ?""",
                (layer,),
            )
            _match_again(db)

    def remove(self, layer: str) -> None:
        with self.store.transaction() as db:
            db.execute("DELETE FROM ais_layer WHERE id = ?", (layer,))
            _match_again(db)
        self._changed()

    def layers(self) -> list[AisLayer]:
        with self.store.transaction() as db:
            rows = db.execute(
                """SELECT id, name, first_utc, last_utc, targets, positions FROM ais_layer
                    WHERE positions IS NOT NULL ORDER BY rowid"""
            ).fetchall()
        return [AisLayer(**row) for row in rows]

    def on_map(self) -> dict[str, Any]:
        """Targets in the images, and layers without times just as they are (AIS-4)."""
        with self.store.transaction() as db:
            rows = db.execute(
                """SELECT image_id AS image, mmsi, lon, lat, speed_kn AS speed,
                          course_deg AS course, length_m AS length, state, rejected_as AS why
                     FROM ais_target
                    UNION ALL
                   SELECT * FROM (
                       SELECT '', mmsi, lon, lat, speed_kn, course_deg, length_m, 'untimed', NULL
                         FROM ais_position
                        WHERE layer_id IN (SELECT id FROM ais_layer WHERE first_utc IS NULL
                                              AND positions IS NOT NULL)
                        LIMIT ?)""",
                (MOST_ON_MAP,),
            ).fetchall()
        return {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "geometry": {"type": "Point", "coordinates": [row["lon"], row["lat"]]},
                    "properties": {k: row[k] for k in row.keys() if k not in ("lon", "lat")},
                }
                for row in rows
            ],
        }


def _match_again(db: sqlite3.Connection) -> None:
    db.execute("UPDATE image SET match_due = 1 WHERE id IN (SELECT image_id FROM detection)")
