"""Puts images in their right place on the map, one at a time (GEO-1 to GEO-5).

The worker chooses places in the image that are worth a comparison, this process fetches the map
and the heights there, and the worker then measures how far the image is out of place. The image
files are never changed: the library remembers the move, and everything that shows or reads the
image adds it.

The workflows call `problem`, `start` and `state`.
"""

from __future__ import annotations

import contextlib
import json
import logging
import shutil
import sqlite3
import subprocess
import threading
import time
import uuid
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from pydantic import ValidationError
from visint_contracts.api import JobRequest, RegistrationOptions

from .image_use import ACTIVE, refuse_searched
from .internet import NoAnswer
from .jobs import JobManager, JobProblem, move_to_group, now
from .map_model import Kept, Piece
from .map_pieces import pieces_of
from .map_sources import Sources, height_files
from .moves import move, move_of, searched_before
from .processes import QUIET, WORKER
from .shapefiles import ShapefileWriter
from .store import Store, own

log = logging.getLogger("visint.registration")
LONGEST_S = 3600
CONNECTIONS = 6  # at once, to one map service
TRIES, WAIT_S = 3, 2.0
MOST_PIECES, MOST_BYTES = 10_000, 4 * 10**9  # of one image, far above what a good map needs
STOPPED = "It was stopped."
FAILED = "This image could not be registered. Try again."
NO_HEIGHTS = "The heights have nothing at this place, so only the coast was used."
MOVED = "The targets moved with it. Search again, because the land was judged at the old place."


class Stopped(Exception):
    """The operator took it back, or the app closes."""


