"""The whole library in one file, and back again, also on another computer (DAT-3).

A restore is prepared in a folder of its own while the app goes on. The next start puts it in
place, and keeps what was there in a folder named `before restore …`.
"""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import sqlite3
import time
import zipfile
import zlib
from collections.abc import Callable, Sequence
from contextlib import closing
from datetime import datetime
from pathlib import Path

from visint_contracts.api import Orthophoto, RegistrationOptions, WorkflowPlan
from visint_contracts.plugin import Plugin

from . import orthophotos
from .jobs import JobProblem
from .processes import WORKER
from .shapefiles import free_name
from .store import Store, StoreError, safe_parts
from .workflows import ask_again

DATABASE = "project.db"
READY, DRAFT = ".restore-ready", ".restore-draft"
# In this order, so that every row finds the rows it points to.
TABLES = (
    "plugin",
    "image_group",
    "image",
    "job",
    "detection",
    "fixed_object",
    "wake",
    "ais_layer",
    "ais_position",
    "ais_match",
    "ais_target",
    "decision",
    "registration",
    "workflow",
    "workflow_item",
)
# What this app gives to the rows whose numbers it uses as names.
HEX, UUID = r"[0-9a-f]{32}", r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}"
NUMBERS = {"image_group": HEX, "image": HEX, "job": HEX, "ais_layer": HEX, "detection": UUID,
           "wake": UUID}  # fmt: skip
# Words reach the screen and the chat assistant, so they have an end. In bytes, up to 4 a letter:
# a file name has at most 255 letters, and a note 1000.
LONGEST, LONGEST_NOTE = 1300, 4000
NOTES = ("note", "old_value", "new_value", "path", "source_path", "key", "signature")
# The app reads these itself, and `error` is cut before it is shown to the assistant.
SHAPES = ("footprint", "usable_area", "settings", "outline", "line", "before_ais",
          "column_mapping", "error", "about", "plan", "options", "run", "result")  # fmt: skip
LONGEST_S = 1800
NAVALYTICS = 6  # the version of its database that can be taken over
BAD = "This file is not a backup of this app, or it is damaged."


def make(store: Store, folder: Path, target: Path, with_images: bool) -> None:
    """Writes the backup. A file of the same name is replaced only by a complete one."""
    draft = target.with_name(target.name + ".part")
    copy = folder / ".backup.db"
    try:
        copy.unlink(missing_ok=True)
        with closing(sqlite3.connect(store.path)) as db, closing(sqlite3.connect(copy)) as to:
            db.backup(to)
            images = db.execute("SELECT id, name, path FROM image").fetchall()
        with zipfile.ZipFile(draft, "w", strict_timestamps=False) as file:
            file.write(copy, DATABASE, zipfile.ZIP_DEFLATED)
            for path in sorted((folder / "orthophotos").glob("[!.]*/*")):
                file.write(path, path.relative_to(folder).as_posix())
            for number, name, path in images if with_images else ():
                if not Path(path).exists():
                    raise JobProblem(
                        f"The files of {name} are not in {Path(path).parent} any more. "
                        "Put them back, remove the image, or make a backup without images."
                    )
                _pack(file, Path(path), f"images/{number}")
        os.replace(draft, target)
    except OSError as error:
        raise JobProblem(
            "The backup could not be written. Check that the disk is not full."
        ) from error
    finally:
        copy.unlink(missing_ok=True)
        draft.unlink(missing_ok=True)


def _pack(file: zipfile.ZipFile, path: Path, place: str) -> None:
    for part in sorted(path.rglob("*")) if path.is_dir() else [path]:
        # A link that leads out of the product could bring any file of this user along.
        if part.is_file() and part.resolve().is_relative_to(path.resolve()):
            file.write(part, f"{place}/{part.relative_to(path.parent).as_posix()}")


