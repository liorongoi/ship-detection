"""Reading and changing single ships. Every change is logged (REV-11)."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from typing import Any

from shipdet_contracts.api import Review, Ship, ShipChange

from .jobs import JobProblem, now
from .places import box, fixed_objects_at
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
            self._write(db, old, new)
            answer = self._record(self._row(db, ship_id))
        self.shapefiles.look()
        self._changed()
        return answer

    @staticmethod
    def _write(db: sqlite3.Connection, old: sqlite3.Row, new: dict[str, Any]) -> None:
        for field, value in new.items():  # the names never come from the caller
            if old[field] == value:
                continue
            db.execute(f"UPDATE detection SET {field} = ? WHERE id = ?", (value, old["id"]))  # noqa: S608
            db.execute(
                """INSERT INTO decision (detection_id, time_utc, field, old_value, new_value)
                   VALUES (?, ?, ?, ?, ?)""",
                (old["id"], now(), field, old[field], None if value is None else str(value)),
            )
        finished = db.execute(
            "SELECT 1 FROM job WHERE image_id = ? AND state = 'done'", (old["image_id"],)
        ).fetchone()
        if finished:
            ShapefileWriter.mark(db, old["image_id"])

    def fixed_objects(self) -> dict[str, Any]:
        with self.store.transaction() as db:
            rows = db.execute("SELECT lon, lat, kind FROM fixed_object WHERE removed = 0")
            features = [
                {
                    "type": "Feature",
                    "geometry": {"type": "Point", "coordinates": [r["lon"], r["lat"]]},
                    "properties": {"kind": r["kind"]},
                }
                for r in rows
            ]
        return {"type": "FeatureCollection", "features": features}

    def set_fixed(self, ship_id: str, fixed: bool) -> Ship:
        """Edits the map of fixed objects where a detection is, for all images (FLT-2).

        Detections there that nobody reviewed are removed or put back with it.
        """
        with self.store.transaction() as db:
            ship = self._row(db, ship_id)
            lon, lat = ship["lon"], ship["lat"]
            there = fixed_objects_at(db, lon, lat)
            if fixed and not there:
                db.execute(
                    """INSERT INTO fixed_object (lon, lat, kind, source, added_utc)
                       VALUES (?, ?, 'other', 'operator', ?)""",
                    (lon, lat, now()),
                )
            elif not fixed:
                for number in there:
                    db.execute(
                        "DELETE FROM fixed_object WHERE id = ? AND source = 'operator'", (number,)
                    )
                    # Those from the package stay known, so that its next version leaves them out.
                    db.execute("UPDATE fixed_object SET removed = 1 WHERE id = ?", (number,))
            if ship["review"] != "unreviewed":
                self._write(db, ship, {"review": Review.UNREVIEWED.value})
            south, north, west, east = box(lon, lat)
            # Twice the reach, because what was taken off may have stood on the far side.
            near = db.execute(
                """SELECT * FROM detection WHERE source = 'auto' AND review = 'unreviewed'
                     AND (filter_reason IS NULL OR filter_reason = 'fixed_object')
                     AND lat BETWEEN ? AND ? AND lon BETWEEN ? AND ?""",
                (2 * south - lat, 2 * north - lat, 2 * west - lon, 2 * east - lon),
            ).fetchall()
            for one in near:
                reason = "fixed_object" if fixed_objects_at(db, one["lon"], one["lat"]) else None
                if reason != one["filter_reason"]:
                    self._write(db, one, {"filter_reason": reason})
            answer = self._record(self._row(db, ship_id))
        self.shapefiles.look()
        self._changed()
        return answer
