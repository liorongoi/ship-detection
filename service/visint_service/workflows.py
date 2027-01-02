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
import sqlite3
import threading
import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from typing import Literal, Protocol

from visint_contracts.api import (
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

from .downloads import Downloads
from .groups import Groups
from .internet import Internet
from .jobs import JobManager, JobProblem, _ring, chosen_group, now
from .library import Library
from .plugins import Plugins
from .processes import WORKER
from .sources import (
    NOTES,
    WATCHING,
    Arrived,
    CatalogSource,
    Change,
    Folder,
    Gone,
    LeftOut,
    OnlineArchive,
    Source,
    TryLater,
    count_from,
    text,
    utc,
)
from .store import Store

log = logging.getLogger("visint.workflows")

TURN_S = 1.0
TELL_S = 2.0  # the page reads everything again after a change, so not more often
AWAY_S = 15  # a page that is loaded again is gone for a moment
GRACE = timedelta(days=2)  # after the last day, for images of that day that come later
PROBLEM_WAIT = timedelta(minutes=10)  # the longest until it looks again after a problem
YEARS = range(1970, 2101)  # a date far outside is a slip, and cannot be counted with
UNDER_WAY = ("arriving", "found", "fetching", "ready", "registering", "searching")

ELSEWHERE = "It already belongs to another job, so it is left there."
TWICE = "It was searched in this job before."
REMOVED = "It was removed from the library."
NO_RUN = "Its run was deleted."
STOPPED = "Its run was stopped."
RUN_FAILED = "Its run failed."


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
        self.sources: dict[str, Source] = {
            "online": OnlineArchive(store, library, downloads, internet, plugins),
            "catalog": CatalogSource(library.catalog, library, plugins, worker),
            "folder": Folder(library.catalog, library, plugins, worker),
        }
        groups.leaving = self.remove
        self.geo: GeoRegistration | None = None
        self.open_page: Callable[[], None] | None = None  # set by whoever shows the page
        self._changed = changed
        self._work = threading.Condition()
        self._closing = self._woken = False
        self._looking: str | None = None
        self._away: dict[str, str | None] = {}  # of each workflow: why it cannot save images now
        self._dirty, self._told = False, 0.0
        self._pages, self._left, self._called = 0, time.monotonic(), False
        self._thread = threading.Thread(target=self._loop, name="workflows", daemon=True)

    def start(self) -> None:
        with self.store.transaction() as db:
            active = db.execute("SELECT group_id FROM workflow WHERE state = 'active'").fetchall()
        for row in active:
            self._resume_runs(row["group_id"])
        self._thread.start()

    def close(self) -> None:
        with self._work:
            self._closing = True
            self._work.notify_all()
        if self._thread.is_alive():
            self._thread.join(timeout=10)

    def _resume_runs(self, group_id: str) -> None:
        """Runs wait for the operator after a restart, but those of a workflow go on alone."""
        with self.store.transaction() as db:
            runs = db.execute(
                """SELECT job.id FROM job JOIN workflow_item i ON i.image_id = job.image_id
                    WHERE i.group_id = ? AND i.state = 'searching' AND job.state = 'paused'
                    ORDER BY job.position""",
                (group_id,),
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
            problem=row["problem"]
            or (
                self._away.get(row["group_id"])
                if counts["waiting"] and row["state"] != "paused"
                else None
            ),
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
        unwanted = []
        with self.store.transaction() as db:
            row = self._row(db, group_id)
            old = WorkflowPlan.model_validate_json(row["plan"])
            same = {name: getattr(old, name) for name in ASIDE}
            if plan.model_copy(update=same) != old:
                ask_again(db, group_id, plan, old)
            if plan.source != old.source:
                unwanted = self._fetched(db, group_id)
                db.execute(
                    "DELETE FROM workflow_item WHERE group_id = ? AND state = 'fetching'",
                    (group_id,),
                )
            if plan.until != old.until:
                _count_back(db, group_id, plan)
                db.execute(
                    "DELETE FROM workflow_item WHERE group_id = ? AND state = 'skipped'"
                    " AND note = ?",
                    (group_id, NOTES["late"]),
                )
            db.execute(
                """UPDATE workflow SET plan = ?, state = 'active', next_utc = ?, problem = NULL
                    WHERE group_id = ?""",
                (plan.model_dump_json(), now(), group_id),
            )
        self._let_go(old, unwanted)
        if row["state"] == "paused":
            self._resume_runs(group_id)
        return self._after(group_id)

    def act(
        self,
        group_id: str,
        action: WorkflowAction,
        allowed: Callable[[WorkflowPlan], WorkflowPlan] = lambda plan: plan,
    ) -> None:
        """`allowed` raises a JobProblem for a plan that may not go on here."""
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
                self._check(allowed(WorkflowPlan.model_validate_json(row["plan"])))
                db.execute(
                    "UPDATE workflow SET state = 'active', next_utc = ? WHERE group_id = ?",
                    (now(), group_id),
                )
        if action == WorkflowAction.RESUME:
            self._resume_runs(group_id)
        self._after(None)

    def remove(self, group_id: str) -> None:
        """Ends the workflow and its downloads. The job keeps its images and results."""
        with self.store.transaction() as db:
            row = db.execute("SELECT plan FROM workflow WHERE group_id = ?", (group_id,)).fetchone()
            if row is None:
                return
            unwanted = self._fetched(db, group_id)
            db.execute("DELETE FROM workflow WHERE group_id = ?", (group_id,))
        self._let_go(WorkflowPlan.model_validate_json(row["plan"]), unwanted)
        self._after(None)

    def _fetched(self, db: sqlite3.Connection, group_id: str) -> list[str]:
        """The downloads that were begun for this workflow and that nobody else waits for."""
        rows = db.execute(
            "SELECT began FROM workflow_item WHERE group_id = ? AND state = 'fetching'",
            (group_id,),
        ).fetchall()
        return self._alone(db, [one for row in rows for one in row["began"].split()], group_id)

    @staticmethod
    def _alone(db: sqlite3.Connection, numbers: Sequence[str], group_id: str) -> list[str]:
        others = db.execute(
            """SELECT key, earlier_key FROM workflow_item
                WHERE group_id <> ? AND state = 'fetching'""",
            (group_id,),
        ).fetchall()
        needed = {one for row in others for one in row}
        return [one for one in numbers if one not in needed]

    def _let_go(self, plan: WorkflowPlan, keys: Sequence[str]) -> None:
        if keys:
            self.sources[plan.source].let_go(keys)

    def preview(self, plan: WorkflowPlan) -> WorkflowPreview:
        """How many images the source has that fit, before the work begins."""
        self._check(plan)
        end = min(utc(plan.until) or datetime.now(UTC), datetime.now(UTC))
        start = utc(plan.start)
        if start is None and plan.mode not in ("history", "hybrid"):
            start = end - timedelta(days=30)
        found = self.sources[plan.source].fitting(plan, start, end)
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
        source = self.sources[plan.source]
        if plan.mode == "folder" and plan.source != "folder":
            raise JobProblem("Choose the folder to watch.")
        if any(moment and moment.year not in YEARS for moment in (plan.start, plan.until)):
            raise JobProblem("Choose dates between 1970 and 2100.")
        if plan.area:
            _ring(plan.area)
        source.check(plan)
        if not source.satellites(plan):
            raise JobProblem("The algorithm in use cannot read the chosen kinds of images.")
        start, until = utc(plan.start), utc(plan.until)
        if start and until and until <= start:
            raise JobProblem("The first date must be before the last date.")
        if plan.minutes < source.least_minutes:
            raise JobProblem("An online archive can be asked every 15 minutes at most.")
        if plan.georegister and (problem := self.geo_problem()):
            raise JobProblem(problem)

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
            # The operator can still press Try again after the end.
            rows = db.execute(
                """SELECT * FROM workflow w WHERE state = 'active' OR state = 'ended' AND EXISTS
                       (SELECT 1 FROM workflow_item i WHERE i.group_id = w.group_id
                           AND i.state IN ('failed', 'searching'))"""
            ).fetchall()
        for row in rows:
            if self._closing:
                return
            try:
                self._work_on(row)
            except Exception as error:  # one workflow must not hold up the others
                log.exception("workflow %s", row["group_id"])
                with self.store.transaction() as db:
                    db.execute(
                        "UPDATE workflow SET next_utc = ?, problem = ? WHERE group_id = ?",
                        (
                            text(datetime.now(UTC) + PROBLEM_WAIT),
                            f"This did not work ({type(error).__name__}).",
                            row["group_id"],
                        ),
                    )
                self._dirty = True

    def _work_on(self, row: sqlite3.Row) -> None:
        plan = WorkflowPlan.model_validate_json(row["plan"])
        active = row["state"] == "active"
        if active and row["next_utc"] <= now():
            self._look(row, plan)
        self._go_on(row["group_id"], plan)
        if active:
            self._finish(row["group_id"], plan)

    def _look(self, row: sqlite3.Row, plan: WorkflowPlan) -> None:
        """Writes down what is new. The items are worked on afterwards."""
        group_id, began = row["group_id"], datetime.now(UTC)
        self._looking = group_id
        self._changed()
        looked = datetime.fromisoformat(row["looked_utc"]) if row["looked_utc"] else None
        wait, problem = timedelta(minutes=plan.minutes), None
        try:
            items = self.sources[plan.source].look(plan, looked, began)
        except JobProblem as error:
            problem = str(error)
        except Exception as error:
            log.exception("look of workflow %s", group_id)
            problem = f"Looking for new images did not work ({type(error).__name__})."
        finally:
            self._looking = None
        end = self._end(plan)
        if problem:
            wait = min(wait, PROBLEM_WAIT)
        following = began + wait
        if end and began < end:
            following = min(following, end)
        with self.store.transaction() as db:
            # Nothing is stored if the operator changed or paused it meanwhile.
            kept = db.execute(
                """UPDATE workflow SET next_utc = ?, problem = ?,
                          looked_utc = CASE WHEN ? THEN looked_utc ELSE ? END
                    WHERE group_id = ? AND plan = ? AND state = 'active'""",
                (text(following), problem, bool(problem), text(began), group_id, row["plan"]),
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

    def _go_on(self, group_id: str, plan: WorkflowPlan) -> None:
        """Takes each item one step further, if its step has ended."""
        source = self.sources[plan.source]
        with self.store.transaction() as db:
            self._tried_again(db, group_id)
            rows = db.execute(
                f"SELECT * FROM workflow_item WHERE group_id = ? AND state IN {UNDER_WAY}"  # noqa: S608
                " AND state <> 'found'",
                (group_id,),
            ).fetchall()
            fetching = sum(row["state"] == "fetching" for row in rows)
            rows += db.execute(
                """SELECT * FROM workflow_item WHERE group_id = ? AND state = 'found'
                    AND (after_utc IS NULL OR after_utc <= ?) ORDER BY time_utc, key LIMIT ?""",
                (group_id, now(), max(0, source.at_once - fetching)),
            ).fetchall()
        ready = not rows or source.ready(plan)
        # While images cannot be saved, they wait, and no try is counted.
        away = self.library.catalog.away() if rows and source.saves(plan) else None
        self._dirty = self._dirty or away != self._away.get(group_id)
        self._away[group_id] = away
        for row in rows:
            if self._closing:
                return
            try:
                if row["state"] in ("arriving", "found", "fetching"):
                    if (ready or row["state"] == "fetching") and not away:
                        self._from_source(source, plan, row)
                elif change := getattr(self, f"_{row['state']}")(plan, row):
                    self._set(row, change)
            except JobProblem as problem:
                self._set(row, {"state": "failed", "note": str(problem)})
            except Exception as error:
                log.exception("an image of workflow %s", group_id)
                self._set(
                    row,
                    {"state": "failed", "note": f"This did not work ({type(error).__name__})."},
                )

    def _from_source(self, source: Source, plan: WorkflowPlan, row: sqlite3.Row) -> None:
        try:
            step = source.step(plan, row)
        except TryLater as problem:
            self._set(row, problem.about | self._later(source, plan, row, str(problem)))
            return
        if isinstance(step, Arrived):
            self._set(row, step.about | self._known(row, step.image_id))
        elif isinstance(step, LeftOut):
            self._set(row, step.about | {"state": "skipped", "note": step.why})
        elif isinstance(step, Change):
            kept = self._set(row, step.values)
            if not kept and step.values.get("began"):  # the workflow was deleted in this moment
                with self.store.transaction() as db:
                    unwanted = self._alone(db, step.values["began"].split(), row["group_id"])
                source.let_go(unwanted)
        elif isinstance(step, Gone):
            with self.store.transaction() as db:
                db.execute(
                    "DELETE FROM workflow_item WHERE group_id = ? AND key = ?",
                    (row["group_id"], row["key"]),
                )
            self._dirty = True

    def _set(self, row: sqlite3.Row, change: dict) -> bool:
        """Whether the item was still there."""
        names = ", ".join(f"{name} = ?" for name in change)
        with self.store.transaction() as db:
            kept = db.execute(
                f"UPDATE workflow_item SET {names}, changed_utc = ?"  # noqa: S608
                " WHERE group_id = ? AND key = ?",
                (*change.values(), now(), row["group_id"], row["key"]),
            )
        self._dirty = True
        if change.get("state") in ("found", "ready"):
            self._wake()
        return kept.rowcount > 0

    def _tried_again(self, db: sqlite3.Connection, group_id: str) -> None:
        """The operator may have pressed Try again for the run of a failed image."""
        changed = db.execute(
            """UPDATE workflow_item SET state = 'searching', note = NULL, seen = 0
                WHERE group_id = ? AND state = 'failed' AND EXISTS
                      (SELECT 1 FROM job WHERE job.id = (SELECT id FROM job newest
                              WHERE newest.image_id = workflow_item.image_id
                              ORDER BY created_utc DESC, position DESC LIMIT 1)
                          AND (job.state IN ('queued', 'running') OR job.state = 'done'
                               AND job.finished_utc >= workflow_item.changed_utc))""",
            (group_id,),
        )
        self._dirty = self._dirty or changed.rowcount > 0

    # ---- one step of one image, by the name of its state ----

    def _known(self, row: sqlite3.Row, image_id: str) -> dict:
        """Takes an image of the library into the job, unless another job holds it.

        An image has one result, so it stays where it is. Two workflows may find the same one: the
        first takes it here, in the same transaction that looks.
        """
        with self.store.transaction() as db:
            image = db.execute("SELECT group_id FROM image WHERE id = ?", (image_id,)).fetchone()
            twice = db.execute(
                "SELECT 1 FROM workflow_item WHERE group_id = ? AND image_id = ? AND key <> ?",
                (row["group_id"], image_id, row["key"]),
            ).fetchone()
            if image is None:
                return {"state": "skipped", "note": REMOVED}
            if image["group_id"] not in (None, row["group_id"]):
                return {"state": "skipped", "note": ELSEWHERE}
            if twice:
                return {"state": "skipped", "note": TWICE}
            db.execute(
                """UPDATE image SET group_id = ? WHERE id = ?
                      AND EXISTS (SELECT 1 FROM image_group WHERE id = ?)""",
                (row["group_id"], image_id, row["group_id"]),
            )
        return {"state": "ready", "image_id": image_id, "note": None}

    @staticmethod
    def _later(source: Source, plan: WorkflowPlan, row: sqlite3.Row, problem: str) -> dict:
        """Tries again after a while, and gives up after some times."""
        tries = row["tries"] + 1
        if tries >= source.tries:
            return {"state": "failed", "note": problem, "tries": tries}
        after = text(datetime.now(UTC) + source.wait(plan))
        return {"state": "found", "note": problem, "tries": tries, "after_utc": after}

    def _ready(self, plan: WorkflowPlan, row: sqlite3.Row) -> dict:
        if row["image_id"] is None:
            return {"state": "skipped", "note": REMOVED}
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
            return {"state": "skipped", "note": REMOVED}
        if self.geo is None:
            return self._search(plan, row, f"Not geo-registered. {self.geo_problem()}")
        state, note = self.geo.state(row["image_id"])
        if state == "running":
            return None
        if state == "failed":
            note = f"Not geo-registered. {note or ''}".strip()
        return self._search(plan, row, note)

    def _search(self, plan: WorkflowPlan, row: sqlite3.Row, note: str | None) -> dict:
        with self.store.transaction() as db:
            image = db.execute(
                "SELECT group_id FROM image WHERE id = ?", (row["image_id"],)
            ).fetchone()
        if image and image["group_id"] not in (None, row["group_id"]):
            return {"state": "skipped", "note": ELSEWHERE}  # the operator moved it meanwhile
        group = GroupChoice(id=row["group_id"])
        self.groups.move([row["image_id"]], group)
        area = plan.area if plan.inside_only else None
        self.jobs.add(JobRequest(image_ids=[row["image_id"]], area=area, group=group))
        return {"state": "searching", "note": note}

    def _searching(self, plan: WorkflowPlan, row: sqlite3.Row) -> dict | None:
        if row["image_id"] is None:
            return {"state": "skipped", "note": REMOVED}
        with self.store.transaction() as db:
            run = db.execute(
                """SELECT state, error FROM job WHERE image_id = ?
                    ORDER BY created_utc DESC, position DESC LIMIT 1""",
                (row["image_id"],),
            ).fetchone()
        if run is None:
            return {"state": "skipped", "note": NO_RUN}
        if run["state"] == "done":
            return {"state": "done"}
        if run["state"] == "failed":
            return {"state": "failed", "note": (run["error"] or RUN_FAILED).split("\n")[0]}
        return {"state": "failed", "note": STOPPED} if run["state"] == "stopped" else None

    # ---- the end ----

    @staticmethod
    def _end(plan: WorkflowPlan) -> datetime | None:
        """The moment of the last look, if the operator set one."""
        until = utc(plan.until)
        if until is None or plan.mode == "history":
            return None
        return until if plan.source == "folder" else until + GRACE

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
                (group_id, text(end) if end else "", now()),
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


def _count_back(db: sqlite3.Connection, group_id: str, plan: WorkflowPlan) -> None:
    """Sources are asked only for what is new since the last look, so the oldest item counts."""
    [looked] = db.execute(
        "SELECT looked_utc FROM workflow WHERE group_id = ?", (group_id,)
    ).fetchone()
    waiting = db.execute(
        """SELECT time_utc, signature FROM workflow_item
            WHERE group_id = ? AND state IN ('found', 'skipped')""",
        (group_id,),
    ).fetchall()
    if looked:
        db.execute(
            "UPDATE workflow SET looked_utc = ? WHERE group_id = ?",
            (count_from(plan, looked, waiting), group_id),
        )


def ask_again(
    db: sqlite3.Connection, group_id: str, plan: WorkflowPlan, old: WorkflowPlan | None = None
) -> None:
    """Forgets what was not searched yet, so that the next look finds it again if it fits.

    What a watched place had before the workflow began stays known, or else the next look would be
    the first one and take all that is new for old. Another place is watched from the beginning.
    """
    places = [
        (p.mode, p.source, p.folder, p.source != "folder" and p.area) for p in (plan, old) if p
    ]
    same = places[0] == places[-1]
    # Also what is there already, which was not wanted before.
    more = plan.mode == "folder" and plan.existing and old is not None and not old.existing
    if same and plan.mode in WATCHING and not more:
        _count_back(db, group_id, plan)
    else:
        db.execute("UPDATE workflow SET looked_utc = NULL WHERE group_id = ?", (group_id,))
        db.execute("DELETE FROM workflow_item WHERE group_id = ? AND state = 'before'", (group_id,))
    db.execute(
        "DELETE FROM workflow_item WHERE group_id = ? AND state IN ('arriving', 'found')",
        (group_id,),
    )
    # What the operator took off a list, or removed, does not come back by itself.
    asked = [NOTES[why] for why in ("kind", "early", "late", "cloud", "cover")] + [ELSEWHERE]
    db.execute(
        f"""DELETE FROM workflow_item WHERE group_id = ? AND state = 'skipped'
               AND (? OR note IN ({", ".join("?" * len(asked))}))""",  # noqa: S608
        (group_id, not same, *asked),
    )
