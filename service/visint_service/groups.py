"""What the operator calls a job: images whose runs belong together.

In the code this is a group, because `job` was already the name of one run on one image.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Literal

from visint_contracts.api import Group, GroupChoice

from .image_use import UNFINISHED
from .jobs import JobManager, JobProblem, group_name, move_to_group
from .library import Library
from .store import Store

# What goes with a deleted group: nothing, the runs with their targets, or the images as well.
With = Literal["nothing", "runs", "images"]


class Groups:
    def __init__(
        self, store: Store, library: Library, jobs: JobManager, changed: Callable[[], None]
    ) -> None:
        self.store, self.library, self.jobs, self._changed = store, library, jobs, changed
        self.leaving: Callable[[str], None] = lambda group_id: None  # ends what works for a group

    def all(self) -> list[Group]:
        """The newest first."""
        with self.store.transaction() as db:
            rows = db.execute(
                "SELECT id, name FROM image_group ORDER BY created_utc DESC, rowid DESC"
            ).fetchall()
        return [Group(id=row["id"], name=row["name"]) for row in rows]

    def move(self, image_ids: Sequence[str], choice: GroupChoice) -> None:
        with self.store.transaction() as db:
            move_to_group(db, image_ids, choice)
        self._changed()

    def rename(self, group_id: str, name: str) -> None:
        with self.store.transaction() as db:
            changed = db.execute(
                "UPDATE image_group SET name = ? WHERE id = ?",
                (group_name(db, name, group_id), group_id),
            )
            if not changed.rowcount:
                raise JobProblem("This job no longer exists.")
        self._changed()

    def delete(self, group_id: str, along: With) -> None:
        """The group goes last, so that a problem on the way leaves the rest of it together."""
        with self.store.transaction() as db:
            images = [
                row["id"]
                for row in db.execute("SELECT id FROM image WHERE group_id = ?", (group_id,))
            ]
            runs = db.execute(
                """SELECT job.id, job.state FROM job JOIN image ON image.id = job.image_id
                    WHERE image.group_id = ?""",
                (group_id,),
            ).fetchall()
        if along != "nothing" and any(run["state"] in UNFINISHED for run in runs):
            raise JobProblem("An image of this job is being processed. Stop its run first.")
        if along == "images":
            for image_id in images:
                self.library.remove(image_id)
        elif along == "runs":
            for run in runs:
                self.jobs.delete(run["id"])
        self.leaving(group_id)
        with self.store.transaction() as db:
            db.execute("DELETE FROM image_group WHERE id = ?", (group_id,))
        self._changed()
