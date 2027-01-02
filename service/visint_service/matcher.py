"""Keeps the matches with AIS up to date in the database (AIS-10, AIS-11)."""

from __future__ import annotations

import json
import logging
import sqlite3
from collections import defaultdict
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path

from visint_contracts.api import AisCandidate, AisChoice
from visint_worker.area import inside
from visint_worker.land import LandMap
from visint_worker.radar import Radar

from .jobs import JobProblem, now
from .matching import (
    BRIDGED_S,
    STANDS_BELOW_KN,
    AisTarget,
    Answer,
    Around,
    Found,
    Report,
    match,
    targets_at_image,
    unreliable,
)
from .people import name_now
from .places import METRES_PER_DEGREE, distance_m
from .store import Store

log = logging.getLogger("visint")
SHORTEST_M = {"S1": 25, "S2": 15, "L8": 40, "L9": 40}  # that should be visible (proposed)
MARGIN = 0.3  # degrees around the image: a shifted target, or a false position beside it
INLAND_M = 500  # AIS places and the coastline are not exact
CANDIDATE_M = 5000
PUT_BACK = "shore_wave"  # what a reliable match overrules (FLT-7)
TIME = "%Y-%m-%dT%H:%M:%SZ"


class Matcher:
    def __init__(self, store: Store, area: Path, changed: Callable[[], None]) -> None:
        self.store, self.land, self._changed = store, area / "land", changed

    def match_due(self) -> None:
        """The shapefile writer calls this before it writes, so that the files hold the matches."""
        with self.store.transaction() as db:
            due = [r["id"] for r in db.execute("SELECT id FROM image WHERE match_due = 1")]
        news = False
        for image in due:
            try:
                with self.store.transaction() as db:
                    news |= self._match(db, image)
                    db.execute("UPDATE image SET match_due = 0 WHERE id = ?", (image,))
            except Exception:  # one bad image must not hold up its shapefile, or the others
                log.exception("matching %s", image)
                with self.store.transaction() as db:
                    db.execute("UPDATE image SET match_due = 0 WHERE id = ?", (image,))
        if news:
            self._changed()

    # ---- one image ----

    def _match(self, db: sqlite3.Connection, image_id: str) -> bool:
        """True if anything changed."""
        before = _state(db, image_id)
        _put_back(db, image_id)
        db.execute(
            """DELETE FROM ais_match WHERE made_by = 'automatic'
                AND detection_id IN (SELECT id FROM detection WHERE image_id = ?)""",
            (image_id,),
        )
        db.execute("DELETE FROM ais_target WHERE image_id = ?", (image_id,))
        db.execute("UPDATE detection SET ais_status = NULL WHERE image_id = ?", (image_id,))
        image = db.execute("SELECT * FROM image WHERE id = ?", (image_id,)).fetchone()
        if reports := _reports(db, image):
            self._compare(db, image, reports)
        if _state(db, image_id) == before:
            return False
        db.execute(
            "UPDATE image SET shapefile_due = shapefile_due + 1 WHERE id = ? AND shapefile_due >= 0"
            """ AND (EXISTS (SELECT 1 FROM job WHERE image_id = image.id AND state = 'done')
                     OR EXISTS (SELECT 1 FROM detection
                                 WHERE image_id = image.id AND source = 'manual'))""",
            (image_id,),
        )
        return True

    def _compare(
        self, db: sqlite3.Connection, image: sqlite3.Row, reports: dict[str, list[Report]]
    ) -> None:
        ring = json.loads(image["footprint"])["coordinates"][0]
        radar = None
        if image["satellite"] == "S1" and image["orbit_direction"]:
            radar = Radar.of(ring, image["orbit_direction"] == "ASCENDING")
        land = LandMap(self.land)
        try:
            targets, failures = targets_at_image(
                reports, radar, lambda lon, lat: land.describe(lon, lat, 0, INLAND_M) == "land"
            )
        finally:
            land.close()
        rows = db.execute(
            """SELECT d.*, m.made_by, p.mmsi FROM detection d
                 LEFT JOIN ais_match m ON m.detection_id = d.id
                 LEFT JOIN ais_position p ON p.id = m.position_id
                WHERE d.image_id = ? AND d.review <> 'declined'
                  AND (d.filter_reason IS NULL OR d.filter_reason = ?
                       OR d.review IN ('accepted', 'edited'))""",
            (image["id"], PUT_BACK),
        ).fetchall()
        found = [
            Found(
                row["id"],
                row["lon"],
                row["lat"],
                row["length_m"],
                row["heading_deg"],
                (row["mmsi"] or "") if row["made_by"] else None,
            )
            for row in rows
        ]
        answer = match(found, targets, failures)
        for row in rows:
            self._save(db, row, answer)
        self._save_targets(db, image, ring, targets, failures, answer)

    @staticmethod
    def _save(db: sqlite3.Connection, row: sqlite3.Row, answer: Answer) -> None:
        name = row["id"]
        db.execute("UPDATE detection SET ais_status = ? WHERE id = ?", (answer.status[name], name))
        if name not in answer.match:
            return
        target, apart = answer.match[name]
        if row["made_by"]:
            db.execute(
                "UPDATE ais_match SET distance_m = ? WHERE detection_id = ?",
                (round(apart, 1), name),
            )
        else:
            db.execute(
                "INSERT INTO ais_match VALUES (?, ?, ?, 'automatic')",
                (name, target.number, round(apart, 1)),
            )
        old = {k: row[k] for k in ("motion", "motion_by", "speed_kn", "filter_reason")}
        motion, by, speed = row["motion"], row["motion_by"], row["speed_kn"]
        if target.speed is not None and by != "operator":
            motion, by = "moving" if target.speed >= STANDS_BELOW_KN else "standing", "ais"
            speed = target.speed
        db.execute(
            """UPDATE detection SET motion = ?, motion_by = ?, speed_kn = ?, before_ais = ?,
                      filter_reason = nullif(filter_reason, ?) WHERE id = ?""",
            (motion, by, speed, json.dumps(old), PUT_BACK, name),
        )

    def _save_targets(
        self,
        db: sqlite3.Connection,
        image: sqlite3.Row,
        ring: list,
        targets: list[AisTarget],
        failures: list,
        answer: Answer,
    ) -> None:
        job = db.execute(
            "SELECT settings FROM job WHERE image_id = ? AND state = 'done'", (image["id"],)
        ).fetchone()
        looked_at = [ring]
        if job and (drawn := json.loads(job["settings"]).get("area")):
            looked_at.append(drawn)
        hidden = json.loads(image["usable_area"])["outline"] if image["usable_area"] else None
        clouds = [shape[0] for shape in _polygons(hidden)] if hidden else []
        some_length = any(target.length for target in targets)
        used = {target.mmsi for target, _ in answer.match.values()}
        trouble, all_targets = Around(failures), Around([(s.lon, s.lat) for s in targets])

        def state(target: AisTarget) -> str:
            if target.mmsi in used:
                return "matched"
            if target.rejected:
                return "rejected"
            if target.mmsi in answer.doubtful:
                return "ambiguous"
            visible = (target.length or 0) >= SHORTEST_M[image["satellite"]] or not some_length
            place = target.lon, target.lat
            expected = (
                job
                and visible
                and all(inside(*place, area) for area in looked_at)
                and not any(inside(*place, cloud) for cloud in clouds)
                and not unreliable(*place, trouble, all_targets)
            )
            return "missed" if expected else "unused"

        db.executemany(
            "INSERT INTO ais_target VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    image["id"],
                    target.mmsi,
                    target.number,
                    target.lon,
                    target.lat,
                    target.speed,
                    target.course,
                    target.length,
                    state(target),
                    target.rejected,
                )
                for target in targets
            ],
        )

    # ---- the operator's own matches ----

    def candidates(self, target_id: str) -> list[AisCandidate]:
        """AIS targets near a detection, the nearest first."""
        with self.store.transaction() as db:
            target = _target(db, target_id)
            rows = db.execute(
                "SELECT * FROM ais_target WHERE image_id = ? AND abs(lat - ?) < ?",
                (target["image_id"], target["lat"], CANDIDATE_M / METRES_PER_DEGREE),
            ).fetchall()
        near = [
            AisCandidate(
                mmsi=row["mmsi"],
                distance_m=round(distance_m(target["lon"], target["lat"], row["lon"], row["lat"])),
                length_m=row["length_m"],
                speed_kn=row["speed_kn"],
            )
            for row in rows
        ]
        near.sort(key=lambda one: one.distance_m)
        return [one for one in near if one.distance_m <= CANDIDATE_M][:20]

    def choose(self, target_id: str, choice: AisChoice) -> None:
        with self.store.transaction() as db:
            target = _target(db, target_id)
            old = db.execute(
                """SELECT p.mmsi FROM ais_match LEFT JOIN ais_position p ON p.id = position_id
                    WHERE detection_id = ?""",
                (target_id,),
            ).fetchone()
            db.execute("DELETE FROM ais_match WHERE detection_id = ?", (target_id,))
            if not choice.automatic:
                position = None
                if choice.mmsi is not None:
                    row = db.execute(
                        "SELECT position_id FROM ais_target WHERE image_id = ? AND mmsi = ?",
                        (target["image_id"], choice.mmsi),
                    ).fetchone()
                    if row is None:
                        raise JobProblem("This AIS target is not near the image any more.")
                    position = row["position_id"]
                    db.execute(  # one AIS target, one detection
                        """DELETE FROM ais_match WHERE position_id = ?
                           AND detection_id IN (SELECT id FROM detection WHERE image_id = ?)""",
                        (position, target["image_id"]),
                    )
                db.execute(
                    "INSERT INTO ais_match VALUES (?, ?, NULL, 'operator')", (target_id, position)
                )
            db.execute(
                """INSERT INTO decision (detection_id, time_utc, field, old_value, new_value,
                                         person)
                   VALUES (?, ?, 'ais', ?, ?, ?)""",
                (
                    target_id,
                    now(),
                    old["mmsi"] if old else None,
                    "automatic" if choice.automatic else choice.mmsi or "none",
                    name_now(),
                ),
            )
            self._match(db, target["image_id"])
        self._changed()


