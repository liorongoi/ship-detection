"""What a job does by itself: looks for new images, gets them, and has them searched.

A workflow belongs to a group, which the operator calls a job. One thread looks after all of them.
Each image that a workflow finds is an item, which goes from state to state:

    arriving -> found -> fetching -> ready -> registering -> searching -> done

A file is `arriving` until it no longer changes. `fetching` is only for an online archive, and
`registering` only if the operator switched geo-registration on. All is in the database, so that
the work goes on after the app was closed.
"""

from __future__ import annotations

import logging
import os
import sqlite3
import threading
import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal, Protocol

from visint_contracts.api import (
    FoundImage,
    GroupChoice,
    JobAction,
    JobRequest,
    Workflow,
    WorkflowAction,
    WorkflowCounts,
    WorkflowItem,
    WorkflowPlan,
    WorkflowPreview,
    WorkflowRequest,
)

from . import search
from .downloads import Downloads
from .groups import Groups
from .internet import Internet
from .jobs import JobManager, JobProblem, _ring, chosen_group, now
from .library import Library
from .plugins import Plugins
from .processes import WORKER, inspect
from .store import Store

log = logging.getLogger("visint.workflows")

TURN_S = 1.0
SETTLE_S = 10  # a file that did not change for so long has been copied completely
TELL_S = 2.0  # the page reads everything again after a change, so not more often
AWAY_S = 15  # a page that is loaded again is gone for a moment
AT_ONCE = 2  # images that are fetched at the same time for one workflow
# An archive gets an image hours or days after it was taken, so each look goes back this far.
LATE = timedelta(days=10)
GRACE = timedelta(days=2)  # after the last day, for the images of that day
LEAST_ONLINE = 15  # minutes, so that the provider is not asked all the time
FOLDER_TRIES, ONLINE_TRIES = 2, 5
WHOLE = 0.995  # of the area. The corners of an outline are rounded
DEEPEST = 6  # folders in folders
ARCHIVES = (".zip", ".tar", ".tar.gz", ".tgz")
MOVIES = (".mp4", ".mov", ".avi", ".mkv", ".ts", ".mpg", ".mpeg", ".m4v", ".wmv")
PICTURES = (".tif", ".tiff", ".jpg", ".jpeg", ".png", ".jp2", ".ntf", ".nitf")
RADAR, OPTICAL = ("S1",), ("S2", "L8", "L9")
UNDER_WAY = ("arriving", "found", "fetching", "ready", "registering", "searching")

NOTES = {
    "movie": "This is a movie. The algorithm needs Sentinel or Landsat images, so it is left out.",
    "picture": "This picture has no satellite data with it, so it is left out.",
    "kind": "This kind of image is not asked for, so it is left out.",
    "early": "It was taken before the chosen time.",
    "late": "It was taken after the chosen time.",
    "cloud": "It has more cloud than allowed.",
    "cover": "It shows too little of the area.",
    "elsewhere": "It already belongs to another job, so it is left there.",
    "twice": "It was searched in this job before.",
    "removed": "It was removed from the library.",
    "no_run": "Its run was deleted.",
    "stopped": "Its run was stopped.",
    "no_download": "Its download was taken off the list.",
    "run_failed": "Its run failed.",
}


class GeoRegistration(Protocol):
    """The optional step before the search for targets. It corrects the place of an image."""

    def problem(self) -> str | None:
        """Why it cannot be used now, in one sentence."""

    def start(self, image_id: str, options: dict) -> None:
        """Begins, and returns at once. It may be called again for the same image."""

    def state(self, image_id: str) -> tuple[Literal["running", "done", "failed"], str | None]:
        """How far it is, with one sentence for the operator. It does not wait."""


