"""The project database. Only the service opens it, one short transaction at a time."""

from __future__ import annotations

import re
import sqlite3
import time
from collections.abc import Iterator
from contextlib import closing, contextmanager
from importlib.resources import files
from pathlib import Path, PurePosixPath

VERSION = 5
UNSAFE = re.compile(r'[\\:*?"<>|\x00-\x1f]|[. ]$')
# Names of devices in Windows, also with an ending.
RESERVED = re.compile(r"(con|prn|aux|nul|com[0-9¹²³]|lpt[0-9¹²³]|conin\$|conout\$)\s*(\.|$)", re.I)
# What brings a library of an earlier version up to date, one step at a time (DAT-4).
STEPS: dict[int, str] = {
    1: """
-- What a job does by itself: looks for new images and searches them. At most one for each group.
CREATE TABLE workflow (
    group_id    TEXT PRIMARY KEY REFERENCES image_group (id) ON DELETE CASCADE,
    plan        TEXT NOT NULL,                       -- JSON: WorkflowPlan
    state       TEXT NOT NULL CHECK (state IN ('active', 'paused', 'ended')),
    looked_utc  TEXT,                                -- the last look that worked
    next_utc    TEXT NOT NULL,
    problem     TEXT,                                -- why the last look did not work
    created_utc TEXT NOT NULL
) STRICT;

-- Every image that a workflow saw, so that none is taken twice.
CREATE TABLE workflow_item (
    group_id    TEXT NOT NULL REFERENCES workflow (group_id) ON DELETE CASCADE,
    key         TEXT NOT NULL,                       -- its path, or its number in the archive
    name        TEXT NOT NULL,
    -- before: it was there when the workflow began to watch, so it is left alone.
    state       TEXT NOT NULL CHECK (state IN
                    ('before', 'arriving', 'found', 'fetching', 'ready', 'registering',
                     'searching', 'done', 'failed', 'skipped')),
    image_id    TEXT REFERENCES image (id) ON DELETE SET NULL,
    satellite   TEXT,
    time_utc    TEXT,
    cloud       REAL,
    covered     REAL,
    signature   TEXT,                                -- of a path: changes while it is copied
    earlier_key TEXT,                                -- the older radar image fetched along with it
    began       TEXT NOT NULL DEFAULT '',            -- the downloads that were begun for it alone
    tries       INTEGER NOT NULL DEFAULT 0,
    after_utc   TEXT,                                -- not tried again before this
    note        TEXT,
    seen        INTEGER NOT NULL DEFAULT 0 CHECK (seen IN (0, 1)),
    changed_utc TEXT NOT NULL,
    PRIMARY KEY (group_id, key)
) STRICT;
CREATE INDEX workflow_item_state ON workflow_item (group_id, state);
CREATE INDEX workflow_item_image ON workflow_item (image_id);
""",
    2: """
CREATE TABLE registration (
    image_id  TEXT PRIMARY KEY REFERENCES image (id) ON DELETE CASCADE,
    state     TEXT NOT NULL CHECK (state IN ('waiting', 'running', 'done', 'failed')),
    reference TEXT NOT NULL,                         -- name of the map it was compared with
    heights   TEXT,
    options   TEXT NOT NULL,                         -- JSON
    run       TEXT,                                  -- JSON: the run that begins afterwards
    result    TEXT,                                  -- JSON: what was measured
    note      TEXT,                                  -- in plain words
    -- Everything that shows or reads the image adds this to what its files say.
    east_m    REAL NOT NULL DEFAULT 0 CHECK (abs(east_m) < 5000),
    north_m   REAL NOT NULL DEFAULT 0 CHECK (abs(north_m) < 5000),
    asked_utc TEXT NOT NULL
) STRICT;
""",
    # Images from before keep the place where they and their targets were shown.
    3: "ALTER TABLE image ADD COLUMN sea_level INTEGER NOT NULL DEFAULT 0"
    " CHECK (sea_level IN (0, 1));",
    4: "ALTER TABLE decision ADD COLUMN person TEXT;"
    " CREATE INDEX decision_detection ON decision (detection_id, id);",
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
    """The database of one library. `schema`, `version` and `steps` are others for the catalog."""

    schema, version, steps = "schema.sql", VERSION, STEPS

    def __init__(self, path: Path, seconds: float | None = None) -> None:
        """`seconds` limits how long each use may take, for a file that came from outside."""
        self.path, self._seconds = path, seconds
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._open()) as db:
            found = db.execute("PRAGMA user_version").fetchone()[0]
            if found > self.version:
                raise StoreError("This library was made by a newer version of the app. Update it.")
            # Write-ahead logging survives a power cut and lets the map read while a job writes.
            db.execute("PRAGMA journal_mode = WAL")
            if found == 0:
                schema = files("visint_contracts").joinpath(self.schema).read_text("utf-8")
                db.executescript(f"BEGIN;\n{schema}\nCOMMIT;")
            for version in range(found or self.version, self.version):
                db.executescript(
                    f"BEGIN;\n{self.steps[version]}\nPRAGMA user_version = {version + 1};\nCOMMIT;"
                )

    def _open(self) -> sqlite3.Connection:
        # Each use takes milliseconds, but a virus scan or a busy disk can stop them for long.
        db = sqlite3.connect(self.path, timeout=60, autocommit=True)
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