def _target(db: sqlite3.Connection, target_id: str) -> sqlite3.Row:
    row = db.execute("SELECT * FROM detection WHERE id = ?", (target_id,)).fetchone()
    if row is None:
        raise JobProblem("This target no longer exists.")
    return row


def _state(db: sqlite3.Connection, image_id: str) -> tuple[list, list]:
    """All that a matching can change."""
    targets = db.execute(
        """SELECT d.id, motion, motion_by, speed_kn, filter_reason, ais_status, position_id,
                  distance_m
             FROM detection d LEFT JOIN ais_match ON detection_id = d.id WHERE image_id = ?""",
        (image_id,),
    ).fetchall()
    ais = db.execute("SELECT * FROM ais_target WHERE image_id = ? ORDER BY mmsi", (image_id,))
    return [tuple(row) for row in targets], [tuple(row) for row in ais]


def _put_back(db: sqlite3.Connection, image_id: str) -> None:
    """Undoes what earlier matches replaced. What the operator set since then stays."""
    for row in db.execute(
        "SELECT * FROM detection WHERE image_id = ? AND before_ais IS NOT NULL", (image_id,)
    ).fetchall():
        old = json.loads(row["before_ais"])
        kept = row["motion_by"] != "ais"
        db.execute(
            """UPDATE detection SET motion = ?, motion_by = ?, speed_kn = ?, before_ais = NULL,
                      filter_reason = coalesce(filter_reason, ?) WHERE id = ?""",
            (
                row["motion"] if kept else old["motion"],
                row["motion_by"] if kept else old["motion_by"],
                None
                if kept and row["motion"] == "standing"
                else old.get("speed_kn", row["speed_kn"]),
                old["filter_reason"],
                row["id"],
            ),
        )