class Workflows:
    def __init__(
        self,
        store: Store,
        library: Library,
        jobs: JobManager,
        groups: Groups,
        downloads: Downloads,
        internet: Internet,
        plugins: Plugins,
        changed: Callable[[], None] = lambda: None,
        worker: Sequence[str] = WORKER,
    ) -> None:
        self.store, self.library, self.jobs, self.groups = store, library, jobs, groups
        self.downloads, self.internet, self.plugins = downloads, internet, plugins
        self.worker = tuple(worker)
        self.geo: GeoRegistration | None = None
        self.open_page: Callable[[], None] | None = None  # set by whoever shows the page
        self._changed = changed
        self._work = threading.Condition()
        self._closing = self._woken = False
        self._looking: str | None = None
        self._dirty, self._told = False, 0.0
        self._pages, self._left, self._called = 0, time.monotonic(), False
        self._thread = threading.Thread(target=self._loop, name="workflows", daemon=True)

    def start(self) -> None:
        self._resume_runs()
        self._thread.start()

    def close(self) -> None:
        with self._work:
            self._closing = True
            self._work.notify_all()
        if self._thread.is_alive():
            self._thread.join(timeout=10)

    def _resume_runs(self) -> None:
        """Runs wait for the operator after a restart, but those of a workflow go on alone."""
        with self.store.transaction() as db:
            runs = db.execute(
                """SELECT job.id FROM job JOIN workflow_item i ON i.image_id = job.image_id
                     JOIN workflow w ON w.group_id = i.group_id
                    WHERE w.state = 'active' AND i.state = 'searching' AND job.state = 'paused'
                    ORDER BY job.position"""
            ).fetchall()
        for run in runs:
            try:
                self.jobs.act(run["id"], JobAction.RESUME)
            except JobProblem as problem:
                log.warning("run %s: %s", run["id"], problem)

    def _wake(self) -> None:
        with self._work:
            self._woken = True
            self._work.notify_all()

    # ---- the page ----

    def page_opened(self) -> None:
        with self._work:
            self._pages += 1
            self._called = False

    def page_closed(self) -> None:
        with self._work:
            self._pages -= 1
            self._left = time.monotonic()

    def _call_operator(self) -> None:
        """Opens the page if results came and nobody has it open."""
        if self.open_page is None or self._called or self._pages > 0:
            return
        if time.monotonic() - self._left < AWAY_S or not self._unseen():
            return
        self._called = True
        self.open_page()

    def _unseen(self) -> bool:
        with self.store.transaction() as db:
            return bool(
                db.execute(
                    "SELECT 1 FROM workflow_item WHERE seen = 0 AND state IN ('done', 'failed')"
                ).fetchone()
            )

    # ---- what the operator sees and asks ----

    def geo_problem(self) -> str | None:
        if self.geo is None:
            return "Geo-registration is not in this version yet."
        return self.geo.problem()

    def all(self) -> list[Workflow]:
        """The newest first."""
        with self.store.transaction() as db:
            rows = db.execute(
                """SELECT w.*, g.name FROM workflow w JOIN image_group g ON g.id = w.group_id
                    ORDER BY w.created_utc DESC, w.rowid DESC"""
            ).fetchall()
            return [self._record(db, row) for row in rows]

    def _record(self, db: sqlite3.Connection, row: sqlite3.Row) -> Workflow:
        counts = db.execute(
            f"""SELECT count(*) FILTER (WHERE state IN {UNDER_WAY}) AS waiting,
                       count(*) FILTER (WHERE state = 'done') AS done,
                       count(*) FILTER (WHERE state = 'failed') AS failed,
                       count(*) FILTER (WHERE state = 'skipped') AS skipped,
                       count(*) FILTER (WHERE state IN ('done', 'failed') AND seen = 0) AS unseen,
                       coalesce(sum({TARGETS}) FILTER (WHERE state = 'done'), 0) AS targets,
                       coalesce(sum({TARGETS}) FILTER (WHERE state = 'done' AND seen = 0), 0)
                           AS unseen_targets
                  FROM workflow_item i WHERE group_id = ?""",  # noqa: S608
            (row["group_id"],),
        ).fetchone()
        return Workflow(
            id=row["group_id"],
            name=row["name"],
            plan=WorkflowPlan.model_validate_json(row["plan"]),
            state=row["state"],
            looking=self._looking == row["group_id"],
            looked_utc=row["looked_utc"],
            next_utc=row["next_utc"] if row["state"] == "active" else None,
            problem=row["problem"],
            counts=WorkflowCounts(**dict(counts)),
        )

    def items(self, group_id: str) -> list[WorkflowItem]:
        """What is under way, then the results with the newest first, then what did not fit."""
        with self.store.transaction() as db:
            rows = db.execute(
                f"""SELECT i.*, {TARGETS} AS targets FROM workflow_item i
                     WHERE group_id = ? AND state <> 'before'
                     ORDER BY state = 'skipped', state IN ('done', 'failed'), time_utc DESC, key
                     LIMIT 1000""",  # noqa: S608
                (group_id,),
            ).fetchall()
        names = WorkflowItem.model_fields.keys()
        return [WorkflowItem(**{name: row[name] for name in names}) for row in rows]

    def add(self, request: WorkflowRequest) -> Workflow:
        self._check(request.plan)
        with self.store.transaction() as db:
            group_id = chosen_group(db, request.group)
            if group_id is None:
                raise JobProblem("Give the job a name.")
            if db.execute("SELECT 1 FROM workflow WHERE group_id = ?", (group_id,)).fetchone():
                raise JobProblem("This job already has a workflow. Change that one.")
            db.execute(
                """INSERT INTO workflow (group_id, plan, state, next_utc, created_utc)
                   VALUES (?, ?, 'active', ?, ?)""",
                (group_id, request.plan.model_dump_json(), now(), now()),
            )
        return self._after(group_id)

    def change(self, group_id: str, plan: WorkflowPlan) -> Workflow:
        """Other images are wanted if the search changed, so those left out get another chance."""
        self._check(plan)
        with self.store.transaction() as db:
            old = WorkflowPlan.model_validate_json(self._row(db, group_id)["plan"])
            same = {name: getattr(old, name) for name in ASIDE}
            anew = plan.model_copy(update=same) != old
            db.execute(
                """UPDATE workflow SET plan = ?, state = 'active', next_utc = ?, problem = NULL,
                          looked_utc = CASE WHEN ? THEN NULL ELSE looked_utc END
                    WHERE group_id = ?""",
                (plan.model_dump_json(), now(), anew, group_id),
            )
            if anew:
                db.execute(
                    "DELETE FROM workflow_item WHERE group_id = ? AND state IN"
                    " ('before', 'arriving', 'found', 'skipped')",
                    (group_id,),
                )
        return self._after(group_id)

    def act(self, group_id: str, action: WorkflowAction) -> None:
        with self.store.transaction() as db:
            row = self._row(db, group_id)
            if action == WorkflowAction.SEEN:
                db.execute(
                    "UPDATE workflow_item SET seen = 1 WHERE group_id = ? AND seen = 0"
                    " AND state IN ('done', 'failed')",
                    (group_id,),
                )
            elif action == WorkflowAction.PAUSE:
                if row["state"] != "active":
                    raise JobProblem("This workflow is not running.")
                db.execute("UPDATE workflow SET state = 'paused' WHERE group_id = ?", (group_id,))
            else:
                self._check(WorkflowPlan.model_validate_json(row["plan"]))
                db.execute(
                    "UPDATE workflow SET state = 'active', next_utc = ? WHERE group_id = ?",
                    (now(), group_id),
                )
        self._after(None)

    def remove(self, group_id: str) -> None:
        """Ends the workflow. The job keeps its images and results."""
        with self.store.transaction() as db:
            db.execute("DELETE FROM workflow WHERE group_id = ?", (group_id,))
        self._after(None)

    def preview(self, plan: WorkflowPlan) -> WorkflowPreview:
        """How many images an online archive has that fit, before the work begins."""
        self._check(plan)
        if plan.source != "online":
            raise JobProblem("Only an online archive can tell this beforehand.")
        end = _utc(plan.until) or datetime.now(UTC)
        start = _utc(plan.start) or end - timedelta(days=30)
        found = self._online(plan, start, end)
        return WorkflowPreview(
            images=len(found),
            first_utc=found[0].time_utc if found else None,
            last_utc=found[-1].time_utc if found else None,
        )

    def _after(self, group_id: str | None) -> Workflow | None:
        self._changed()
        self._wake()
        return next((one for one in self.all() if one.id == group_id), None)

    @staticmethod
    def _row(db: sqlite3.Connection, group_id: str) -> sqlite3.Row:
        row = db.execute("SELECT * FROM workflow WHERE group_id = ?", (group_id,)).fetchone()
        if row is None:
            raise JobProblem("This workflow no longer exists.")
        return row

    def _check(self, plan: WorkflowPlan) -> None:
        """Refuses what could never work, while the operator is still there."""
        if plan.mode == "folder" and plan.source != "folder":
            raise JobProblem("Choose the folder to watch.")
        if plan.source == "folder" and not (plan.folder and os.path.isdir(plan.folder)):
            raise JobProblem(
                "The folder cannot be reached. Check the drive, or choose another one."
            )
        if plan.area:
            _ring(plan.area)
        elif plan.source == "online":
            raise JobProblem("Choose the area first.")
        if not self._satellites(plan):
            raise JobProblem("The algorithm in use cannot read the chosen kinds of images.")
        start, until = _utc(plan.start), _utc(plan.until)
        if plan.mode in ("history", "hybrid") and plan.source == "online" and start is None:
            raise JobProblem("Choose the first date.")
        if start and until and until <= start:
            raise JobProblem("The first date must be before the last date.")
        if plan.source == "online" and plan.minutes < LEAST_ONLINE:
            raise JobProblem("An online archive can be asked every 15 minutes at most.")
        if plan.georegister and (problem := self.geo_problem()):
            raise JobProblem(problem)

    def _satellites(self, plan: WorkflowPlan) -> list[str]:
        """Those of the chosen kinds that the algorithm reads and the source can have."""
        kinds = (RADAR if plan.radar else ()) + (OPTICAL if plan.optical else ())
        online = search.COLLECTIONS if plan.source == "online" else kinds
        return [s for s in kinds if s in online and self.plugins.detector(s)]

    # ---- the work ----

    def _loop(self) -> None:
        while True:
            with self._work:
                if not self._woken and not self._closing:
                    self._work.wait(TURN_S)
                self._woken = False
                if self._closing:
                    return
            try:
                self._turn()
                self._call_operator()
            except Exception:  # one bad moment must not end all workflows
                log.exception("workflows")
            self._tell()

    def _tell(self) -> None:
        if self._dirty and time.monotonic() - self._told > TELL_S:
            self._dirty, self._told = False, time.monotonic()
            self._changed()

    def _turn(self) -> None:
        with self.store.transaction() as db:
            rows = db.execute("SELECT * FROM workflow WHERE state = 'active'").fetchall()
        for row in rows:
            if self._closing:
                return
            plan = WorkflowPlan.model_validate_json(row["plan"])
            if row["next_utc"] <= now():
                self._look(row, plan)
            self._go_on(row["group_id"], plan)
            self._finish(row["group_id"], plan)

    def _look(self, row: sqlite3.Row, plan: WorkflowPlan) -> None:
        """Writes down what is new. The items are worked on afterwards."""
        group_id, began = row["group_id"], datetime.now(UTC)
        self._looking = group_id
        self._changed()
        looked = datetime.fromisoformat(row["looked_utc"]) if row["looked_utc"] else None
        wait, problem = timedelta(minutes=plan.minutes), None
        try:
            if plan.source == "online":
                items = self._look_online(plan, looked, began)
            else:
                items = self._look_in_folder(plan, looked)
        except JobProblem as error:
            problem = str(error)
        except Exception as error:
            log.exception("look of workflow %s", group_id)
            problem = f"Looking for new images did not work ({type(error).__name__})."
        finally:
            self._looking = None
        end = self._end(plan)
        if problem:
            wait = min(wait, timedelta(minutes=10))
        following = began + wait
        if end and began < end:
            following = min(following, end)
        with self.store.transaction() as db:
            # Nothing is stored if the operator changed or paused it meanwhile.
            kept = db.execute(
                """UPDATE workflow SET next_utc = ?, problem = ?,
                          looked_utc = CASE WHEN ? THEN looked_utc ELSE ? END
                    WHERE group_id = ? AND plan = ? AND state = 'active'""",
                (_text(following), problem, bool(problem), _text(began), group_id, row["plan"]),
            )
            if kept.rowcount and not problem:
                self._note_down(db, group_id, items)
        self._changed()

    @staticmethod
    def _note_down(db: sqlite3.Connection, group_id: str, items: list[dict]) -> None:
        for item in items:
            values = {"satellite": None, "time_utc": None, "cloud": None, "covered": None,
                      "signature": None, "note": None, "group_id": group_id,
                      "changed_utc": now()} | item  # fmt: skip
            # A file that was replaced after a failure is a new one.
            db.execute(
                """INSERT INTO workflow_item (group_id, key, name, state, satellite, time_utc,
                                              cloud, covered, signature, note, changed_utc)
                   VALUES (:group_id, :key, :name, :state, :satellite, :time_utc, :cloud,
                           :covered, :signature, :note, :changed_utc)
                   ON CONFLICT (group_id, key) DO UPDATE
                      SET state = excluded.state, signature = excluded.signature, tries = 0,
                          note = NULL, seen = 0, changed_utc = excluded.changed_utc
                    WHERE state = 'failed' AND image_id IS NULL
                      AND signature <> excluded.signature""",
                values,
            )

    def _look_online(
        self, plan: WorkflowPlan, looked: datetime | None, began: datetime
    ) -> list[dict]:
        since, until = _utc(plan.start), _utc(plan.until)
        if looked is None:
            start = since if plan.mode != "monitor" else began - LATE
        else:
            start = max(looked - LATE, since) if since else looked - LATE
            if plan.mode == "history":
                start = since
        end = min(until, began) if until else began
        # What an archive already has when a monitor begins is not new.
        state = "before" if plan.mode == "monitor" and looked is None else "found"
        return [
            {
                "key": one.id, "name": one.id, "state": state, "satellite": one.satellite,
                "time_utc": _text(one.time_utc), "cloud": one.cloud, "covered": one.covered,
            }
            for one in self._online(plan, start, end)
        ]  # fmt: skip

    def _online(self, plan: WorkflowPlan, start: datetime, end: datetime) -> list[FoundImage]:
        found = search.every(
            self.internet, plan.area, self._satellites(plan), start, end, plan.most_cloud
        )
        return [one for one in found if _covers(plan, one.covered)]

    def _look_in_folder(self, plan: WorkflowPlan, looked: datetime | None) -> list[dict]:
        folder = Path(plan.folder or "")
        if not folder.is_dir():
            raise JobProblem(
                "The folder cannot be reached. Check the drive, or choose another one."
            )
        leave = looked is None and (
            plan.mode == "monitor" or (plan.mode == "folder" and not plan.existing)
        )
        items = []
        for path, kind in products_in(folder):
            item = {"key": str(path), "name": path.name, "signature": signature(path)}
            if leave:
                item["state"] = "before"
            elif kind == "product":
                item["state"] = "arriving"
            elif plan.mode == "folder":
                item |= {"state": "skipped", "note": NOTES[kind]}
            else:
                continue  # an archive may hold anything
            items.append(item)
        return items

    def _go_on(self, group_id: str, plan: WorkflowPlan) -> None:
        """Takes each item one step further, if its step has ended."""
        with self.store.transaction() as db:
            rows = db.execute(
                f"SELECT * FROM workflow_item WHERE group_id = ? AND state IN {UNDER_WAY}"  # noqa: S608
                " AND state <> 'found'",
                (group_id,),
            ).fetchall()
            fetching = sum(row["state"] == "fetching" for row in rows)
            rows += db.execute(
                """SELECT * FROM workflow_item WHERE group_id = ? AND state = 'found'
                    AND (after_utc IS NULL OR after_utc <= ?) ORDER BY time_utc, key LIMIT ?""",
                # A file is read at once and takes a moment, so the others get their turn.
                (group_id, now(), AT_ONCE - fetching if plan.source == "online" else 1),
            ).fetchall()
            self._tried_again(db, group_id)
        for row in rows:
            if self._closing:
                return
            step = getattr(self, f"_{row['state']}")
            try:
                change = step(plan, row)
            except JobProblem as problem:
                change = {"state": "failed", "note": str(problem)}
            except Exception as error:
                log.exception("image %s of workflow %s", row["key"], group_id)
                change = {"state": "failed", "note": f"This did not work ({type(error).__name__})."}
            if change:
                self._set(row, change)

    def _set(self, row: sqlite3.Row, change: dict) -> None:
        names = ", ".join(f"{name} = ?" for name in change)
        with self.store.transaction() as db:
            db.execute(
                f"UPDATE workflow_item SET {names}, changed_utc = ?"  # noqa: S608
                " WHERE group_id = ? AND key = ?",
                (*change.values(), now(), row["group_id"], row["key"]),
            )
        self._dirty = True
        if change.get("state") in ("found", "ready"):
            self._wake()

    def _tried_again(self, db: sqlite3.Connection, group_id: str) -> None:
        """The operator may have pressed Try again for the run of a failed image."""
        changed = db.execute(
            """UPDATE workflow_item SET state = 'searching', note = NULL, seen = 0
                WHERE group_id = ? AND state = 'failed' AND image_id IN
                      (SELECT image_id FROM job WHERE state IN ('queued', 'running', 'done'))""",
            (group_id,),
        )
        self._dirty = self._dirty or changed.rowcount > 0

    # ---- one step of one image, by the name of its state ----

    def _arriving(self, plan: WorkflowPlan, row: sqlite3.Row) -> dict | None:
        if datetime.now(UTC) - datetime.fromisoformat(row["changed_utc"]) < timedelta(
            seconds=SETTLE_S
        ):
            return None
        seen = signature(Path(row["key"]))
        if seen != row["signature"]:
            return {"signature": seen}
        return {"state": "found"}

    def _found(self, plan: WorkflowPlan, row: sqlite3.Row) -> dict:
        if plan.source == "online":
            if image_id := self._in_library(row["key"]):
                return self._known(row, image_id)
            self.downloads.add([row["key"]])
            return {"state": "fetching", "note": None}
        [found, *others] = inspect([Path(row["key"])], self.worker)
        if problem := found.get("problem"):
            return self._later(row, plan, problem)
        if others:  # cannot happen for what `products_in` names
            return {"state": "failed", "note": NOTES["picture"]}
        about = {
            "name": found["name"], "satellite": found["satellite"], "time_utc": found["time_utc"],
            "cloud": found["cloud"],
        }  # fmt: skip
        if plan.area:
            about["covered"] = search._covered(_ring(plan.area), found["footprint"])
        if why := self._unwanted(plan, about):
            return about | {"state": "skipped", "note": NOTES[why]}
        answer = self.library.add_found(found, plan.copy_to_library)
        if answer.image is None:
            return about | self._later(row, plan, answer.problem or NOTES["picture"])
        return about | self._known(row, answer.image.id)

    def _unwanted(self, plan: WorkflowPlan, about: dict) -> str | None:
        if about["satellite"] not in self._satellites(plan):
            return "kind"
        taken = datetime.fromisoformat(about["time_utc"])
        if plan.mode in ("history", "hybrid"):
            if (start := _utc(plan.start)) and taken < start:
                return "early"
            if (until := _utc(plan.until)) and taken > until:
                return "late"
        if about["cloud"] is not None and about["cloud"] > plan.most_cloud:
            return "cloud"
        if plan.area and not _covers(plan, about["covered"]):
            return "cover"
        return None

    def _known(self, row: sqlite3.Row, image_id: str) -> dict:
        """An image of the library. What another job holds stays there: it has one result."""
        with self.store.transaction() as db:
            image = db.execute("SELECT group_id FROM image WHERE id = ?", (image_id,)).fetchone()
            twice = db.execute(
                "SELECT 1 FROM workflow_item WHERE group_id = ? AND image_id = ? AND key <> ?",
                (row["group_id"], image_id, row["key"]),
            ).fetchone()
        if image is None:
            return {"state": "skipped", "note": NOTES["removed"]}
        if image["group_id"] not in (None, row["group_id"]):
            return {"state": "skipped", "note": NOTES["elsewhere"]}
        if twice:
            return {"state": "skipped", "note": NOTES["twice"]}
        return {"state": "ready", "image_id": image_id, "note": None}

    def _later(self, row: sqlite3.Row, plan: WorkflowPlan, problem: str) -> dict:
        """Tries again after a while, and gives up after some times."""
        online = plan.source == "online"
        tries = row["tries"] + 1
        if tries >= (ONLINE_TRIES if online else FOLDER_TRIES):
            return {"state": "failed", "note": problem, "tries": tries}
        wait = min(max(plan.minutes, 10), 360) if online else 1
        after = _text(datetime.now(UTC) + timedelta(minutes=wait))
        return {"state": "found", "note": problem, "tries": tries, "after_utc": after}

    def _fetching(self, plan: WorkflowPlan, row: sqlite3.Row) -> dict | None:
        # In this order, because an image is in the library before its download is off the list.
        waiting = {one.id: one for one in self.downloads.all()}
        image_id = self._in_library(row["key"])
        if image_id is None:
            one = waiting.get(row["key"])
            if one is None:
                return {"state": "skipped", "note": NOTES["no_download"]}
            if one.state != "failed":
                return None
            self.downloads.remove(one.id)
            return self._later(row, plan, one.error or "")
        if row["earlier_key"] is None and (older := self._earlier(image_id, row["key"])):
            self.downloads.add([older])
            return {"earlier_key": older}
        helper = waiting.get(row["earlier_key"] or "")
        if helper and helper.state != "failed":
            return None
        if helper:
            self.downloads.remove(helper.id)  # the search works without it, and says so
        return self._known(row, image_id)

    def _earlier(self, image_id: str, number: str) -> str | None:
        """The older radar image that helps to tell platforms from targets (SRC-10)."""
        about = self.plugins.detector(number[:2])
        if about is None or about.earlier_image is None:
            return None
        image = next((one for one in self.library.images() if one.id == image_id), None)
        if image is None or image.earlier_image_id:
            return None
        try:
            older = search.earlier(self.internet, number)
        except (JobProblem, LookupError, ValueError):
            return None
        return older.id if older and not self._in_library(older.id) else None

    def _in_library(self, number: str) -> str | None:
        with self.store.transaction() as db:
            images = db.execute(
                "SELECT id, name FROM image WHERE satellite = ?", (number[:2],)
            ).fetchall()
        return next((i["id"] for i in images if search.same_image(number, i["name"])), None)

    def _ready(self, plan: WorkflowPlan, row: sqlite3.Row) -> dict:
        if row["image_id"] is None:
            return {"state": "skipped", "note": NOTES["removed"]}
        if not plan.georegister:
            return self._search(plan, row, None)
        if (problem := self.geo_problem()) is None:
            try:
                self.geo.start(row["image_id"], plan.georegister_options or {})
                return {"state": "registering"}
            except JobProblem as error:  # such as a map that was removed from the list
                problem = str(error)
        return self._search(plan, row, f"Not geo-registered. {problem}")

    def _registering(self, plan: WorkflowPlan, row: sqlite3.Row) -> dict | None:
        if row["image_id"] is None:
            return {"state": "skipped", "note": NOTES["removed"]}
        if self.geo is None:
            return self._search(plan, row, f"Not geo-registered. {self.geo_problem()}")
        state, note = self.geo.state(row["image_id"])
        if state == "running":
            return None
        if state == "failed":
            note = f"Not geo-registered. {note or ''}".strip()
        return self._search(plan, row, note)

    def _search(self, plan: WorkflowPlan, row: sqlite3.Row, note: str | None) -> dict:
        group = GroupChoice(id=row["group_id"])
        self.groups.move([row["image_id"]], group)
        area = plan.area if plan.inside_only else None
        self.jobs.add(JobRequest(image_ids=[row["image_id"]], area=area, group=group))
        return {"state": "searching", "note": note}

    def _searching(self, plan: WorkflowPlan, row: sqlite3.Row) -> dict | None:
        if row["image_id"] is None:
            return {"state": "skipped", "note": NOTES["removed"]}
        with self.store.transaction() as db:
            run = db.execute(
                """SELECT state, error FROM job WHERE image_id = ?
                    ORDER BY created_utc DESC, position DESC LIMIT 1""",
                (row["image_id"],),
            ).fetchone()
        if run is None:
            return {"state": "skipped", "note": NOTES["no_run"]}
        if run["state"] == "done":
            return {"state": "done"}
        if run["state"] == "failed":
            return {"state": "failed", "note": (run["error"] or NOTES["run_failed"]).split("\n")[0]}
        return {"state": "failed", "note": NOTES["stopped"]} if run["state"] == "stopped" else None

    # ---- the end ----

    @staticmethod
    def _end(plan: WorkflowPlan) -> datetime | None:
        """The moment of the last look, if the operator set one."""
        until = _utc(plan.until)
        if until is None or plan.mode == "history":
            return None
        return until + GRACE if plan.source == "online" else until

    def _finish(self, group_id: str, plan: WorkflowPlan) -> None:
        end = self._end(plan)
        if end is None and plan.mode != "history":
            return
        with self.store.transaction() as db:
            ended = db.execute(
                f"""UPDATE workflow SET state = 'ended'
                     WHERE group_id = ? AND state = 'active' AND problem IS NULL
                       AND looked_utc >= ? AND next_utc > ? AND NOT EXISTS
                           (SELECT 1 FROM workflow_item WHERE group_id = workflow.group_id
                               AND state IN {UNDER_WAY})""",  # noqa: S608
                (group_id, _text(end) if end else "", now()),
            )
        if ended.rowcount:
            self._dirty = True


