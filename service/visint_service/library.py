"""The images: adding them, keeping them, and their pictures for the map (IMP-1 to IMP-7)."""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import sqlite3
import subprocess
import threading
import uuid
from collections.abc import Callable, Sequence
from pathlib import Path

from visint_contracts.api import Image, ImportResult

from .catalog import Catalog
from .image_use import refuse_registered, refuse_searched
from .jobs import JobProblem, _earlier_image, now
from .moves import shown
from .plugins import Plugins
from .processes import QUIET, WORKER, inspect
from .shapefiles import EXTRA, PARTS, file_name, free_name, remove
from .store import Store, own, safe_parts

log = logging.getLogger(__name__)

VIEWS = {"S1": ("vv", "vh")}
OPTICAL_VIEWS = ("true", "nir")
FREE = 4 * 10**9  # bytes that stay for the operator; the largest pictures need less
LONGEST_S = 3600  # for one picture

IMAGES = """
    SELECT image.*,
           (SELECT state FROM job WHERE image_id = image.id
             ORDER BY created_utc DESC, position DESC LIMIT 1) AS job_state,
           EXISTS (SELECT 1 FROM job WHERE image_id = image.id AND state = 'done') AS finished,
           (SELECT count(*) FROM detection d WHERE d.image_id = image.id
               AND d.review <> 'declined'
               AND (d.filter_reason IS NULL OR d.review <> 'unreviewed')) AS targets,
           (SELECT count(*) FROM detection d WHERE d.image_id = image.id
               AND d.review = 'unreviewed' AND d.filter_reason IS NULL) AS to_review,
           (SELECT count(*) FROM detection d WHERE d.image_id = image.id
               AND d.review = 'unreviewed' AND d.filter_reason <> 'score') AS removed,
           (SELECT cutoff FROM job WHERE image_id = image.id AND state IN ('done', 'stopped')
             ORDER BY created_utc DESC LIMIT 1) AS cutoff,
           EXISTS (SELECT 1 FROM detection
                    WHERE image_id = image.id AND source = 'manual') AS drawn,
           (SELECT count(*) FROM ais_target WHERE image_id = image.id
               AND state <> 'rejected') AS ais_targets,
           (SELECT count(*) FROM ais_target WHERE image_id = image.id
               AND state = 'missed') AS ais_missed
      FROM image
"""


