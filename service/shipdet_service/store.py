"""The project database. Only the service opens it, one short transaction at a time."""

from __future__ import annotations

import re
import sqlite3
import time
from collections.abc import Iterator
from contextlib import closing, contextmanager
from importlib.resources import files
from pathlib import Path, PurePosixPath

VERSION = 6
UNSAFE = re.compile(r'[\\:*?"<>|\x00-\x1f]|[. ]$')
# Names of devices in Windows, also with an ending.
RESERVED = re.compile(r"(con|prn|aux|nul|com[0-9¹²³]|lpt[0-9¹²³]|conin\$|conout\$)\s*(\.|$)", re.I)
# What brings a library of an earlier version up to date, one step at a time (DAT-4).
STEPS = {
    1: """
        ALTER TABLE job ADD COLUMN cutoff REAL;
        UPDATE job SET cutoff = json_extract(settings, '$.cutoff');
        ALTER TABLE detection DROP COLUMN crop_path;
        ALTER TABLE detection ADD COLUMN note TEXT;
    """,
    # Allows one more value. SQLite's own description of this change needs no new table.
    2: """
        PRAGMA writable_schema = ON;
        UPDATE sqlite_schema SET sql = replace(sql, "'bands', 'ais'", "'bands', 'model', 'ais'")
         WHERE type = 'table' AND name = 'detection';
        PRAGMA writable_schema = RESET;
    """,
    # No earlier version put anything in the AIS tables.
    3: """
        ALTER TABLE detection ADD COLUMN before_ais TEXT;
        ALTER TABLE image ADD COLUMN match_due INTEGER NOT NULL DEFAULT 0;
        ALTER TABLE ais_position DROP COLUMN rejected_as;
        ALTER TABLE ais_layer ADD COLUMN ships INTEGER;
        ALTER TABLE ais_layer ADD COLUMN positions INTEGER;
        DROP TABLE ais_match;
        CREATE TABLE ais_match (
            detection_id TEXT PRIMARY KEY REFERENCES detection (id) ON DELETE CASCADE,
            position_id  INTEGER REFERENCES ais_position (id) ON DELETE CASCADE,
            distance_m   REAL,
            made_by      TEXT NOT NULL CHECK (made_by IN ('automatic', 'operator'))
        ) STRICT;
        CREATE INDEX ais_match_position ON ais_match (position_id);
        CREATE TABLE ais_ship (
            image_id    TEXT NOT NULL REFERENCES image (id) ON DELETE CASCADE,
            mmsi        TEXT NOT NULL,
            position_id INTEGER NOT NULL,
            lon         REAL NOT NULL,
            lat         REAL NOT NULL,
            speed_kn    REAL,
            course_deg  REAL,
            length_m    REAL,
            state       TEXT NOT NULL CHECK (state IN
                            ('matched', 'ambiguous', 'missed', 'unused', 'rejected')),
            rejected_as TEXT,
            PRIMARY KEY (image_id, mmsi)
        ) STRICT;
    """,
    # Without these, every new image takes longer than the one before.
    4: """
        CREATE INDEX IF NOT EXISTS job_image ON job (image_id);
        CREATE INDEX IF NOT EXISTS job_earlier ON job (earlier_image_id);
        CREATE INDEX IF NOT EXISTS detection_job ON detection (job_id, filter_reason);
        CREATE INDEX IF NOT EXISTS wake_image ON wake (image_id);
        CREATE INDEX IF NOT EXISTS wake_ship ON wake (detection_id);
    """,
    5: """
        CREATE TABLE image_group (
            id          TEXT PRIMARY KEY,
            name        TEXT NOT NULL,
            created_utc TEXT NOT NULL
        ) STRICT;
        ALTER TABLE image ADD COLUMN group_id TEXT REFERENCES image_group (id) ON DELETE SET NULL;
        CREATE INDEX image_in_group ON image (group_id);
    """,
}


def own(folder: Path, number: str) -> Path:
    """The folder of one image, job or picture. A number from outside may be a path, so check it."""
    if not re.fullmatch(r"[0-9a-f]{32}", number):
        raise ValueError("not a number of this app")
    return folder / number


def safe_parts(name: str) -> tuple[str, ...]:
    """The folders and the file in a name from outside, or nothing if Windows could mistake one."""
    parts = PurePosixPath(name).parts
    if any(p in ("..", "/") or UNSAFE.search(p) or RESERVED.match(p) for p in parts):
        return ()
    return parts


class StoreError(Exception):
    """The database cannot be used. The message is written for the operator."""


class Store:
    def __init__(self, path: Path, seconds: float | None = None) -> None:
        """`seconds` limits how long each use may take, for a file that came from outside."""
        self.path, self._seconds = path, seconds
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._open()) as db:
            found = db.execute("PRAGMA user_version").fetchone()[0]
            if found > VERSION:
                raise StoreError("This library was made by a newer version of the app. Update it.")
            # Write-ahead logging survives a power cut and lets the map read while a job writes.
            db.execute("PRAGMA journal_mode = WAL")
            if found == 0:
                schema = files("shipdet_contracts").joinpath("schema.sql").read_text("utf-8")
                db.executescript(f"BEGIN;\n{schema}\nCOMMIT;")
            for version in range(found or VERSION, VERSION):
                db.executescript(
                    f"BEGIN;\n{STEPS[version]}\nPRAGMA user_version = {version + 1};\nCOMMIT;"
                )

    def _open(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=10, autocommit=True)
        db.row_factory = sqlite3.Row
        if self._seconds is not None:
            end = time.monotonic() + self._seconds
            db.set_progress_handler(lambda: time.monotonic() > end, 100_000)
        db.execute("PRAGMA foreign_keys = ON")
        return db

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Saves everything done in the block, or nothing."""
        with closing(self._open()) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                yield db
            except BaseException:
                db.execute("ROLLBACK")
                raise
            db.execute("COMMIT")
