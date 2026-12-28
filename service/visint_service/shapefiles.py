"""Writes one shapefile for each image, and never leaves a damaged one (OUT-1 to OUT-8).

A shapefile is five files, and no system replaces five files in one step. So the new
set is written in a folder of its own and checked, and that folder is then renamed to
`.ready-…`. From that moment the new set counts: if the swap is interrupted, the next
start finishes it. If another program holds one of the old files open, the old set is
put back whole and the swap is tried again later.
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
import shutil
import sqlite3
import threading
import time
from collections.abc import Callable, Iterable
from pathlib import Path

import shapefile
from visint_contracts.plugin import Plugin

from .store import RESERVED, Store

log = logging.getLogger("visint")

PARTS = (".shp", ".shx", ".dbf", ".prj", ".cpg")
EXTRA = ("_outline", "_wake")  # the optional files beside the one with the points
UNKNOWN = -9999
WGS84 = (
    'GEOGCS["GCS_WGS_1984",DATUM["D_WGS_1984",SPHEROID["WGS_1984",6378137.0,298.257223563]],'
    'PRIMEM["Greenwich",0.0],UNIT["Degree",0.0174532925199433]]'
)
# Name, type, size, decimals.
FIELDS = (
    ("DET_ID", "C", 36, 0),
    ("IMG_NAME", "C", 254, 0),
    ("SATELLITE", "C", 8, 0),
    ("TIME_UTC", "C", 20, 0),
    ("LAT", "N", 12, 7),
    ("LON", "N", 12, 7),
    ("SCORE", "N", 10, 4),
    ("CONFID", "N", 10, 4),
    ("LENGTH_M", "N", 10, 1),
    ("WIDTH_M", "N", 10, 1),
    ("HEADING", "N", 10, 1),
    ("SPEED_KN", "N", 10, 1),
    ("AREA_M2", "N", 18, 1),
    ("CLASS", "C", 24, 0),
    ("MOTION", "C", 10, 0),
    ("MOTION_BY", "C", 10, 0),
    ("WAKE", "C", 3, 0),
    ("SOURCE", "C", 6, 0),
    ("REVIEW", "C", 10, 0),
    ("AIS_STAT", "C", 12, 0),
    ("MMSI", "C", 9, 0),
    ("AIS_DIST_M", "N", 10, 1),
    ("FLAGS", "C", 100, 0),
    ("ZONE", "C", 24, 0),
    ("MODEL", "C", 40, 0),
)
TARGET_FIELDS = tuple(f for f in FIELDS if f[0] != "WAKE")
# Ships leave wakes. Their table has the columns of Navalytics, for maps that were made with it.
SHIP_FIELDS = tuple(
    ("SHIP_TYPE", *f[1:]) if f[0] == "CLASS" else f for f in FIELDS if f[0] != "AREA_M2"
)
WAKE_FIELDS = tuple(f for f in FIELDS if f[0] in ("DET_ID", "IMG_NAME", "TIME_UTC", "CONFID"))

# Targets that belong in the file: not declined, and not removed by a filter unless the
# operator accepted them after all (FLT-4, REV-5).
TARGETS = """
    SELECT d.*, i.name AS image_name, i.satellite, i.time_utc, j.detector, j.detector_version,
           m.distance_m, p.mmsi, w.line AS wake, w.confidence AS wake_confidence
      FROM detection d
      JOIN image i ON i.id = d.image_id
      LEFT JOIN job j ON j.id = d.job_id
      LEFT JOIN ais_match m ON m.detection_id = d.id
      LEFT JOIN ais_position p ON p.id = m.position_id
      LEFT JOIN wake w ON w.detection_id = d.id AND d.motion = 'moving'
     WHERE d.image_id = ? AND d.review <> 'declined'
       AND (d.source = 'manual' OR j.state = 'done')
       AND (d.filter_reason IS NULL OR d.review IN ('accepted', 'edited'))
     ORDER BY d.score DESC, d.number
