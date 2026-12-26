"""Reading and changing single ships. Every change is logged (REV-11)."""

from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Callable
from typing import Any

from shipdet_contracts.api import (
    Decisions,
    Line,
    Motion,
    MotionBefore,
    Motions,
    NewShip,
    Review,
    Ship,
    ShipChange,
)

from .jobs import JobProblem, now
from .places import bearing, box, distance_m, fixed_objects_at, zone
from .shapefiles import ShapefileWriter
from .store import Store

ALL = """
    SELECT d.*, p.mmsi, m.distance_m AS ais_distance_m,
           m.made_by IS 'operator' AS ais_by_operator FROM detection d
      LEFT JOIN ais_match m ON m.detection_id = d.id
      LEFT JOIN ais_position p ON p.id = m.position_id
"""


class Ships:
    def __init__(
        self, store: Store, shapefiles: ShapefileWriter, changed: Callable[[], None]
    ) -> None:
        self.store, self.shapefiles, self._changed = store, shapefiles, changed

    def on_map(self, image_id: str | None) -> dict[str, Any]:
        with self.store.transaction() as db:
            rows = db.execute(
                # Those below the score cut-off stay out of sight: they are mostly waves.
                """SELECT id, image_id, lon, lat, score, confidence, review, filter_reason, motion,
                          source, length_m, width_m, heading_deg, flags, note, ais_status
                     FROM detection
                    WHERE (? IS NULL OR image_id = ?)
                      AND (filter_reason IS NOT 'score' OR review <> 'unreviewed')
                    ORDER BY number""",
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
                        "confidence": row["confidence"],
                        "review": row["review"],
                        "removed": row["filter_reason"] or "",
                        "motion": row["motion"],
                        "source": row["source"],
                        "length": row["length_m"],
                        "width": row["width_m"],
                        "heading": row["heading_deg"],
                        "flags": row["flags"],
                        "noted": bool(row["note"]),
                        "ais": row["ais_status"] or "",
                    },
                }
                for row in rows
            ],
        }

    def one(self, ship_id: str) -> Ship:
        with self.store.transaction() as db:
            return self._record(self._row(db, ship_id))

    def check_all(self) -> None:
        """Fails if there is a ship that the app could not show."""
        with self.store.transaction() as db:
            for row in db.execute(ALL):
                self._record(row)

    @staticmethod
    def _row(db: sqlite3.Connection, ship_id: str) -> sqlite3.Row:
        row = db.execute(ALL + " WHERE d.id = ?", (ship_id,)).fetchone()
        if row is None:
            raise JobProblem("This ship no longer exists.")
        return row

    @staticmethod
    def _record(row: sqlite3.Row) -> Ship:
        values = {name: row[name] for name in Ship.model_fields if name != "flags"}
        return Ship(**values, flags=[f for f in row["flags"].split(";") if f])

    def change(self, ship_id: str, change: ShipChange) -> Ship:
        """Accepting a ship that a filter removed puts it back (FLT-4)."""
        new = change.model_dump(exclude_none=True, mode="json", exclude={"line"})
        if change.line:
            new |= _measure(change.line)
        with self.store.transaction() as db:
            old = self._row(db, ship_id)
            if "motion" in new:
                new["motion_by"] = "operator"
                new["speed_kn"] = _speed(db, old, new["motion"])
            if new.keys() - {"note", "review"} and "review" not in new:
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
        if finished or old["source"] == "manual":
            ShapefileWriter.mark(db, old["image_id"])

    def decide(self, request: Decisions) -> None:
        """One decision for many ships, saved together (REV-4)."""
        with self.store.transaction() as db:
            for ship_id in request.ids:
                self._write(db, self._row(db, ship_id), {"review": request.review.value})
        self.shapefiles.look()
        self._changed()

    def correct(self, request: Motions) -> list[MotionBefore]:
        """The motion of many ships, saved together. Returns what `take_back` needs."""
        before = []
        with self.store.transaction() as db:
            for ship_id in dict.fromkeys(request.ids):
                old = self._row(db, ship_id)
                before.append(MotionBefore(**{k: old[k] for k in MotionBefore.model_fields}))
                motion = request.motion.value
                new = {
                    "motion": motion,
                    "motion_by": "operator",
                    "speed_kn": _speed(db, old, motion),
                }
                self._write(db, old, new | {"review": Review.EDITED.value})
        self.shapefiles.look()
        self._changed()
        return before

    def take_back(self, before: list[MotionBefore]) -> None:
        """Undoes `correct`, also how the motion was known, so that AIS can correct it again."""
        with self.store.transaction() as db:
            images = set()
            for one in before:
                now_is = self._row(db, one.id)
                old = one.model_dump(mode="json", exclude={"id"})
                kept = json.loads(now_is["before_ais"] or "null")
                if one.motion_by == "ais":
                    if kept is None:  # the AIS file was removed meanwhile
                        old["motion_by"] = now_is["motion_by"]
                elif kept is not None:  # what comes back when the AIS file goes
                    kept |= {k: v for k, v in old.items() if k != "review"}
                    db.execute(
                        "UPDATE detection SET before_ais = ? WHERE id = ?",
                        (json.dumps(kept), one.id),
                    )
                self._write(db, now_is, old)
                images.add(now_is["image_id"])
            for image_id in images:  # an AIS file may have come meanwhile
                db.execute("UPDATE image SET match_due = 1 WHERE id = ?", (image_id,))
        self.shapefiles.look()
        self._changed()

    def draw(self, new: NewShip) -> Ship:
        """Adds a ship that the detector missed (REV-7, REV-8)."""
        ship_id = str(uuid.uuid4())
        values = _measure(new.line)
        with self.store.transaction() as db:
            if not db.execute("SELECT 1 FROM image WHERE id = ?", (new.image_id,)).fetchone():
                raise JobProblem("This image is no longer in the library.")
            db.execute(
                """INSERT INTO detection (id, image_id, source, lon, lat, length_m, heading_deg,
                                          motion, motion_by, review, zone)
                   VALUES (?, ?, 'manual', ?, ?, ?, ?, 'standing', 'no_search', 'accepted', ?)""",
                (ship_id, new.image_id, *values.values(), zone(values["lon"], values["lat"])),
            )
            db.execute(
                """INSERT INTO decision (detection_id, time_utc, field, new_value)
                   VALUES (?, ?, 'drawn', ?)""",
                (ship_id, now(), new.line.model_dump_json()),
            )
            ShapefileWriter.mark(db, new.image_id)
            answer = self._record(self._row(db, ship_id))
        self.shapefiles.look()
        self._changed()
        return answer

    def set_cutoff(self, image_id: str, cutoff: float) -> None:
        """Shows or hides detections by their score, without a new run (DET-7)."""
        with self.store.transaction() as db:
            db.execute("UPDATE job SET cutoff = ? WHERE image_id = ?", (cutoff, image_id))
            db.execute(
                """UPDATE detection SET filter_reason = iif(score <= ?, 'score', NULL)
                    WHERE image_id = ? AND source = 'auto'
                      AND (filter_reason IS NULL OR filter_reason = 'score')""",
                (cutoff, image_id),
            )
            if db.execute(
                "SELECT 1 FROM job WHERE image_id = ? AND state = 'done'", (image_id,)
            ).fetchone():
                ShapefileWriter.mark(db, image_id)
        self.shapefiles.look()
        self._changed()

    def wakes(self) -> dict[str, Any]:
        """The wakes of all ships that count, for the map (WAK-3)."""
        with self.store.transaction() as db:
            rows = db.execute(
                """SELECT line, wake.confidence, detection_id, d.image_id FROM wake
                     JOIN detection d ON d.id = detection_id
                    WHERE d.review <> 'declined' AND d.motion = 'moving'
                      AND (d.filter_reason IS NULL OR d.review <> 'unreviewed')"""
            ).fetchall()
        return {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "geometry": json.loads(row["line"]),
                    "properties": {
                        "ship": row["detection_id"],
                        "image": row["image_id"],
                        "confidence": row["confidence"],
                    },
                }
                for row in rows
            ],
        }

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
                """SELECT detection.*, job.cutoff FROM detection JOIN job ON job.id = job_id
                    WHERE source = 'auto' AND review = 'unreviewed'
                     AND coalesce(filter_reason, 'score') IN ('score', 'fixed_object')
                     AND lat BETWEEN ? AND ? AND lon BETWEEN ? AND ?""",
                (2 * south - lat, 2 * north - lat, 2 * west - lon, 2 * east - lon),
            ).fetchall()
            for one in near:
                reason = "score" if one["score"] <= one["cutoff"] else None
                if fixed_objects_at(db, one["lon"], one["lat"]):
                    reason = "fixed_object"
                if reason != one["filter_reason"]:
                    self._write(db, one, {"filter_reason": reason})
            answer = self._record(self._row(db, ship_id))
        self.shapefiles.look()
        self._changed()
        return answer


LONGEST_SHIP_M = 600


def _measure(line: Line) -> dict[str, float]:
    ends = (*line.stern, *line.bow)
    length = distance_m(*ends)
    if not 1 <= length <= LONGEST_SHIP_M:
        raise JobProblem("Draw the line along the ship, from its stern to its bow.")
    return {
        "lon": (ends[0] + ends[2]) / 2,
        "lat": (ends[1] + ends[3]) / 2,
        "length_m": round(length, 1),
        "heading_deg": round(bearing(*ends), 1) % 360,
    }


def _speed(db: sqlite3.Connection, ship: sqlite3.Row, motion: str) -> float | None:
    """A ship that stands has no speed. One that sails after all gets back the one it had."""
    if motion != Motion.MOVING.value:
        return None
    if ship["speed_kn"] is not None or ship["motion"] == motion:
        return ship["speed_kn"]
    last = db.execute(
        """SELECT old_value FROM decision WHERE detection_id = ? AND field = 'speed_kn'
            ORDER BY rowid DESC LIMIT 1""",
        (ship["id"],),
    ).fetchone()
    return float(last["old_value"]) if last and last["old_value"] else None
