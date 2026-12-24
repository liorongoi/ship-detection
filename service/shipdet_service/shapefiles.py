"""Writes one shapefile for each image, and never leaves a damaged one (OUT-1 to OUT-7).

A shapefile is five files, and no system replaces five files in one step. So the new
set is written in a folder of its own and checked, and that folder is then renamed to
`.ready-…`. From that moment the new set counts: if the swap is interrupted, the next
start finishes it. If another program holds one of the old files open, the old set is
put back whole and the swap is tried again later.
"""

from __future__ import annotations

import os
import re
import shutil
import sqlite3
import threading
import time
from collections.abc import Callable, Iterable
from pathlib import Path

import shapefile

from .store import Store

PARTS = (".shp", ".shx", ".dbf", ".prj", ".cpg")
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
    ("SHIP_TYPE", "C", 24, 0),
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
WAKE = {"wake": "yes", "no_wake": "no"}

# Ships that belong in the file: not declined, and not removed by a filter unless the
# operator accepted them after all (FLT-4, REV-5).
SHIPS = """
    SELECT d.*, i.name AS image_name, i.satellite, i.time_utc, j.detector, j.detector_version,
           m.distance_m, p.mmsi
      FROM detection d
      JOIN image i ON i.id = d.image_id
      LEFT JOIN job j ON j.id = d.job_id
      LEFT JOIN ais_match m ON m.detection_id = d.id
      LEFT JOIN ais_position p ON p.id = m.position_id
     WHERE d.image_id = ? AND d.review <> 'declined'
       AND (d.source = 'manual' OR j.state = 'done')
       AND (d.filter_reason IS NULL OR d.review IN ('accepted', 'edited'))
     ORDER BY d.score DESC, d.number
"""


class Locked(Exception):
    """Another program has the old shapefile open."""


def file_name(image_name: str) -> str:
    """The image name, without characters that Windows does not allow in a file name."""
    return re.sub(r"[^\w.\-]+", "_", image_name).strip("._")[:180] or "image"


def _values(row: sqlite3.Row) -> list:
    def number(value: float | None) -> float:
        return UNKNOWN if value is None else value

    model = f"{row['detector']} {row['detector_version']}" if row["detector"] else ""
    return [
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
        row["ship_type"] or "",
        row["motion"],
        row["motion_by"],
        WAKE.get(row["motion_by"], "n/a"),
        row["source"],
        row["review"],
        row["ais_status"] or "",
        row["mmsi"] or "",
        number(row["distance_m"]),
        row["flags"],
        row["zone"],
        model,
    ]


def write_set(folder: Path, name: str, rows: Iterable[sqlite3.Row]) -> None:
    """Writes a complete set of files into an empty folder and reads it back."""
    target = folder / name
    count = 0
    with shapefile.Writer(str(target), shapeType=shapefile.POINT, encoding="utf-8") as writer:
        for field, kind, size, decimals in FIELDS:
            writer.field(field, kind, size, decimals)
        for row in rows:
            writer.point(row["lon"], row["lat"])
            writer.record(*_values(row))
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


def remove(output: Path, image_name: str) -> None:
    for part in PARTS:
        (output / (file_name(image_name) + part)).unlink(missing_ok=True)


class ShapefileWriter:
    """Keeps every shapefile equal to the database, in a thread of its own (DAT-1, OUT-3)."""

    def __init__(
        self,
        store: Store,
        output: Path,
        changed: Callable[[], None] = lambda: None,
        before: Callable[[], None] = lambda: None,
        settle_seconds: float = 0.5,
        retry_seconds: float = 3.0,
    ) -> None:
        self.store, self.output = store, output
        self.settle_seconds, self.retry_seconds = settle_seconds, retry_seconds
        self.locked: dict[str, str] = {}  # image id to its name, while a file is held open
        self._changed = changed
        self._before = before  # puts the matches with AIS in the database first
        self._wake = threading.Event()
        self._closing = False
        output.mkdir(parents=True, exist_ok=True)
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
        while not self._closing:
            self._wake.wait(timeout=self.retry_seconds if self.locked else None)
            if self._closing:
                break
            if self._wake.is_set():
                # Several quick decisions become one write.
                time.sleep(self.settle_seconds)
            self._wake.clear()
            self._before()
            self.write_due()

    def write_due(self) -> None:
        with self.store.transaction() as db:
            due = db.execute(
                "SELECT id, name, shapefile_due FROM image WHERE shapefile_due <> 0"
            ).fetchall()
        before = dict(self.locked)
        news = False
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

    def write(self, image_id: str, image_name: str) -> None:
        name = file_name(image_name)
        draft, ready = self.output / f".draft-{name}", self.output / f".ready-{name}"
        for folder in (draft, ready):
            shutil.rmtree(folder, ignore_errors=True)
        draft.mkdir()
        with self.store.transaction() as db:
            rows = db.execute(SHIPS, (image_id,)).fetchall()
        write_set(draft, name, rows)
        os.replace(draft, ready)
        swap(self.output, name)