"""


class Locked(Exception):
    """Another program has the old shapefile open."""


def file_name(image_name: str) -> str:
    """The image name, without characters that Windows does not allow in a file name."""
    name = re.sub(r"[^\w.\-]+", "_", image_name).strip("._")[:180] or "image"
    return f"image_{name}" if RESERVED.match(name) else name


def free_name(image_name: str, number: str, others: Iterable[str]) -> str:
    """The name itself, or with a part of its number if a file of another image has that name."""

    def files(name: str) -> set[str]:
        return {(file_name(name) + kind).lower() for kind in ("", *EXTRA)}

    taken = {file for other in others for file in files(other)}
    for name in (image_name, f"{image_name[:150]} {number[:8]}", f"{image_name[:140]} {number}"):
        if taken.isdisjoint(files(name)):
            return name
    raise ValueError("no name is free")


def _values(row: sqlite3.Row, fields: tuple) -> list:
    def number(value: float | None) -> float:
        return UNKNOWN if value is None else value

    model = f"{row['detector']} {row['detector_version']}" if row["detector"] else ""
    unsaid = row["motion_by"] == "no_search" and fields is not SHIP_FIELDS
    values = [
        row["id"],
        row["image_name"],
        row["satellite"],
        row["time_utc"],
        row["lat"],
        row["lon"],
        number(row["score"]),
        number(row["confidence"]),
        number(row["length_m"]),
        number(row["width_m"]),
        number(row["heading_deg"]),
        number(row["speed_kn"]),
        number(row["area_m2"]),
        row["target_type"] or "",
        *(("", "") if unsaid else (row["motion"], row["motion_by"])),
        "yes" if row["wake"] else "no" if row["motion_by"] == "no_wake" else "n/a",
        row["source"],
        row["review"],
        row["ais_status"] or "",
        row["mmsi"] or "",
        number(row["distance_m"]),
        row["flags"],
        row["zone"],
        model,
    ]
    wanted = {name.replace("SHIP_TYPE", "CLASS") for name, *_ in fields}
    return [v for v, (name, *_) in zip(values, FIELDS, strict=True) if name in wanted]


def _outline(row: sqlite3.Row) -> list[list[float]]:
    """The corners of the target on the ground, clockwise and closed."""
    ahead = math.radians(row["heading_deg"])
    corners = []
    for along, across in ((1, -1), (1, 1), (-1, 1), (-1, -1), (1, -1)):
        x, y = across * row["width_m"] / 2, along * row["length_m"] / 2
        east = x * math.cos(ahead) + y * math.sin(ahead)
        north = y * math.cos(ahead) - x * math.sin(ahead)
        lat = row["lat"] + north / 111_320
        corners.append([row["lon"] + east / (111_320 * math.cos(math.radians(lat))), lat])
    return corners


def outlines(rows: list[sqlite3.Row], fields: tuple) -> Iterable[tuple[dict, list]]:
    for row in rows:
        if row["outline"]:
            yield json.loads(row["outline"]), _values(row, fields)
        elif None not in (row["length_m"], row["width_m"], row["heading_deg"]):
            yield {"type": "Polygon", "coordinates": [_outline(row)]}, _values(row, fields)


def wakes(rows: list[sqlite3.Row]) -> Iterable[tuple[dict, list]]:
    for row in rows:
        if row["wake"]:
            values = [row["id"], row["image_name"], row["time_utc"], row["wake_confidence"]]
            yield json.loads(row["wake"]), values


def points(rows: list[sqlite3.Row], fields: tuple) -> Iterable[tuple[dict, list]]:
    for row in rows:
        yield {"type": "Point", "coordinates": [row["lon"], row["lat"]]}, _values(row, fields)


def write_set(
    folder: Path, name: str, kind: int, fields: tuple, items: Iterable[tuple[dict, list]]
) -> None:
    """Writes a complete set of files into an empty folder and reads it back."""
    target = folder / name
    count = 0
    with shapefile.Writer(str(target), shapeType=kind, encoding="utf-8") as writer:
        for field, kind, size, decimals in fields:
            writer.field(field, kind, size, decimals)
        for shape, values in items:
            writer.shape(shape)
            writer.record(*values)
            count += 1
    target.with_name(name + ".prj").write_text(WGS84, "ascii")
    target.with_name(name + ".cpg").write_text("UTF-8", "ascii")
    with shapefile.Reader(str(target), encoding="utf-8") as reader:
        if len(reader) != count or sum(1 for _ in reader.iterShapes()) != count:
            raise OSError(f"{name} was not written completely")
    for part in PARTS:
        with (folder / (name + part)).open("rb+") as file:
            os.fsync(file.fileno())


def swap(output: Path, name: str) -> None:
    """Puts `.ready-<name>` in the place of the old set."""
    ready, old = output / f".ready-{name}", output / f".old-{name}"
    old.mkdir(exist_ok=True)
    moved: list[str] = []
    try:
        for part in PARTS:
            # After an interrupted swap this may already be a new file. It then has no
            # copy in `ready` any more and must stay.
            if (ready / (name + part)).exists() and (output / (name + part)).exists():
                os.replace(output / (name + part), old / (name + part))
                moved.append(part)
    except PermissionError as error:
        for part in moved:
            os.replace(old / (name + part), output / (name + part))
        # Renamed first, so that a crash here cannot leave half a set marked as ready.
        draft = output / f".draft-{name}"
        os.replace(ready, draft)
        shutil.rmtree(draft, ignore_errors=True)
        shutil.rmtree(old, ignore_errors=True)
        raise Locked(name) from error
    for part in PARTS:
        if (ready / (name + part)).exists():
            os.replace(ready / (name + part), output / (name + part))
    shutil.rmtree(ready, ignore_errors=True)
    shutil.rmtree(old, ignore_errors=True)


def recover(output: Path) -> None:
    """Finishes swaps that a crash interrupted, and clears drafts."""
    for folder in output.glob(".draft-*"):
        shutil.rmtree(folder, ignore_errors=True)
    for folder in output.glob(".ready-*"):
        name = folder.name.removeprefix(".ready-")
        try:
            swap(output, name)
        except Locked:
            continue  # the image is still marked as due, so it is written again
    for folder in output.glob(".old-*"):
        shutil.rmtree(folder, ignore_errors=True)


def remove(output: Path, image_name: str, kinds: tuple[str, ...] = ("", *EXTRA)) -> None:
    for kind in kinds:
        for part in PARTS:
            (output / (file_name(image_name) + kind + part)).unlink(missing_ok=True)


class ShapefileWriter:
    """Keeps every shapefile equal to the database, in a thread of its own (DAT-1, OUT-3)."""

    def __init__(
        self,
        store: Store,
        output: Path,
        changed: Callable[[], None] = lambda: None,
        before: Callable[[], None] = lambda: None,
        plugin: Callable[[], Plugin | None] = lambda: None,
        settle_seconds: float = 0.5,
        retry_seconds: float = 3.0,
    ) -> None:
        self.store, self.output = store, output
        self.settle_seconds, self.retry_seconds = settle_seconds, retry_seconds
        self.locked: dict[str, str] = {}  # image id to its name, while a file is held open
        self.trouble_seconds = 60.0
        self._changed = changed
        self._plugin = plugin
        self._before = before  # puts the matches with AIS in the database first
        self._wake = threading.Event()
        self._closing = False
        output.mkdir(parents=True, exist_ok=True)
        self._extra = output.parent / "extra-shapefiles"  # exists while the option is on
        recover(output)
        self._thread = threading.Thread(target=self._loop, name="shapefiles", daemon=True)

    def start(self) -> None:
        self._wake.set()
        self._thread.start()

    def close(self) -> None:
        self._closing = True
        self._wake.set()
        if self._thread.is_alive():
            self._thread.join(timeout=10)

    def look(self) -> None:
        """Call this after a change to `shapefile_due` was saved."""
        self._wake.set()

    @property
    def extra(self) -> bool:
        """Always, if outlines are the result itself."""
        now = self._plugin()
        return (now is not None and now.shape == "area") or self._extra.exists()

    def switch_extra(self, on: bool) -> None:
        """Starts or stops the files with outlines and wakes, for all images (OUT-8)."""
        if on:
            self._extra.touch()
        else:
            self._extra.unlink(missing_ok=True)
        with self.store.transaction() as db:
            db.execute(
                """UPDATE image SET shapefile_due = shapefile_due + 1
                    WHERE shapefile_due >= 0
                      AND id IN (SELECT image_id FROM job WHERE state = 'done'
                                 UNION SELECT image_id FROM detection WHERE source = 'manual')"""
            )
        self.look()

    @staticmethod
    def mark(db: sqlite3.Connection, image_id: str) -> None:
        """Call this in the same transaction as the change, so that no change is forgotten."""
        db.execute(
            """UPDATE image SET shapefile_due = max(shapefile_due, 0) + 1,
                      match_due = EXISTS (SELECT 1 FROM ais_layer) WHERE id = ?""",
            (image_id,),
        )

    @staticmethod
    def mark_removed(db: sqlite3.Connection, image_id: str) -> None:
        """The same, for an image whose results were deleted."""
        db.execute("UPDATE image SET shapefile_due = -1 WHERE id = ?", (image_id,))

    def _loop(self) -> None:
        trouble = False
        while not self._closing:
            soon = self.retry_seconds if self.locked else None
            self._wake.wait(timeout=self.trouble_seconds if trouble else soon)
            if self._closing:
                break
            if self._wake.is_set():
                # Several quick decisions become one write.
                time.sleep(self.settle_seconds)
            self._wake.clear()
            try:
                self._before()
                trouble = self.write_due()
            except Exception:  # this thread must live on, or no file is ever written again
                log.exception("shapefiles")
                trouble = True

    def write_due(self) -> bool:
        """Writes what has changed. True if something unexpected went wrong with an image."""
        with self.store.transaction() as db:
            due = db.execute(
                "SELECT id, name, shapefile_due FROM image WHERE shapefile_due <> 0"
            ).fetchall()
        before = dict(self.locked)
        news = trouble = False
        for image in due:
            try:
                if image["shapefile_due"] < 0:
                    remove(self.output, image["name"])
                else:
                    news |= not (self.output / f"{file_name(image['name'])}.shp").exists()
                    self.write(image["id"], image["name"])
            except (Locked, OSError):
                self.locked[image["id"]] = image["name"]
                continue
            except Exception:  # the other images must still get their files
                log.exception("shapefile of image %s", image["id"])
                trouble = True
                continue
            self.locked.pop(image["id"], None)
            with self.store.transaction() as db:
                # A change made during the write leaves the count higher, so it is written again.
                db.execute(
                    "UPDATE image SET shapefile_due = 0 WHERE id = ? AND shapefile_due = ?",
                    (image["id"], image["shapefile_due"]),
                )
        waiting = {image["id"] for image in due}
        self.locked = {k: v for k, v in self.locked.items() if k in waiting}
        if news or self.locked != before:
            self._changed()
        return trouble

    def write(self, image_id: str, image_name: str) -> None:
        with self.store.transaction() as db:
            rows = db.execute(TARGETS, (image_id,)).fetchall()
        name = file_name(image_name)
        now = self._plugin()
        ships = now is not None and "wakes" in now.features
        fields = SHIP_FIELDS if ships else TARGET_FIELDS
        self._put(name, shapefile.POINT, fields, points(rows, fields))
        if self.extra:
            self._put(name + EXTRA[0], shapefile.POLYGON, fields, outlines(rows, fields))
            if ships:
                self._put(name + EXTRA[1], shapefile.POLYLINE, WAKE_FIELDS, wakes(rows))
        else:
            remove(self.output, image_name, EXTRA)

    def _put(self, name: str, kind: int, fields: tuple, items: Iterable[tuple[dict, list]]) -> None:
        draft, ready = self.output / f".draft-{name}", self.output / f".ready-{name}"
        for folder in (draft, ready):
            shutil.rmtree(folder, ignore_errors=True)
        draft.mkdir()
        write_set(draft, name, kind, fields, items)
        os.replace(draft, ready)
        swap(self.output, name)
