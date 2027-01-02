"""The job queue: one worker process at a time, and every job recoverable (JOB-1 to JOB-11).

The worker saves its own progress in `jobs/<id>`. Only this file changes the job
records and stores the targets. Killing a worker is therefore always safe, and that is
how a job is stopped, deleted, or paused when the worker does not answer in time.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import shutil
import sqlite3
import subprocess
import threading
import time
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple

import psutil
from visint_contracts.api import GroupChoice, Job, JobAction, JobRequest, JobState
from visint_contracts.plugin import Detector
from visint_worker.area import inside
from visint_worker.land import LandMap

from .image_use import UNFINISHED, refuse_registered, searched
from .moves import move_of
from .places import distance_m, judge, zone
from .plugins import Plugins
from .problems import JobProblem
from .processes import QUIET, WORKER
from .shapefiles import ShapefileWriter
from .store import Store, own

log = logging.getLogger("visint.jobs")
SHARES = {"half": 2, "quarter": 4}  # of the cores
PAUSE_SECONDS = 8.0  # the promise is 10 (JOB-4)
SAVE_SECONDS = 5.0
LEAST_FREE_BYTES = 2 * 10**9
SAME_TARGET_M = 100
PAUSED = 3  # exit code of the worker

# What a job keeps of its own for the worker. A backup may hold more, which is not passed on.
SETTINGS = ("area", "cutoff", "allow_gpu")
TRAINED = "learned"  # the setting with the number of the trained version, if one was in use


def now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class InUse(NamedTuple):
    """A trained version of a detector that new jobs use."""

    id: str
    version: str
    cutoff: float


@dataclass
class Live:
    """What is known about the running job between two saves."""

    job_id: str
    seconds_before: float
    process: subprocess.Popen | None = None
    wanted: str | None = None  # pause, stop or delete
    started: float = field(default_factory=time.monotonic)
    stage: str = "Starting"
    done: int = 0
    total: int = 0
    targets: int = 0
    first_done: int | None = None  # tiles that were already finished when this run began
    first_time: float = 0.0
    problem: str | None = None
    details: str = ""

    @property
    def seconds(self) -> float:
        return self.seconds_before + time.monotonic() - self.started

    @property
    def progress(self) -> float:
        return min(1.0, self.done / self.total) if self.total else 0.0

    @property
    def seconds_left(self) -> float | None:
        if self.first_done is None or self.done <= self.first_done:
            return None
        each = (time.monotonic() - self.first_time) / (self.done - self.first_done)
        return each * (self.total - self.done)

    def hear(self, message: dict) -> None:
        self.stage = message.get("stage", self.stage)
        self.problem = message.get("problem", self.problem)
        self.details = message.get("details", self.details)
        if "done" in message:
            self.done, self.total = message["done"], message["total"]
            self.targets = message["targets"]
            if self.first_done is None:
                self.first_done, self.first_time = self.done, time.monotonic()


class JobManager:
    def __init__(
        self,
        store: Store,
        folder: Path,
        plugins: Plugins,
        area: Path,
        shapefiles: ShapefileWriter,
        changed: Callable[[], None] = lambda: None,
        worker: Sequence[str] = WORKER,
    ) -> None:
        self.store, self.folder, self.plugins, self.area = store, folder, plugins, area
        self.shapefiles, self.worker = shapefiles, tuple(worker)
        self._share = folder.parent / "processor"  # holds the limit; no file means no limit
        self.allow_gpu = True
        self._changed = changed
        self._lock = threading.RLock()
        self._work = threading.Condition(self._lock)
        self._live: Live | None = None
        self._closing = self._held = False
        # The trainer sets these: the version in use for a satellite, and how to load it.
        self.learned: Callable[[str], InUse | None] = lambda satellite: None
        self.learned_part: Callable[[str], dict] | None = None
        self._recover()
        self._thread = threading.Thread(target=self._loop, name="jobs", daemon=True)

    # ---- life ----

    def _recover(self) -> None:
        """After a crash or restart, unfinished jobs wait for the operator (JOB-8)."""
        self.folder.mkdir(parents=True, exist_ok=True)
        with self.store.transaction() as db:
            db.execute("UPDATE job SET state = 'paused' WHERE state IN ('running', 'queued')")
            known = {row["id"] for row in db.execute("SELECT id FROM job WHERE state <> 'done'")}
        for folder in self.folder.iterdir():
            if folder.name not in known:
                shutil.rmtree(folder, ignore_errors=True)

    def start(self) -> None:
        self._thread.start()

    def close(self) -> None:
        """Pauses the running job and waits for its last save."""
        with self._work:
            self._closing = True
            if self._live and self._live.wanted is None:
                self._ask("pause")
            self._work.notify_all()
        if self._thread.is_alive():
            self._thread.join(timeout=PAUSE_SECONDS + 5)

    def hold(self) -> None:
        """Keeps the queue waiting, for work that needs the whole graphics card."""
        with self._work:
            if self._live:
                raise JobProblem("An image is being processed. Wait for its end, or pause it.")
            self._held = True

    def release(self) -> None:
        with self._work:
            self._held = False
            self._work.notify_all()

    # ---- what the operator asks ----

    @property
    def processor(self) -> str:
        try:
            share = self._share.read_text("ascii")
        except (OSError, UnicodeDecodeError):
            return "all"
        return share if share in SHARES else "all"

    @property
    def threads(self) -> int | None:
        """How many cores a job may use. None: as many as help (PER-12)."""
        if self.processor == "all":
            return None
        cores = psutil.cpu_count(logical=False) or os.cpu_count() or 2
        return max(1, cores // SHARES[self.processor])

    def limit_processor(self, share: str) -> None:
        """Counts for jobs that begin or are resumed from now on."""
        self._share.write_text(share, "ascii")

    def jobs(self) -> list[Job]:
        with self._lock:
            with self.store.transaction() as db:
                rows = db.execute(
                    """SELECT job.*, (SELECT count(*) FROM detection d
                                       WHERE d.job_id = job.id
                                         AND d.filter_reason IS NULL) AS targets
                         FROM job ORDER BY position"""
                ).fetchall()
            return [self._record(row) for row in rows]

    def _record(self, row: sqlite3.Row) -> Job:
        live = self._live if self._live and self._live.job_id == row["id"] else None
        settings = json.loads(row["settings"])
        error, _, details = (row["error"] or "").partition("\n")
        return Job(
            id=row["id"],
            image_id=row["image_id"],
            earlier_image_id=row["earlier_image_id"],
            state=row["state"],
            position=row["position"],
            stage=live.stage if live else row["stage"],
            progress=max(live.progress, row["progress"]) if live else row["progress"],
            seconds_used=live.seconds if live else row["seconds_used"],
            seconds_left=live.seconds_left if live else None,
            targets_so_far=live.targets if live else (row["targets"] or row["targets_so_far"]),
            detector=f"{row['detector']} {row['detector_version']}",
            whole_image=settings["area"] is None,
            error=error or None,
            details=details or None,
        )

    def add(self, request: JobRequest) -> list[Job]:
        """Puts images in the queue. An image that already waits or runs is left alone."""
        ring = _ring(request.area) if request.area else None
        made, placed = [], []
        self.plugins.path()  # refuses if it is not installed
        with self._work:
            self.plugins.keep()
            with self.store.transaction() as db:
                for image_id in dict.fromkeys(request.image_ids):
                    image = db.execute("SELECT * FROM image WHERE id = ?", (image_id,)).fetchone()
                    if image is None:
                        raise JobProblem("This image is no longer in the library.")
                    if searched(db, image_id):
                        continue
                    refuse_registered(db, image_id)
                    chosen = request.earlier_image_ids.get(image_id)
                    about = self.plugins.needed(image["satellite"])
                    earlier = _earlier_image(db, image, chosen, about)
                    made.append(self._insert(db, image, earlier, ring))
                    placed.append(image_id)
                if request.group and placed:
                    move_to_group(db, placed, request.group)
            self._work.notify_all()
        self._changed()
        return [job for job in self.jobs() if job.id in made]

    def _insert(
        self,
        db: sqlite3.Connection,
        image: sqlite3.Row,
        earlier: str | None,
        ring: list | None,
    ) -> str:
        # Earlier attempts that never finished say nothing about this image any more.
        for old in db.execute(
            "SELECT id FROM job WHERE image_id = ? AND state IN ('stopped', 'failed')",
            (image["id"],),
        ).fetchall():
            db.execute("DELETE FROM job WHERE id = ?", (old["id"],))
            shutil.rmtree(own(self.folder, old["id"]), ignore_errors=True)
        plugin = self.plugins.now
        about = self.plugins.needed(image["satellite"])
        job_id = uuid.uuid4().hex
        settings = {
            "area": ring,
            "cutoff": about.cutoff,
            "allow_gpu": self.allow_gpu,
        }
        version = plugin.version
        if trained := self.learned(image["satellite"]):
            settings |= {TRAINED: trained.id, "cutoff": trained.cutoff}
            version = trained.version
        db.execute(
            """INSERT INTO job (id, image_id, earlier_image_id, state, position, settings, cutoff,
                                detector, detector_version, created_utc)
               VALUES (?, ?, ?, 'queued', (SELECT coalesce(max(position), 0) + 1 FROM job),
                       ?, ?, ?, ?, ?)""",
            (
                job_id,
                image["id"],
                earlier,
                json.dumps(settings),
                settings["cutoff"],
                plugin.name,
                version,
                now(),
            ),
        )
        return job_id

    def act(self, job_id: str, action: JobAction) -> None:
        with self._work:
            state = self._state(job_id)
            running = self._live is not None and self._live.job_id == job_id
            allowed = {
                JobAction.PAUSE: ("queued", "running"),
                JobAction.RESUME: ("paused",),
                JobAction.STOP: UNFINISHED,
                JobAction.RETRY: ("failed", "stopped"),
            }[action]
            if state not in allowed:
                raise JobProblem(f"This run is {state}, so it cannot be changed that way.")
            if running:
                self._ask(action.value)
            elif action == JobAction.PAUSE:
                self._set(job_id, "paused")
            elif action == JobAction.STOP:
                self._set(job_id, "stopped", finished=True)
                threading.Thread(target=self._keep_partial, args=(job_id,), daemon=True).start()
            else:
                # A stopped run starts from the beginning, and so does one whose image was moved.
                if action == JobAction.RETRY:
                    same = self._take_up(job_id)
                    if not same or state == "stopped":
                        self._forget(job_id)
                self._set(job_id, "queued")
            self._work.notify_all()
        self._changed()

    def delete(self, job_id: str) -> None:
        """Removes the job, its targets and its shapefile. The image stays (JOB-7)."""
        with self._work:
            self._state(job_id)
            if self._live and self._live.job_id == job_id:
                self._ask("delete")
            else:
                self._remove(job_id)
        self._changed()

    def move(self, job_id: str, place: int) -> None:
        """Gives a waiting job another place in the queue, counted from 0 (JOB-10)."""
        with self._work, self.store.transaction() as db:
            queue = db.execute(
                "SELECT id, position FROM job WHERE state IN ('queued', 'paused') ORDER BY position"
            ).fetchall()
            order = [row["id"] for row in queue]
            if job_id not in order:
                raise JobProblem("Only a waiting run can be moved.")
            order.remove(job_id)
            order.insert(max(0, place), job_id)
            for row, moved in zip(queue, order, strict=True):
                db.execute("UPDATE job SET position = ? WHERE id = ?", (row["position"], moved))
        self._changed()

    # ---- records ----

    def _state(self, job_id: str) -> str:
        with self.store.transaction() as db:
            row = db.execute("SELECT state FROM job WHERE id = ?", (job_id,)).fetchone()
        if row is None:
            raise JobProblem("This run no longer exists.")
        return row["state"]

    def _set(
        self, job_id: str, state: str, error: str | None = None, finished: bool = False
    ) -> None:
        with self.store.transaction() as db:
            db.execute(
                "UPDATE job SET state = ?, error = ?, finished_utc = ? WHERE id = ?",
                (JobState(state), error, now() if finished else None, job_id),
            )

    def _take_up(self, job_id: str) -> bool:
        """Queues a run that ended. Says whether its image still lies where it did back then."""
        with self.store.transaction() as db:
            row = db.execute("SELECT image_id FROM job WHERE id = ?", (job_id,)).fetchone()
            refuse_registered(db, row["image_id"])
            # In one step with the question above, so that no registration comes in between.
            db.execute("UPDATE job SET state = 'queued' WHERE id = ?", (job_id,))
            return self._began_at(job_id) in (None, move_of(db, row["image_id"]))

    def _began_at(self, job_id: str) -> tuple[float, float] | None:
        try:
            order = json.loads((own(self.folder, job_id) / "order.json").read_text("utf-8"))
        except (OSError, ValueError):
            return None
        east, north = order.get("move") or (0.0, 0.0)
        return east, north

    def _forget(self, job_id: str) -> None:
        """Drops saved progress and the targets found so far."""
        shutil.rmtree(own(self.folder, job_id), ignore_errors=True)
        with self.store.transaction() as db:
            db.execute("DELETE FROM detection WHERE job_id = ?", (job_id,))
            db.execute(
                "UPDATE job SET progress = 0, seconds_used = 0, targets_so_far = 0 WHERE id = ?",
                (job_id,),
            )

    def _remove(self, job_id: str) -> None:
        shutil.rmtree(own(self.folder, job_id), ignore_errors=True)
        with self.store.transaction() as db:
            row = db.execute(
                """SELECT image.id, image.name, job.state FROM job JOIN image
                   ON image.id = job.image_id WHERE job.id = ?""",
                (job_id,),
            ).fetchone()
            if row is None:
                return
            db.execute("DELETE FROM job WHERE id = ?", (job_id,))
            manual = db.execute(
                "SELECT 1 FROM detection WHERE image_id = ? AND source = 'manual'", (row["id"],)
            ).fetchone()
            if row["state"] == "done":
                if manual:
                    ShapefileWriter.mark(db, row["id"])
                else:
                    ShapefileWriter.mark_removed(db, row["id"])
        self.shapefiles.look()

    # ---- the running job ----

    def _ask(self, what: str) -> None:
        """Tells the running worker to end. Call with the lock held."""
        live = self._live
        if live is None:
            return
        live.wanted = what
        process = live.process
        if process is None:
            return
        if what == "pause":
            live.stage = "Pausing"
            _tell(process, "pause")
            timer = threading.Timer(PAUSE_SECONDS, process.kill)
            timer.daemon = True
            timer.start()
        else:
            process.kill()

    def _next(self) -> sqlite3.Row | None:
        with self.store.transaction() as db:
            row = db.execute(
                """SELECT job.*, image.path, image.satellite, image.sea_level,
                          earlier.path AS earlier_path
                     FROM job JOIN image ON image.id = job.image_id
                     LEFT JOIN image earlier ON earlier.id = job.earlier_image_id
                    WHERE job.state = 'queued' ORDER BY job.position LIMIT 1"""
            ).fetchone()
            if row:
                db.execute(
                    "UPDATE job SET state = 'running', error = NULL WHERE id = ?", (row["id"],)
                )
            return row

    def _loop(self) -> None:
        while True:
            with self._work:
                job = None
                while not self._closing and (self._held or (job := self._next()) is None):
                    self._work.wait()
                if job is None:
                    return
                self._live = Live(job["id"], job["seconds_used"])
            self._changed()
            try:
                self._run(job, self._live)
            except Exception as error:  # one bad image must not end the queue (JOB-9)
                log.exception("job %s", job["id"])
                problem = "This image could not be processed. Try again."
                self._end(job["id"], "failed", f"{problem}\n{type(error).__name__}: {error}")
            self._changed()

    def _run(self, job: sqlite3.Row, live: Live) -> None:
        folder = own(self.folder, job["id"])
        if shutil.disk_usage(self.folder).free < LEAST_FREE_BYTES:
            self._end(
                job["id"], "failed", "The disk is almost full. Free at least 2 GB, then try again."
            )
            return
        try:
            self._write_order(job, folder)
        except JobProblem as problem:
            self._end(job["id"], "failed", str(problem))
            return
        code = self._work_through(folder, live)
        with self._lock:
            if self._removed(job["id"]):
                return
            wanted = live.wanted
            if wanted == "stop":
                self._end(job["id"], "stopped")
        if wanted == "stop":
            self._keep_partial(job["id"])
        elif code == 0 and (folder / "result.json").is_file():
            self._finish(job, folder)
        elif wanted == "pause" or code == PAUSED:
            self._end(job["id"], "paused")
        else:
            words = (folder / "worker.log").read_text("utf-8", "replace")[-4000:]
            log.error("job %s ended with code %s\n%s", job["id"], code, words)
            problem, details = live.problem, live.details
            if not problem:
                problem = (
                    "Processing stopped unexpectedly. Try again; it continues where it was. "
                    "If it happens twice, run the self-test in Settings."
                )
                details = f"Code {code}. {words.strip().splitlines()[-1] if words.strip() else ''}"
            self._end(job["id"], "failed", f"{problem}\n{details[:300]}".strip())

    def _write_order(self, job: sqlite3.Row, folder: Path) -> None:
        kept = json.loads(job["settings"])
        settings = {k: v for k, v in kept.items() if k in SETTINGS}
        # Only the number is kept, because a backup from elsewhere could name any file (SEC-4).
        trained = self.learned_part(kept[TRAINED]) if kept.get(TRAINED) else None
        folder.mkdir(parents=True, exist_ok=True)
        land = self.area / "land"
        order = settings | {
            "product": job["path"],
            "plugin": str(self.plugins.path()),
            "earlier": job["earlier_path"],
            "land": str(land) if (land / "blocks.json").is_file() else None,
            "threads": self.threads,
            "learned": trained,
            "move": self._move(job["image_id"]),
            "sea_level": bool(job["sea_level"]),
        }
        path = folder / "order.json"
        if path.is_file():
            # Files may have moved with their drive letter; everything else stays as it was.
            old = json.loads(path.read_text("utf-8"))
            order |= {k: v for k, v in old.items() if k in settings}
        new = path.with_name("order.json.new")
        new.write_text(json.dumps(order), "utf-8")
        new.replace(path)

    def _move(self, image_id: str) -> tuple[float, float]:
        with self.store.transaction() as db:
            return move_of(db, image_id)

    def _work_through(self, folder: Path, live: Live) -> int:
        """Runs the worker and follows its progress until it ends."""
        with (folder / "worker.log").open("ab") as log:
            process = subprocess.Popen(  # noqa: S603
                [*self.worker, "job", str(folder)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=log,
                text=True,
                encoding="utf-8",
                errors="replace",
                **QUIET,
            )
            with self._lock:
                live.process = process
                if live.wanted:
                    self._ask(live.wanted)  # asked while the worker was starting
            saved = time.monotonic()
            for line in process.stdout or ():
                try:
                    message = json.loads(line)
                except ValueError:
                    continue
                with self._lock:
                    if live.wanted:
                        message.pop("stage", None)
                    live.hear(message)
                if time.monotonic() - saved > SAVE_SECONDS:
                    self._save(live)
                    saved = time.monotonic()
                self._changed()
            code = process.wait()
            for pipe in (process.stdin, process.stdout):
                if pipe:
                    try:
                        pipe.close()
                    except OSError:
                        pass
            self._save(live)
            return code

    def _save(self, live: Live) -> None:
        with self.store.transaction() as db:
            db.execute(
                """UPDATE job SET stage = ?, seconds_used = ?, progress = max(progress, ?),
                                  targets_so_far = ? WHERE id = ?""",
                (live.stage, live.seconds, live.progress, live.targets, live.job_id),
            )

    def _end(self, job_id: str, state: str, error: str | None = None) -> None:
        with self._lock:
            if self._removed(job_id):
                return
            self._set(job_id, state, error, finished=state != "paused")
            self._live = None

    def _removed(self, job_id: str) -> bool:
        """Deletes the running job if that was asked in its last moment. Needs the lock."""
        if self._live is None or self._live.wanted != "delete":
            return False
        self._live = None
        self._remove(job_id)
        return True

    # ---- results ----

    def _finish(self, job: sqlite3.Row, folder: Path) -> None:
        result = json.loads((folder / "result.json").read_text("utf-8"))
        with self._lock:
            if self._removed(job["id"]):
                return
            with self.store.transaction() as db:
                self._store(db, job, result)
                db.execute(
                    """UPDATE job SET state = 'done', progress = 1, stage = NULL, error = NULL,
                                      ran_on = ?, finished_utc = ? WHERE id = ?""",
                    (result["ran_on"], now(), job["id"]),
                )
                ShapefileWriter.mark(db, job["image_id"])
            self._live = None
        self.shapefiles.look()
        shutil.rmtree(folder, ignore_errors=True)

    def _store(self, db: sqlite3.Connection, job: sqlite3.Row, result: dict) -> None:
        """Saves the targets, and carries over what the operator decided before (JOB-11)."""
        kept = db.execute(
            """SELECT * FROM detection WHERE image_id = ? AND job_id <> ?
               AND (review <> 'unreviewed')""",
            (job["image_id"], job["id"]),
        ).fetchall()
        db.execute("DELETE FROM detection WHERE job_id = ?", (job["id"],))
        for old in kept:
            db.execute("UPDATE detection SET job_id = ? WHERE id = ?", (job["id"], old["id"]))
        db.execute("DELETE FROM job WHERE image_id = ? AND id <> ?", (job["image_id"], job["id"]))
        manual = db.execute(
            "SELECT * FROM detection WHERE image_id = ? AND source = 'manual'", (job["image_id"],)
        ).fetchall()
        known = [(row["lon"], row["lat"]) for row in [*kept, *manual]]
        self._insert_targets(db, job, result, known)

    def _insert_targets(
        self, db: sqlite3.Connection, job: sqlite3.Row, result: dict, known: list
    ) -> None:
        db.execute(
            "UPDATE image SET usable_area = ? WHERE id = ?",
            (json.dumps(result["hidden"]) if result.get("hidden") else None, job["image_id"]),
        )
        land = LandMap(self.area / "land")
        plugin, about = self.plugins.now, self.plugins.needed(job["satellite"])
        alone = about.earlier_image is not None and job["earlier_image_id"] is None
        apart = SAME_TARGET_M if plugin.shape == "box" else 0
        general = [] if result["complete"] else ["incomplete"]
        if alone:
            general.append("no_earlier_image")
        try:
            for target in result["targets"]:
                lon, lat = target["lon"], target["lat"]
                if any(distance_m(lon, lat, *place) <= apart for place in known):
                    continue
                reason, flags = judge(db, land, lon, lat, plugin.where)
                reason = reason or target.get("reason")
                flags = flags + target.get("flags", [])
                if reason is None and target["score"] <= job["cutoff"]:
                    reason = "score"
                if (target.get("length") or about.smallest_m) < about.smallest_m:
                    flags = [*flags, "below_tested_size"]
                target_id = str(uuid.uuid4())
                db.execute(
                    """INSERT INTO detection (id, image_id, job_id, source, lon, lat, score,
                                              confidence, length_m, width_m, heading_deg, speed_kn,
                                              target_type, outline, area_m2, motion, motion_by,
                                              filter_reason, flags, zone)
                       VALUES (?, ?, ?, 'auto', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        target_id,
                        job["image_id"],
                        job["id"],
                        lon,
                        lat,
                        target["score"],
                        about.sure(target["score"], alone),
                        *(target.get(k) for k in ("length", "width", "heading", "speed", "kind")),
                        json.dumps(target["outline"]) if "outline" in target else None,
                        target.get("area"),
                        target.get("motion", "standing"),
                        target.get("motion_by", "model" if "motion" in target else "no_search"),
                        reason,
                        ";".join([*general, *flags]),
                        zone(lon, lat),
                    ),
                )
                if wake := target.get("wake"):
                    line = {"type": "LineString", "coordinates": [wake[:2], wake[2:4]]}
                    db.execute(
                        "INSERT INTO wake VALUES (?, ?, ?, ?, ?)",
                        (
                            str(uuid.uuid4()),
                            job["image_id"],
                            target_id,
                            json.dumps(line),
                            wake[4],
                        ),
                    )
        finally:
            land.close()

    def _keep_partial(self, job_id: str) -> None:
        """Shows what a stopped job had found, marked incomplete, without a shapefile (JOB-6)."""
        folder = own(self.folder, job_id)
        if not (folder / "order.json").is_file():
            return
        with contextlib.suppress(subprocess.TimeoutExpired):  # then there is nothing to show
            subprocess.run(  # noqa: S603
                [*self.worker, "job", str(folder), "--finish-early"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=300,
                check=False,
                **QUIET,
            )
        with self._lock, self.store.transaction() as db:
            job = db.execute(
                """SELECT job.*, image.satellite FROM job JOIN image ON image.id = job.image_id
                   WHERE job.id = ? AND job.state = 'stopped'""",
                (job_id,),
            ).fetchone()
            other = (
                job
                and db.execute(
                    "SELECT 1 FROM job WHERE image_id = ? AND state = 'done'", (job["image_id"],)
                ).fetchone()
            )
            # If the image was moved meanwhile, these targets would lie at its old place.
            same = job and self._began_at(job_id) == move_of(db, job["image_id"])
            if job and same and not other and (folder / "result.json").is_file():
                result = json.loads((folder / "result.json").read_text("utf-8"))
                db.execute("DELETE FROM detection WHERE job_id = ?", (job_id,))
                self._insert_targets(db, job, result, [])
            if job:  # if it was started again meanwhile, the folder is in use
                shutil.rmtree(folder, ignore_errors=True)
        self._changed()


def group_name(db: sqlite3.Connection, name: str, own_id: str | None = None) -> str:
    """A name that no other group has, so that the operator can tell them apart."""
    name = " ".join(name.split())
    if not name:
        raise JobProblem("Give the job a name.")
    for row in db.execute("SELECT id, name FROM image_group"):
        if row["id"] != own_id and row["name"].casefold() == name.casefold():
            raise JobProblem("There is already a job with this name. Choose another name.")
    return name


def move_to_group(db: sqlite3.Connection, image_ids: Sequence[str], choice: GroupChoice) -> None:
    group_id = chosen_group(db, choice)
    db.executemany(
        "UPDATE image SET group_id = ? WHERE id = ?", [(group_id, one) for one in image_ids]
    )


def chosen_group(db: sqlite3.Connection, choice: GroupChoice) -> str | None:
    """The group that is meant, which is made if it is a new one."""
    group_id = choice.id
    if choice.name is not None:
        group_id = uuid.uuid4().hex
        db.execute(
            "INSERT INTO image_group (id, name, created_utc) VALUES (?, ?, ?)",
            (group_id, group_name(db, choice.name), now()),
        )
    elif (
        group_id
        and not db.execute("SELECT 1 FROM image_group WHERE id = ?", (group_id,)).fetchone()
    ):
        raise JobProblem("This job no longer exists.")
    return group_id


def _tell(process: subprocess.Popen, word: str) -> None:
    try:
        if process.stdin:
            process.stdin.write(word + "\n")
            process.stdin.flush()
    except OSError:
        pass  # it has already ended


def _ring(area: dict) -> list[tuple[float, float]]:
    try:
        ring = [(float(x), float(y)) for x, y in area["coordinates"][0]]
    except (KeyError, IndexError, TypeError, ValueError):
        ring = []
    if area.get("type") != "Polygon" or not 4 <= len(ring) <= 1000:
        raise JobProblem("The drawn area is not valid. Draw it again.")
    return ring


def _earlier_image(
    db: sqlite3.Connection, image: sqlite3.Row, chosen: str | None, about: Detector | None
) -> str | None:
    """The best older radar image of the same place in the library (DET-5)."""
    wanted = about.earlier_image if about else None
    if wanted is None:
        return None
    taken = datetime.fromisoformat(image["time_utc"])
    if chosen:
        row = db.execute("SELECT * FROM image WHERE id = ?", (chosen,)).fetchone()
        if (
            row is None
            or row["satellite"] != image["satellite"]
            or row["orbit_direction"] != image["orbit_direction"]
            or datetime.fromisoformat(row["time_utc"]) >= taken
        ):
            raise JobProblem(
                "The earlier image must be an older Sentinel-1 image with the same orbit direction."
            )
        return chosen
    ages = []
    for row in db.execute(
        """SELECT id, time_utc, footprint FROM image
            WHERE satellite = ? AND orbit_direction = ? AND id <> ? AND time_utc < ?""",
        (image["satellite"], image["orbit_direction"], image["id"], image["time_utc"]),
    ):
        age = (taken - datetime.fromisoformat(row["time_utc"])).total_seconds() / 86400
        if wanted.newest_days <= age <= wanted.oldest_days:
            ages.append((abs(age - wanted.ideal_age_days), row["id"], row["footprint"]))
    for _, number, footprint in sorted(ages):
        if _shared(image["footprint"], footprint) >= 0.9:
            return number
    return None


@lru_cache(maxsize=4096)
def _shared(footprint: str, other: str) -> float:
    """The part of a four-cornered footprint that another one covers, from 100 test points."""
    a, b, c, d = json.loads(footprint)["coordinates"][0][:4]
    ring = [tuple(p) for p in json.loads(other)["coordinates"][0]]
    hits = 0
    for i in range(10):
        for j in range(10):
            u, v = (i + 0.5) / 10, (j + 0.5) / 10
            x, y = (
                (1 - v) * ((1 - u) * a[k] + u * b[k]) + v * ((1 - u) * d[k] + u * c[k])
                for k in (0, 1)
            )
            hits += inside(x, y, ring)
    return hits / 100