def prepare(
    folder: Path,
    source: Path,
    now: Plugin | None,
    worker: Sequence[str] = WORKER,
    try_out: Callable[[Path], None] = lambda _: None,
    allowed: Callable[[str], bool] = lambda _: True,
) -> None:
    """Checks a backup and gets it ready for the next start. Nothing changes before that.

    Anyone may have made the file. `try_out` reads the new library as the app will, so that what
    the app cannot use is refused now. `allowed` tells which files of this computer may be used.
    """
    draft, ready = folder / DRAFT, folder / READY
    shutil.rmtree(draft, ignore_errors=True)
    draft.mkdir()
    try:
        with zipfile.ZipFile(source) as file:
            wanted = [entry for entry in file.infolist() if not entry.is_dir()]
            if sum(e.file_size for e in wanted) > shutil.disk_usage(folder).free - 10**9:
                raise JobProblem("There is not enough free disk space to restore this backup.")
            for entry in wanted:
                target = draft / _place(entry.filename)
                target.parent.mkdir(parents=True, exist_ok=True)
                with file.open(entry) as part, target.open("wb") as copy:
                    shutil.copyfileobj(part, copy, 1 << 20)
        os.replace(draft / DATABASE, draft / "received.db")
        _only_tables(draft / "received.db")
        if _from_navalytics(draft / "received.db"):
            if now is None or now.name != "ships":
                raise JobProblem(
                    "This is a backup of Navalytics. First choose the algorithm Ships."
                )
            _take_over(draft / "received.db")
        _rebuild(draft, folder, allowed)
        _same_algorithm(draft / DATABASE, now)
        (draft / "received.db").unlink()
        _pictures_anew(draft, worker)
        try_out(draft)
        with closing(sqlite3.connect(draft / DATABASE)) as db:
            db.execute("PRAGMA journal_mode = DELETE")  # so that the file is complete by itself
        shutil.rmtree(ready, ignore_errors=True)
        os.replace(draft, ready)
    except StoreError as error:
        raise JobProblem(str(error)) from error
    except (
        zipfile.BadZipFile,
        zlib.error,
        EOFError,
        RuntimeError,  # it asks for a password
        sqlite3.Error,
        OSError,
        NotImplementedError,
        LookupError,
        TypeError,
        ValueError,
        RecursionError,
    ) as error:
        raise JobProblem(BAD) from error
    finally:
        shutil.rmtree(draft, ignore_errors=True)


def _place(name: str) -> Path:
    """Where an entry goes. Only names that a backup has are allowed (SEC-3)."""
    parts = safe_parts(name)
    known = parts == (DATABASE,) or (
        len(parts) >= 3
        and parts[0] in ("images", "orthophotos")
        and re.fullmatch(r"[0-9a-f]{32}", parts[1])
    )
    if not known:
        raise JobProblem(BAD)
    return Path(*parts)


def _only_tables(received: Path) -> None:
    """Refuses a view in the place of a table, which could go on for ever, and drops triggers."""
    with closing(sqlite3.connect(received, autocommit=True)) as db:
        db.execute("PRAGMA trusted_schema = OFF")
        # A trigger may have the name of a table, so the names alone tell nothing.
        parts = db.execute("SELECT type, name, sql FROM sqlite_schema").fetchall()
        for kind, name, sql in parts:
            if kind == "trigger":
                db.execute('DROP TRIGGER "{}"'.format(name.replace('"', '""')))
            elif kind not in ("table", "index"):  # SQLite also takes "VIEW" for a view
                raise ValueError("a view")
            elif kind == "table" and name.lower() in TABLES:
                computed = any(row[6] for row in db.execute(f"PRAGMA table_xinfo({name})"))
                if computed or not sql.upper().startswith("CREATE TABLE"):
                    raise ValueError("not a plain table")
        if db.execute("SELECT 1 FROM sqlite_schema WHERE type IN ('trigger', 'view')").fetchone():
            raise ValueError("a trigger that stays")


def _pictures_anew(draft: Path, worker: Sequence[str]) -> None:
    """Orthophotos are written again by the worker, because the service opens them later."""
    received, made = draft / "orthophotos", draft / "made"
    made.mkdir()
    for place in received.glob("*"):
        about = Orthophoto.model_validate_json((place / "about.json").read_text("utf-8"))
        orthophotos.make(place / "picture.tif", about.name, made, place.name, worker)
    shutil.rmtree(received, ignore_errors=True)
    os.replace(made, received)