def _reports(db: sqlite3.Connection, image: sqlite3.Row) -> dict[str, list[Report]]:
    """All reports around the moment of the image, of the targets that were near it."""
    moment = datetime.fromisoformat(image["time_utc"])
    around = [(moment + timedelta(seconds=s)).strftime(TIME) for s in (-BRIDGED_S, BRIDGED_S + 60)]
    ring = json.loads(image["footprint"])["coordinates"][0]
    lons, lats = [p[0] for p in ring], [p[1] for p in ring]
    rows = db.execute(
        """WITH near AS MATERIALIZED (
               SELECT ais_position.* FROM ais_layer
                 JOIN ais_position ON layer_id = ais_layer.id AND time_utc BETWEEN ? AND ?
                WHERE positions IS NOT NULL)
           SELECT * FROM near WHERE mmsi IN (
               SELECT mmsi FROM near WHERE lon BETWEEN ? AND ? AND lat BETWEEN ? AND ?)""",
        (
            *around,
            min(lons) - MARGIN,
            max(lons) + MARGIN,
            min(lats) - MARGIN,
            max(lats) + MARGIN,
        ),
    )
    found: dict[str, dict[float, Report]] = defaultdict(dict)
    for row in rows:
        seconds = (datetime.fromisoformat(row["time_utc"]) - moment).total_seconds()
        found[row["mmsi"]][seconds] = Report(  # the same report in two layers counts once
            row["id"],
            seconds,
            row["lon"],
            row["lat"],
            row["speed_kn"],
            row["course_deg"],
            row["length_m"],
        )
    return {mmsi: list(reports.values()) for mmsi, reports in found.items()}


def _polygons(shape: dict) -> list:
    return [shape["coordinates"]] if shape["type"] == "Polygon" else shape["coordinates"]
