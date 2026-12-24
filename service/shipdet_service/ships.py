"""Reading and changing single ships. Every change is logged (REV-11)."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from typing import Any

from shipdet_contracts.api import Review, Ship, ShipChange

from .jobs import JobProblem, now
from .shapefiles import ShapefileWriter
from .store import Store

ONE = """
    SELECT d.*, p.mmsi FROM detection d
      LEFT JOIN ais_match m ON m.detection_id = d.id
      LEFT JOIN ais_position p ON p.id = m.position_id
     WHERE d.id = ?
"""


class Ships:
    def __init__(
        self, store: Store, shapefiles: ShapefileWriter, changed: Callable[[], None]
    ) -> None:
        self.store, self.shapefiles, self._changed = store, shapefiles, changed

    def on_map(self, image_id: str | None) -> dict[str, Any]:
        with self.store.transaction() as db:
            rows = db.execute(
                """SELECT id, image_id, lon, lat, score, review, filter_reason, motion, source
                     FROM detection WHERE ? IS NULL OR image_id = ? ORDER BY number""",
                (image_id, image_id),
            ).fetchall()
        return {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "geometry": {"type": "Point", "coordinates": [row["lon"], row["lat"]]},
                    "properties": {
                        "id": row["id"],
                        "image": row["image_id"],
                        "score": row["score"],
                        "review": row["review"],
                        "removed": row["filter_reason"] or "",
                        "motion": row["motion"],
                        "source": row["source"],
                    },
                }
                for row in rows
            ],
        }

    def one(self, ship_id: str) -> Ship:
        with self.store.transaction() as db:
            return self._record(self._row(db, ship_id))

    @staticmethod
    def _row(db: sqlite3.Connection, ship_id: str) -> sqlite3.Row:
        row = db.execute(ONE, (ship_id,)).fetchone()
        if row is None:
            raise JobProblem("This ship no longer exists.")
        return row

    @staticmethod
    def _record(row: sqlite3.Row) -> Ship:
        values = {name: row[name] for name in Ship.model_fields if name != "flags"}
        return Ship(**values, flags=[f for f in row["flags"].split(";") if f])

    def change(self, ship_id: str, change: ShipChange) -> Ship:
        """Accepting a ship that a filter removed puts it back (FLT-4)."""
        new = change.model_dump(exclude_none=True, mode="json")
        with self.store.transaction() as db:
            old = self._row(db, ship_id)
            if "motion" in new:
                new["motion_by"] = "operator"
            if new and "review" not in new:
                new["review"] = Review.EDITED.value
            for field, value in new.items():  # the names come from ShipChange, not from the caller
                if old[field] == value:
                    continue
                db.execute(f"UPDATE detection SET {field} = ? WHERE id = ?", (value, ship_id))  # noqa: S608
                db.execute(
                    """INSERT INTO decision (detection_id, time_utc, field, old_value, new_value)
                       VALUES (?, ?, ?, ?, ?)""",
                    (ship_id, now(), field, old[field], str(value)),
                )
            finished = db.execute(
                "SELECT 1 FROM job WHERE image_id = ? AND state = 'done'", (old["image_id"],)
            ).fetchone()
            if finished:
                ShapefileWriter.mark(db, old["image_id"])
            answer = self._record(self._row(db, ship_id))
        self.shapefiles.look()
        self._changed()
        return answer