class Registrations:
    def __init__(
        self,
        store: Store,
        folder: Path,
        area: Path,
        sources: Sources,
        jobs: JobManager,
        shapefiles: ShapefileWriter,
        changed: Callable[[], None] = lambda: None,
        library_changed: Callable[[], None] = lambda: None,
        worker: Sequence[str] = WORKER,
    ) -> None:
        self.store, self.folder, self.area, self.sources = store, folder, area, sources
        self.jobs, self.shapefiles = jobs, shapefiles
        self._changed, self._library_changed, self.worker = changed, library_changed, tuple(worker)
        self._work = threading.Condition()
        self._closing = False
        self._now: str | None = None  # the image that is worked on
        self._stage = "Starting"  # of that image
        self._process: subprocess.Popen | None = None
        self._thread = threading.Thread(target=self._loop, name="registration", daemon=True)

    def begin(self) -> None:
        """Takes up what was under way when the app ended."""
        with self.store.transaction() as db:
            db.execute("UPDATE registration SET state = 'waiting' WHERE state = 'running'")
            known = {row["image_id"] for row in db.execute("SELECT image_id FROM registration")}
        for folder in self.folder.glob("*"):
            if folder.name not in known:  # its image was removed, or a crash left it
                shutil.rmtree(folder, ignore_errors=True)
        self._thread.start()

    def close(self) -> None:
        with self._work:
            self._closing = True
            if self._process:
                self._process.kill()
            self._work.notify_all()
        if self._thread.is_alive():
            self._thread.join(timeout=10)

    # ---- what the operator and the workflows ask ----

    def problem(self) -> str | None:
        """Why no image can be registered now, or None."""
        if not (self.area / "land" / "blocks.json").is_file():
            return "Geo-registration needs the coastline, which is missing in this installation."
        if not any(s.purpose == "map" and not s.problem for s in self.sources.all()):
            return (
                "Geo-registration needs a map to compare with. Add one in Settings, or allow the "
                "internet there."
            )
        return None

    def start(self, image_id: str, options: dict[str, Any] | RegistrationOptions) -> None:
        """Puts one image in the queue."""
        try:
            chosen = RegistrationOptions.model_validate(options)
        except ValidationError as error:
            raise JobProblem("Choose the map for the geo-registration again.") from error
        self.start_all([image_id], chosen)

    def start_all(
        self,
        image_ids: Sequence[str],
        options: RegistrationOptions,
        run: JobRequest | None = None,
    ) -> None:
        """Puts images in the queue, all or none. With `run`, targets are looked for afterwards."""
        reference = self._usable(options.reference, "map")
        heights = self._usable(options.heights, "heights") if options.heights else None
        if problem := self.problem():
            raise JobProblem(problem)
        image_ids = list(dict.fromkeys(image_ids))
        with self._work, self.store.transaction() as db:
            for image_id in image_ids:
                if not db.execute("SELECT 1 FROM image WHERE id = ?", (image_id,)).fetchone():
                    raise JobProblem("This image is no longer in the library.")
                refuse_searched(db, image_id)
                self._queue(db, image_id, options, (reference, heights), _run_of(run, image_id))
            if run and run.group:  # at once, and so that a new job is made only once
                move_to_group(db, image_ids, run.group)
            self._work.notify_all()
        self._library_changed()

    @staticmethod
    def _queue(
        db: sqlite3.Connection,
        image_id: str,
        options: RegistrationOptions,
        names: tuple[str, str | None],
        run: str | None,
    ) -> None:
        """One that is in the queue already stays as it is, but for the run that follows it."""
        row = db.execute(
            "SELECT state FROM registration WHERE image_id = ?", (image_id,)
        ).fetchone()
        if row and row["state"] in ACTIVE:
            if run:
                db.execute("UPDATE registration SET run = ? WHERE image_id = ?", (run, image_id))
            return
        # An earlier correction stays until there is a better one.
        db.execute(
            """INSERT INTO registration (image_id, state, reference, heights, options, run,
                                         asked_utc)
               VALUES (?, 'waiting', ?, ?, ?, ?, ?)
               ON CONFLICT (image_id) DO UPDATE SET state = 'waiting', note = NULL,
                   result = NULL, reference = excluded.reference, heights = excluded.heights,
                   options = excluded.options, run = excluded.run,
                   asked_utc = excluded.asked_utc""",
            (image_id, *names, options.model_dump_json(), run, now()),
        )

    def _usable(self, number: str, purpose: str) -> str:
        source = self.sources.shown(number)
        if source is None or source.purpose != purpose:
            raise JobProblem("This map or height source is not in the list any more.")
        if source.problem:
            raise JobProblem(f"{source.name} cannot be used now. {source.problem}")
        return source.name

    @property
    def stage(self) -> str | None:
        """What is being done now, or None if nothing is."""
        return self._stage if self._now else None

    def state(self, image_id: str) -> tuple[str, str | None]:
        """Running, done or failed, and one sentence on it."""
        with self.store.transaction() as db:
            row = db.execute(
                "SELECT * FROM registration WHERE image_id = ?", (image_id,)
            ).fetchone()
        if row is None:
            return "failed", "This image was not registered."
        if row["state"] in ACTIVE:
            return "running", self._stage if self._now == image_id else "Waiting for its turn"
        return row["state"], row["note"]

    def undo(self, image_id: str, only_stop: bool = False) -> None:
        """Stops it if it is under way. Else the image goes back to its own position.

        With `only_stop` nothing is taken back if it was done just before the operator asked.
        """
        with self._work, self.store.transaction() as db:
            row = db.execute(
                "SELECT * FROM registration WHERE image_id = ?", (image_id,)
            ).fetchone()
            if row is None:
                return
            if row["state"] in ACTIVE:
                db.execute(
                    "UPDATE registration SET state = 'failed', note = ?, run = NULL"
                    " WHERE image_id = ?",
                    (STOPPED, image_id),
                )
                if self._now == image_id and self._process:
                    self._process.kill()
            elif only_stop:
                return
            else:
                refuse_searched(db, image_id)
                move(db, image_id, (0.0, 0.0))
                db.execute("DELETE FROM registration WHERE image_id = ?", (image_id,))
                shutil.rmtree(own(self.folder, image_id), ignore_errors=True)
        self.shapefiles.look()
        self._library_changed()

    def picture(self, image_id: str, number: int, when: str) -> Path | None:
        """One of the places to look at, before or after the move."""
        if when not in ("before", "after") or not 0 <= number < 10:
            return None
        path = own(self.folder, image_id) / f"{when}-{number}.webp"
        return path if path.is_file() else None

    # ---- the work ----

    def _loop(self) -> None:
        """One image after the other. Nothing that goes wrong with one may end the work on all."""
        owed = True
        while not self._closing:
            try:
                if owed:
                    self._search_owed()
                    owed = False
                self._turn()
            except Exception:
                log.exception("the queue of the registrations")
                owed = True
                with self._work:
                    self._now = None
                    self._work.wait_for(lambda: self._closing, WAIT_S)

    def _turn(self) -> None:
        with self._work:
            row = None
            while not self._closing and (row := self._next()) is None:
                self._work.wait()
            if row is None or self._closing:
                return
            self._now, self._stage = row["id"], "Starting"
        self._library_changed()
        state, note, result = "failed", None, None
        try:
            result = self._one(row)
            state, note = ("done" if result["good"] else "failed"), result["note"]
        except Stopped:
            if self._closing:
                return  # it begins again with the next start of the app
            note = STOPPED
        except JobProblem as problem:
            note = str(problem)
        except Exception:
            log.exception("registration of %s", row["id"])
            note = FAILED
        try:
            self._finish(row, state, note, result)
        except Exception:
            log.exception("the result of %s", row["id"])
            self._finish(row, "failed", FAILED, None)

    def _next(self) -> sqlite3.Row | None:
        with self.store.transaction() as db:
            row = db.execute(
                """SELECT image.*, registration.options
                     FROM registration JOIN image ON image.id = registration.image_id
                    WHERE registration.state = 'waiting'
                    ORDER BY registration.asked_utc, registration.rowid LIMIT 1"""
            ).fetchone()
            if row:
                db.execute(
                    "UPDATE registration SET state = 'running' WHERE image_id = ?", (row["id"],)
                )
            return row

    def _say(self, stage: str) -> None:
        self._stage = stage
        self._changed()

    def _wanted(self, image_id: str) -> None:
        """Ends the work on an image that was taken back meanwhile."""
        with self.store.transaction() as db:
            row = db.execute(
                "SELECT state FROM registration WHERE image_id = ?", (image_id,)
            ).fetchone()
        if self._closing or row is None or row["state"] != "running":
            raise Stopped

    def _one(self, row: sqlite3.Row) -> dict:
        options = RegistrationOptions.model_validate_json(row["options"])
        folder = own(self.folder, row["id"])
        draft = self.folder / f".{uuid.uuid4().hex}"  # an older one may still be open
        draft.mkdir(parents=True)
        try:
            order = {
                "product": row["path"],
                "sea_level": bool(row["sea_level"]),
                "land": str(self.area / "land"),
                "target_m": options.target_m,
                "with_heights": bool(options.heights),
            }
            (draft / "order.json").write_text(json.dumps(order), "utf-8")
            self._say("Choosing places to compare")
            self._worker("plan", draft, row["id"])
            plan = json.loads((draft / "plan.json").read_text("utf-8"))
            order["map"] = self._map(options.reference, plan, draft, row["id"])
            # Only a radar moves high ground, so heights change nothing for the others.
            wanted = bool(options.heights and plan["heights"])
            if wanted:
                order["heights"] = self._heights(options.heights, plan, draft, row["id"])
            (draft / "order.json").write_text(json.dumps(order), "utf-8")
            self._say("Measuring the position")
            self._worker("fit", draft, row["id"])
            result = json.loads((draft / "result.json").read_text("utf-8"))
            for left in ("map", "heights"):  # large, and not needed any more
                shutil.rmtree(draft / left, ignore_errors=True)
            shutil.rmtree(folder, ignore_errors=True)
            try:
                draft.rename(folder)
            except OSError:  # a picture of the last time is open just now
                log.warning("the pictures of %s are not kept", row["id"])
                result["pictures"] = 0
            if wanted and result["good"] and not result["heights"]:
                result["note"] = NO_HEIGHTS
            return result
        finally:
            shutil.rmtree(draft, ignore_errors=True)

    def _worker(self, step: str, folder: Path, image_id: str) -> None:
        self._wanted(image_id)
        said, words = folder / "said.txt", folder / "worker.log"
        # Its input stays open as long as this program lives, and it ends when that closes.
        with said.open("wb") as out, words.open("wb") as problems:
            process = subprocess.Popen(  # noqa: S603
                [*self.worker, "register", step, str(folder)],
                stdin=subprocess.PIPE,
                stdout=out,
                stderr=problems,
                **QUIET,
            )
        with self._work:
            self._process = process
        try:
            self._wanted(image_id)  # it may have been stopped while the worker was starting
            process.wait(timeout=LONGEST_S)
        except subprocess.TimeoutExpired as error:
            raise JobProblem(FAILED) from error
        finally:
            with self._work:
                self._process = None
            process.kill()
            process.wait()
            process.stdin.close()
        if process.returncode:
            self._wanted(image_id)
            with contextlib.suppress(ValueError, KeyError, IndexError):
                raise JobProblem(json.loads(said.read_text("utf-8").splitlines()[-1])["problem"])
            log.error(
                "registration of %s\n%s", image_id, words.read_text("utf-8", "replace")[-4000:]
            )
            raise JobProblem(FAILED)

    def _map(self, number: str, plan: dict, folder: Path, image_id: str) -> dict:
        if path := self.sources.orthophotos.picture(number):
            return {"files": [str(path)]}
        return {"pieces": self._pieces(number, "map", plan, folder, image_id)}

    def _heights(self, number: str, plan: dict, folder: Path, image_id: str) -> dict:
        one = self.sources.find(number, "heights")
        if one.kind == "folder":
            return {"files": [str(path) for path in height_files(Path(one.address))]}
        return {"pieces": self._pieces(number, "heights", plan, folder, image_id)}

    def _pieces(
        self, number: str, purpose: str, plan: dict, folder: Path, image_id: str
    ) -> list[dict]:
        """Fetches what covers the places. A piece that is missing is only less to compare."""
        one = self.sources.find(number, purpose)
        pixel = plan["pixel_m"] if purpose == "map" else 30.0
        wanted: dict[str, Piece] = {}
        count = 0  # of the pieces, as a strange service may give all of them one address
        for place in plan["places"]:
            self._wanted(image_id)
            for piece in pieces_of(one, tuple(place["box"]), pixel):
                wanted[piece.url] = piece
                count += 1
                if count > MOST_PIECES:
                    raise JobProblem(
                        "This map is cut into too many small pieces. Choose another layer."
                    )
        target = folder / purpose
        target.mkdir()
        words = "Fetching the map" if purpose == "map" else "Fetching the heights"
        found: list[dict] = []
        with ThreadPoolExecutor(CONNECTIONS) as pool:
            answers = pool.map(lambda p: self._fetch(one, p, image_id), wanted.values())
            try:
                left = MOST_BYTES
                for count, (piece, content) in enumerate(
                    zip(wanted.values(), answers, strict=True)
                ):
                    self._say(f"{words}, {count + 1} of {len(wanted)}")
                    if content is None:
                        continue
                    left -= len(content)
                    if left < 0:
                        raise JobProblem("The map service gave an answer that is too large.")
                    path = target / f"{count}.bin"
                    path.write_bytes(content)
                    about = {k: v for k, v in vars_of(piece).items() if k != "url"}
                    found.append(about | {"path": str(path)})
            except BaseException:
                pool.shutdown(wait=False, cancel_futures=True)
                raise
        if purpose == "map" and not found:
            raise JobProblem(f"{one.name} has no picture of this place. Choose another map.")
        return found

    def _fetch(self, one: Kept, piece: Piece, image_id: str) -> bytes | None:
        for attempt in range(TRIES):
            self._wanted(image_id)
            try:
                return self.sources.fetch(one, piece)
            except NoAnswer:
                if attempt == TRIES - 1:
                    raise
                time.sleep(WAIT_S * 2**attempt)
        return None

    def _finish(self, row: sqlite3.Row, state: str, note: str | None, result: dict | None) -> None:
        with self._work:
            self._now = None
            with self.store.transaction() as db:
                kept = db.execute(
                    "SELECT state FROM registration WHERE image_id = ?", (row["id"],)
                ).fetchone()
                if kept and kept["state"] == "running":
                    db.execute(
                        "UPDATE registration SET state = ?, note = ?, result = ?"
                        " WHERE image_id = ?",
                        (state, note, json.dumps(result) if result else None, row["id"]),
                    )
                    if result and not result.get("heights"):  # they were not needed, or not there
                        db.execute(
                            "UPDATE registration SET heights = NULL WHERE image_id = ?",
                            (row["id"],),
                        )
                    if state == "done":
                        to = (result["east_m"], result["north_m"])
                        if move_of(db, row["id"]) != to and searched_before(db, row["id"]):
                            db.execute(
                                "UPDATE registration SET note = trim(coalesce(note, '') || ' '"
                                " || ?) WHERE image_id = ? AND run IS NULL",
                                (MOVED, row["id"]),
                            )
                        move(db, row["id"], to)
        self.shapefiles.look()
        self._library_changed()
        self._search(row["id"])

    def _search_owed(self) -> None:
        """Begins the runs that did not begin because the app ended, or something went wrong."""
        with self.store.transaction() as db:
            db.execute(  # nothing is worked on at this moment
                "UPDATE registration SET state = 'failed', note = ? WHERE state = 'running'",
                (FAILED,),
            )
            rows = db.execute(
                "SELECT image_id FROM registration"
                " WHERE run IS NOT NULL AND state IN ('done', 'failed')"
            ).fetchall()
        for row in rows:
            self._search(row["image_id"])

    def _search(self, image_id: str) -> None:
        """Begins the run that was asked for, moved or not. The image says which of them it is."""
        with self.store.transaction() as db:
            row = db.execute(
                "SELECT run FROM registration WHERE image_id = ? AND state IN ('done', 'failed')",
                (image_id,),
            ).fetchone()
        if row is None or row["run"] is None:
            return
        problem = None
        try:
            self.jobs.add(JobRequest.model_validate_json(row["run"]))
        except JobProblem as error:
            problem = f"The search did not begin. {error}"
        except Exception:
            log.exception("the run after the registration of %s", image_id)
            problem = "The search did not begin."
        with self.store.transaction() as db:
            db.execute(
                "UPDATE registration SET run = NULL, note = nullif(trim(coalesce(note, '') || ' '"
                " || ?), '') WHERE image_id = ? AND state IN ('done', 'failed')",
                (problem or "", image_id),
            )
        self._library_changed()


def _run_of(run: JobRequest | None, image_id: str) -> str | None:
    """The part of a run that is for one image, which has its job already."""
    if run is None:
        return None
    older = {k: v for k, v in run.earlier_image_ids.items() if k == image_id}
    mine = {"image_ids": [image_id], "earlier_image_ids": older, "group": None}
    return run.model_copy(update=mine).model_dump_json()


def vars_of(piece: Piece) -> dict[str, Any]:
    return {name: getattr(piece, name) for name in piece.__dataclass_fields__}