def _check_rows(db: sqlite3.Connection) -> None:
    """Numbers become names of folders, and shapes go to the map, so both must be what they say."""
    for table, form in NUMBERS.items():
        for (number,) in db.execute(f"SELECT id FROM main.{table}"):  # noqa: S608
            if not re.fullmatch(form, number):
                raise ValueError("a number that this app did not make")
    for table in TABLES:
        long = " OR ".join(
            # As bytes, because the length of a text ends at a zero in it.
            f"length(CAST({name} AS BLOB)) > {LONGEST_NOTE if name in NOTES else LONGEST}"
            for _, name, kind, *_ in db.execute(f"PRAGMA main.table_info({table})")
            if kind == "TEXT" and name not in SHAPES
        )
        if long and db.execute(f"SELECT 1 FROM main.{table} WHERE {long} LIMIT 1").fetchone():  # noqa: S608
            raise ValueError(f"endless words in {table}")
    for footprint, usable in db.execute("SELECT footprint, usable_area FROM main.image"):
        _check_shape(json.loads(footprint), "Polygon", 1)
        if usable:
            hidden = json.loads(usable)
            float(hidden["share"])
            _check_shape(hidden["outline"], "MultiPolygon", 2)
    for (settings,) in db.execute("SELECT settings FROM main.job"):
        kept = json.loads(settings)
        if type(kept["allow_gpu"]) is not bool or not 0 <= float(kept["cutoff"]) <= 1:
            raise ValueError("not the settings of a job")
        if kept["area"]:
            corners = [(x, y) for x, y in kept["area"]]
            if not 4 <= len(corners) <= 1000:
                raise ValueError("not a drawn area")
            if any(type(v) not in (int, float) for corner in corners for v in corner):
                raise ValueError("a corner that is no number")
            _check_shape({"type": "Polygon", "coordinates": [corners]}, "Polygon", 1)
    for (outline,) in db.execute("SELECT outline FROM main.detection WHERE outline IS NOT NULL"):
        _check_shape(json.loads(outline), "Polygon", 1)
    for (line,) in db.execute("SELECT line FROM main.wake"):
        _check_shape(json.loads(line), "LineString", 0)
    for name, about in db.execute("SELECT name, about FROM main.plugin"):
        if Plugin.model_validate_json(about).name != name:
            raise ValueError("not the algorithm of a library")
    for (before,) in db.execute(
        "SELECT before_ais FROM main.detection WHERE before_ais IS NOT NULL"
    ):
        if not isinstance(json.loads(before), dict):
            raise ValueError("not what a match with AIS replaced")
    if db.execute(
        "SELECT 1 FROM main.detection WHERE lon NOT BETWEEN -180 AND 180"
        " OR lat NOT BETWEEN -90 AND 90"
    ).fetchone():
        raise ValueError("a target that is not on the earth")


def _check_shape(shape: dict, kind: str, depth: int) -> None:
    if shape["type"] != kind:
        raise ValueError(f"not a {kind}")
    parts = shape["coordinates"]
    for _ in range(depth):
        parts = [part for whole in parts for part in whole]
    for lon, lat, *_ in parts:
        if not (abs(float(lon)) <= 360 and abs(float(lat)) <= 90):
            raise ValueError("not on the earth")
    if kind != "MultiPolygon" and len(parts) < (4 if kind == "Polygon" else 2):
        raise ValueError("too few corners")


def _from_navalytics(received: Path) -> bool:
    """The ship detection app, which this one grew out of. It knows no plug-ins."""
    with closing(sqlite3.connect(received)) as db:
        found = "SELECT 1 FROM sqlite_schema WHERE name = ?"
        return not db.execute(found, ("plugin",)).fetchone() and bool(
            db.execute(found, ("detection",)).fetchone()
        )