class Library:
    def __init__(
        self,
        store: Store,
        folder: Path,
        plugins: Plugins,
        catalog: Catalog,
        changed: Callable[[], None] = lambda: None,
        worker: Sequence[str] = WORKER,
        pictures: bool = True,
    ) -> None:
        self.store, self.folder, self.worker = store, folder, tuple(worker)
        self.plugins, self.catalog = plugins, catalog
        self.images_folder, self.cache = folder / "images", folder / "cache"
        self.output = folder / "output"
        self._changed = changed
        self._adding = threading.Lock()
        self._make_pictures = pictures
        self._waiting: list[str] = []
        self._work = threading.Condition()
        self._closing = False
        self._process: subprocess.Popen | None = None
        self._thread = threading.Thread(target=self._loop, name="pictures", daemon=True)
        for path in (self.images_folder, self.cache):
            path.mkdir(parents=True, exist_ok=True)
        for left in self.images_folder.glob(".*"):
            shutil.rmtree(left, ignore_errors=True)  # copies cut short by a crash

    def start(self) -> None:
        with self.store.transaction() as db:
            rows = db.execute("SELECT id, satellite FROM image ORDER BY added_utc DESC").fetchall()
        with self._work:
            self._waiting += [r["id"] for r in rows if len(self._views(r)) < 2]
        self._thread.start()

    def close(self) -> None:
        with self._work:
            self._closing = True
            if self._process:
                self._process.kill()
            self._work.notify_all()
        if self._thread.is_alive():
            self._thread.join(timeout=10)

    # ---- the list ----

    def images(self) -> list[Image]:
        with self.store.transaction() as db:
            rows = db.execute(IMAGES + " ORDER BY time_utc DESC, name").fetchall()
            return [image for row in rows if (image := self._shown(db, row))]

    def check_all(self) -> None:
        """Fails if there is an image that the app could not show."""
        with self.store.transaction() as db:
            for row in db.execute(IMAGES).fetchall():
                self._record(db, row)

    def path(self, image_id: str) -> Path | None:
        with self.store.transaction() as db:
            row = db.execute("SELECT path FROM image WHERE id = ?", (image_id,)).fetchone()
        return Path(row["path"]) if row else None

    def known(self) -> Callable[[sqlite3.Row], bool]:
        """Tells whether an entry of the catalog is an image of this library."""
        with self.store.transaction() as db:
            rows = db.execute("SELECT checksum, path FROM image").fetchall()
        known = {value for row in rows for value in row}
        return lambda entry: entry["checksum"] in known or entry["path"] in known

    def name_of(self, image_id: str) -> str | None:
        with self.store.transaction() as db:
            row = db.execute("SELECT name FROM image WHERE id = ?", (image_id,)).fetchone()
        return row["name"] if row else None

    def _views(self, row: sqlite3.Row) -> list[str]:
        names = VIEWS.get(row["satellite"], OPTICAL_VIEWS)
        return [v for v in names if (own(self.cache, row["id"]) / f"{v}.tif").is_file()]

    def _shown(self, db: sqlite3.Connection, row: sqlite3.Row) -> Image | None:
        """One image that cannot be read must not hide the others."""
        try:
            return self._record(db, row)
        except (ValueError, LookupError, TypeError):
            log.exception("image %s cannot be shown", row["id"])
            return None

    def _record(self, db: sqlite3.Connection, row: sqlite3.Row) -> Image:
        state = row["job_state"] or "new"
        if state == "done":
            state = "needs_review" if row["to_review"] else "reviewed"
        saved = self.output / (file_name(row["name"]) + ".shp")
        return Image(
            id=row["id"],
            group_id=row["group_id"],
            name=row["name"],
            satellite=row["satellite"],
            product_type=row["product_type"],
            time_utc=row["time_utc"],
            footprint=json.loads(row["footprint"]),
            orbit_direction=row["orbit_direction"],
            state=state,
            targets=row["targets"],
            to_review=row["to_review"],
            removed=row["removed"],
            in_library=bool(row["in_library"]),
            views=self._views(row),
            earlier_image_id=_earlier_image(db, row, None, self.plugins.detector(row["satellite"])),
            shapefile=str(saved) if (row["finished"] or row["drawn"]) and saved.is_file() else None,
            cutoff=row["cutoff"],
            registration=shown(db, row["id"]),
            ais_targets=row["ais_targets"],
            ais_missed=row["ais_missed"],
            hidden=json.loads(row["usable_area"]) if row["usable_area"] else None,
        )

    # ---- adding ----

    def add(self, paths: Sequence[Path], copy: bool) -> list[ImportResult]:
        """Checks and registers products. The operator's own files are never changed (IMP-6)."""
        with self._adding:
            return [self._add(found, copy) for found in inspect(paths, self.worker)]

    def add_found(self, found: dict, copy: bool) -> ImportResult:
        """Registers one product that `inspect` has looked at already."""
        with self._adding:
            return self._add(found, copy, chosen=False)

    def _add(
        self, found: dict, copy: bool, move: bool = False, chosen: bool = True
    ) -> ImportResult:
        """`chosen`: the operator picked it, and it did not only appear in a folder."""
        path = Path(found["path"])
        if found.get("problem"):
            return ImportResult(path=str(path), problem=found["problem"])
        if self.plugins.now:
            try:
                self.plugins.needed(found["satellite"])
            except JobProblem as problem:
                return ImportResult(path=str(path), problem=str(problem))
        try:
            saved = self.catalog.keep(found, move)
        except JobProblem as problem:
            return ImportResult(path=str(path), problem=str(problem))
        if saved:  # the catalog's folder holds the image, so the library needs no copy
            path, copy, move = saved, False, False
        with self.store.transaction() as db:
            row = db.execute(
                IMAGES + " WHERE checksum = ? OR (name = ? AND satellite = ?)",
                (found["checksum"], found["name"], found["satellite"]),
            ).fetchone()
            if row:
                same = chosen or row["checksum"] == found["checksum"]
                if same and not Path(row["path"]).exists() and not (copy or move):
                    # The operator moved the files, so the image is now found here.
                    db.execute(
                        "UPDATE image SET path = ?, in_library = 0 WHERE id = ?",
                        (str(path.resolve()), row["id"]),
                    )
                return ImportResult(path=str(path), image=self._record(db, row), already_added=True)
        number = uuid.uuid4().hex
        if copy or move:
            try:
                path = self._take(path, number, move)
            except OSError:
                return ImportResult(
                    path=str(path),
                    problem=f"{path.name} could not be copied into the library. "
                    "Check that the disk is not full, then try again.",
                )
        with self.store.transaction() as db:
            others = [row["name"] for row in db.execute("SELECT name FROM image")]
            found["name"] = free_name(found["name"], number, others)
            db.execute(
                """INSERT INTO image (id, checksum, name, satellite, product_type, time_utc,
                                      orbit_direction, footprint, path, in_library, added_utc,
                                      sea_level)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)""",
                (
                    number,
                    found["checksum"],
                    found["name"],
                    found["satellite"],
                    found["product_type"],
                    found["time_utc"],
                    found["orbit_direction"],
                    json.dumps(found["footprint"]),
                    str(path.resolve()),
                    int(copy or move),
                    now(),
                ),
            )
            row = db.execute(IMAGES + " WHERE id = ?", (number,)).fetchone()
            image = self._record(db, row)
        with self._work:
            self._waiting.append(number)
            self._work.notify_all()
        self._changed()
        return ImportResult(path=found["path"], image=image)

    def _take(self, path: Path, number: str, move: bool) -> Path:
        """Copies a product into the library. It appears there only when it is complete."""
        draft = self.images_folder / f".{number}"
        draft.mkdir()
        try:
            if move:
                os.replace(path, draft / path.name)
            elif path.is_dir():
                shutil.copytree(path, draft / path.name, symlinks=True)
            else:
                shutil.copy2(path, draft / path.name)
            os.replace(draft, self.images_folder / number)
        except OSError:
            shutil.rmtree(draft, ignore_errors=True)
            raise
        return self.images_folder / number / path.name

    # ---- files dropped into the window ----

    def shapefiles_of(self, image_id: str) -> list[Path]:
        """All files of an image that a map program needs, as far as they are written."""
        if (name := self.name_of(image_id)) is None:
            return []
        places = (
            self.output / (file_name(name) + kind + part) for kind in ("", *EXTRA) for part in PARTS
        )
        return [path for path in places if path.is_file()]

    def upload_path(self, batch: str, name: str) -> Path:
        """Where a dropped file is kept until its product is complete. Refuses unsafe names."""
        parts = safe_parts(name)
        if not re.fullmatch(r"[0-9a-f]{32}", batch) or len(name) > 1000:
            raise JobProblem("This file could not be added.")
        if not parts:
            raise JobProblem("This file has a name that is not safe to use.")
        path = self.images_folder / f".drop-{batch}" / Path(*parts)
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    def take(self, paths: Sequence[Path]) -> list[ImportResult]:
        """Moves products of the app's own into the library."""
        with self._adding:
            return [self._add(found, False, move=True) for found in inspect(paths, self.worker)]

    def add_dropped(self, batch: str) -> list[ImportResult]:
        folder = self.upload_path(batch, "x").parent
        try:
            tops = sorted(folder.iterdir())
            answers = self.take(tops)
            for answer in answers:
                answer.path = Path(answer.path).name
            return answers
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    # ---- removing ----

    def remove(self, image_id: str) -> None:
        """Takes an image off the list, with its results. An original file is never deleted."""
        with self.store.transaction() as db:
            row = db.execute("SELECT * FROM image WHERE id = ?", (image_id,)).fetchone()
            if row is None:
                return
            refuse_searched(db, image_id)
            refuse_registered(db, image_id)
            try:
                remove(self.output, row["name"])
            except OSError as error:
                raise JobProblem(
                    f"The shapefile of {row['name']} is open in another program. "
                    "Close it there, then try again."
                ) from error
            db.execute("DELETE FROM image WHERE id = ?", (image_id,))
        shutil.rmtree(own(self.cache, image_id), ignore_errors=True)
        shutil.rmtree(own(self.images_folder, image_id), ignore_errors=True)
        self._changed()

    # ---- pictures for the map ----

    @property
    def pictures_left(self) -> int:
        with self._work:
            return len(self._waiting) if self._make_pictures else 0

    def _loop(self) -> None:
        while self._make_pictures:
            with self._work:
                while not self._waiting and not self._closing:
                    self._work.wait()
                if self._closing:
                    return
                image_id = self._waiting[0]
            try:
                self._picture(image_id)
            except OSError:  # a full disk must not end the pictures of all later images
                log.exception("picture of image %s", image_id)
            with self._work:
                self._waiting.remove(image_id)
            self._changed()

    def _picture(self, image_id: str) -> None:
        with self.store.transaction() as db:
            row = db.execute(
                "SELECT path, sea_level FROM image WHERE id = ?", (image_id,)
            ).fetchone()
        if row is None:
            return
        older = [] if row["sea_level"] else ["--sea-at-zero"]
        folder = own(self.cache, image_id)
        folder.mkdir(parents=True, exist_ok=True)
        if shutil.disk_usage(folder).free < FREE:
            log.warning("no picture of image %s, because the disk is nearly full", image_id)
            return
        with (folder / "picture.log").open("wb") as words:
            process = subprocess.Popen(  # noqa: S603
                [*self.worker, "picture", row["path"], str(folder), *older],
                stdin=subprocess.DEVNULL,
                stdout=words,
                stderr=words,
                **QUIET,
            )
            with self._work:
                self._process = process
                if self._closing:
                    process.kill()
            try:
                process.wait(LONGEST_S)
            except subprocess.TimeoutExpired:  # the other images must not wait for ever
                process.kill()
                process.wait()
            with self._work:
                self._process = None
        if self.path(image_id) is None:  # taken off the list meanwhile
            shutil.rmtree(folder, ignore_errors=True)