# What is known of the targets of an item's image, as in the list of images.
TARGETS = """(SELECT count(*) FROM detection d WHERE d.image_id = i.image_id
               AND d.review <> 'declined'
               AND (d.filter_reason IS NULL OR d.review <> 'unreviewed'))"""
# What may change in a plan without another search for images.
ASIDE = ("minutes", "until", "inside_only", "georegister", "georegister_options", "notify",
         "copy_to_library")  # fmt: skip


def products_in(folder: Path) -> list[tuple[Path, Literal["product", "movie", "picture"]]]:
    """What lies in a folder and the folders in it, by its names alone."""
    found = []

    def walk(place: Path, depth: int) -> None:
        with os.scandir(place) as entries:
            inside = sorted(entries, key=lambda entry: entry.name)
        if depth and _is_product([entry.name.lower() for entry in inside]):
            found.append((place, "product"))
            return
        for entry in inside:
            name = entry.name.lower()
            if name.startswith((".", "~", "$")) or entry.is_symlink():
                continue
            if entry.is_dir():
                if depth < DEEPEST:
                    try:
                        walk(Path(entry.path), depth + 1)
                    except OSError:  # one closed folder does not hide the others
                        log.warning("a folder inside a watched folder cannot be read")
            elif name.endswith(ARCHIVES):
                found.append((Path(entry.path), "product"))
            elif name.endswith(MOVIES):
                found.append((Path(entry.path), "movie"))
            elif name.endswith(PICTURES):
                found.append((Path(entry.path), "picture"))

    try:
        # A folder may be a product itself, but then there is nothing to watch.
        walk(folder, 0)
    except OSError as error:
        raise JobProblem(
            "The folder cannot be reached. Check the drive, or choose another one."
        ) from error
    return found


def _is_product(names: list[str]) -> bool:
    return any(
        name == "manifest.safe" or name.startswith("mtd_msil") or name.endswith("_mtl.txt")
        for name in names
    )


def signature(path: Path) -> str:
    """Changes while files are still being copied. Empty if there is nothing."""
    try:
        files = [path] if path.is_file() else [p for p in path.rglob("*") if p.is_file()]
        stats = [file.stat() for file in files]
    except OSError:
        return ""
    newest = max((s.st_mtime_ns for s in stats), default=0)
    return f"{len(stats)} {sum(s.st_size for s in stats)} {newest}"


def _covers(plan: WorkflowPlan, covered: float) -> bool:
    return covered >= (WHOLE if plan.least_cover == 100 else plan.least_cover / 100)


def _utc(moment: datetime | None) -> datetime | None:
    """A moment without a zone is meant as UTC, as everywhere in the app."""
    if moment is None:
        return None
    return moment.astimezone(UTC) if moment.tzinfo else moment.replace(tzinfo=UTC)


def _text(moment: datetime) -> str:
    return _utc(moment).strftime("%Y-%m-%dT%H:%M:%SZ")