def _take_over(received: Path) -> None:
    """Gives its tables the names of this app. Its rows are the same."""
    with closing(sqlite3.connect(received, autocommit=True)) as db:
        db.execute("PRAGMA trusted_schema = OFF")
        if db.execute("PRAGMA user_version").fetchone()[0] != NAVALYTICS:
            raise JobProblem(
                "This backup is of another version of Navalytics. Make it again with version "
                "0.12.0."
            )
        for old, new in (
            ("job RENAME COLUMN ships_so_far", "targets_so_far"),
            ("detection RENAME COLUMN ship_type", "target_type"),
            ("ais_layer RENAME COLUMN ships", "targets"),
            ("ais_ship RENAME", "ais_target"),
        ):
            db.execute(f"ALTER TABLE {old} TO {new}")
        db.execute("UPDATE decision SET field = 'target_type' WHERE field = 'ship_type'")
        db.execute("CREATE TABLE plugin (name TEXT, about TEXT)")
        db.execute("PRAGMA user_version = 1")  # the first of this app, which lacks later tables


def _same_algorithm(database: Path, now: Plugin | None) -> None:
    with closing(sqlite3.connect(database)) as db:
        row = db.execute("SELECT name FROM plugin").fetchone()
        if row and now and row[0] != now.name:
            raise JobProblem(
                f"This backup belongs to the algorithm {row[0]}. Choose it first, then restore."
            )
        if row is None and now:
            db.execute("INSERT INTO plugin VALUES (?, ?)", (now.name, now.model_dump_json()))
            db.commit()


def _rebuild(draft: Path, folder: Path, allowed: Callable[[str], bool]) -> None:
    """Copies the rows into a new database, so that nothing else in the file is taken over."""
    received = draft / "received.db"
    known = _known_paths(folder)
    Store(received, seconds=LONGEST_S)  # brings an earlier version up to date
    Store(draft / DATABASE)
    with closing(sqlite3.connect(draft / DATABASE, autocommit=True)) as db:
        db.execute("PRAGMA trusted_schema = OFF")
        end = time.monotonic() + LONGEST_S
        db.set_progress_handler(lambda: time.monotonic() > end, 100_000)
        [size] = db.execute("PRAGMA page_size").fetchone()
        most = 10_000 + 3 * received.stat().st_size // size
        db.execute(f"PRAGMA max_page_count = {most}")
        db.execute("ATTACH ? AS received", (str(received),))
        db.execute("BEGIN")
        for table in TABLES:
            ours = [row[1] for row in db.execute(f"PRAGMA main.table_info({table})")]
            theirs = {row[1] for row in db.execute(f"PRAGMA received.table_info({table})")}
            names = ", ".join(c for c in ours if c in theirs)
            db.execute(
                f"INSERT INTO main.{table} ({names}) SELECT {names} FROM received.{table}"  # noqa: S608
            )
        _check_rows(db)
        # Saved progress is not in a backup, so unfinished jobs begin again.
        db.execute("DELETE FROM main.job WHERE state IN ('queued', 'running', 'paused')")
        db.execute(
            """UPDATE main.image SET shapefile_due =
                 EXISTS (SELECT 1 FROM main.job WHERE image_id = image.id AND state = 'done')
                 OR EXISTS (SELECT 1 FROM main.detection
                             WHERE image_id = image.id AND source = 'manual')"""
        )
        names: list[str] = []
        for number, name in db.execute("SELECT id, name FROM main.image").fetchall():
            names.append(free_name(name, number, names))
            db.execute("UPDATE main.image SET name = ? WHERE id = ?", (names[-1], number))
        for place in (draft / "images").glob("*"):
            [product] = place.iterdir()
            path = folder / "images" / place.name / product.name
            db.execute(
                "UPDATE main.image SET path = ?, in_library = 1 WHERE id = ?",
                (str(path), place.name),
            )
        # Opening a path on a network tells its owner who asks, so only known ones are kept.
        for number, path in db.execute("SELECT id, path FROM main.image").fetchall():
            ours = Path(path).parent == folder / "images" / number
            fine = own_disk(path) and ".." not in Path(path).parts and (ours or allowed(path))
            if path not in known and not fine:
                away = folder / "images" / number / "files not in the backup"
                db.execute("UPDATE main.image SET path = ? WHERE id = ?", (str(away), number))
        _quiet_workflows(db, known, allowed)
        _quiet_registrations(db)
        if db.execute("PRAGMA main.foreign_key_check").fetchone():
            raise sqlite3.IntegrityError("rows point to nothing")
        db.execute("COMMIT")
        db.execute("DETACH received")
        db.execute("PRAGMA journal_mode = DELETE")  # so that the file is complete by itself


def _quiet_registrations(db: sqlite3.Connection) -> None:
    """Nothing begins by itself after a restore. The pictures of the check are not in a backup."""
    for number, options, result in db.execute(
        "SELECT image_id, options, result FROM main.registration"
    ).fetchall():
        options = RegistrationOptions.model_validate_json(options).model_dump_json()
        found = json.loads(result) if result else {}
        if not isinstance(found, dict):
            raise ValueError("not what was measured")
        kept = {name: float(found[name]) for name in ("before_m", "check_m") if found.get(name)}
        if not all(map(math.isfinite, kept.values())):
            raise ValueError("not a distance")
        kept["places"] = int(found.get("places", 0))
        db.execute(
            "UPDATE main.registration SET options = ?, result = ?, run = NULL WHERE image_id = ?",
            (options, json.dumps(kept), number),
        )
    db.execute(
        "UPDATE main.registration SET state = 'failed', note = ?, result = NULL"
        " WHERE state NOT IN ('done', 'failed')",
        ("It was stopped.",),
    )


def _quiet_workflows(
    db: sqlite3.Connection, known: set[str], allowed: Callable[[str], bool]
) -> None:
    """A restored workflow waits for the operator, and looks into no folder on a network."""
    watched = {str(Path(path).parent) for path in known}
    for group_id, text in db.execute("SELECT group_id, plan FROM main.workflow").fetchall():
        plan = WorkflowPlan.model_validate_json(text)
        if plan.area:
            _check_shape(plan.area, "Polygon", 1)
        folder = plan.folder
        if folder and folder not in watched:
            if not own_disk(folder) or ".." in Path(folder).parts or not allowed(folder):
                plan = plan.model_copy(update={"folder": None})
        db.execute(
            "UPDATE main.workflow SET plan = ?, state = 'paused' WHERE group_id = ?",
            (plan.model_dump_json(), group_id),
        )
        # What was under way is found again by the next look.
        db.execute(
            """UPDATE main.workflow_item SET state = 'found' WHERE group_id = ?
                  AND state IN ('fetching', 'ready', 'registering', 'searching')""",
            (group_id,),
        )
        ask_again(db, group_id, plan)


def own_disk(path: str) -> bool:
    """Windows has many ways to write a network path, and one to write a path on a disk."""
    return bool(re.match(r"[a-zA-Z]:[/\\]" if os.name == "nt" else r"/(?![/\\])", path))


def _known_paths(folder: Path) -> set[str]:
    """Where the images of the present library are."""
    try:
        with closing(sqlite3.connect(f"{(folder / DATABASE).as_uri()}?mode=ro", uri=True)) as db:
            return {path for (path,) in db.execute("SELECT path FROM image")}
    except sqlite3.Error:
        return set()


def finish(folder: Path) -> None:
    """At the start: puts a prepared restore in place. It can be interrupted at any moment."""
    ready = folder / READY
    if not (ready / DATABASE).is_file():
        shutil.rmtree(ready, ignore_errors=True)
        return
    note = ready / "before.txt"
    if not note.is_file():
        note.write_text(f"before restore {datetime.now():%Y-%m-%d %H.%M.%S}", "utf-8")
    before = folder / note.read_text("utf-8")
    before.mkdir(exist_ok=True)
    for kind in ("images", "orthophotos"):
        (folder / kind).mkdir(exist_ok=True)
        for place in (ready / kind).glob("*"):
            if (folder / kind / place.name).exists():  # the same one is there already
                shutil.rmtree(place)
            else:
                os.replace(place, folder / kind / place.name)
    for name in ("output", "jobs", DATABASE + "-wal", DATABASE + "-shm", DATABASE):
        # The database goes last, because it marks the end.
        if (folder / name).exists() and not (before / name).exists():
            os.replace(folder / name, before / name)
    os.replace(ready / DATABASE, folder / DATABASE)
    shutil.rmtree(ready, ignore_errors=True)
