"""Decides what lies where a detection is: land, a known fixed object, or sea."""

from __future__ import annotations

import json
import math
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from visint_worker.land import METRES_PER_DEGREE, LandMap

# Distance within which a detection is taken for the fixed object itself, as in the
# published pipeline.
FIXED_OBJECT_M = 100

# Test zones, in the order they are tried: name, west, south, east, north.
ZONES = (
    ("Panama Canal", -81.0, 7.0, -78.0, 10.8),
    ("Hormuz and Oman Gulf", 55.8, 22.3, 61.5, 27.4),
    ("Persian Gulf", 47.4, 23.6, 55.8, 30.6),
    ("Red Sea and Aden", 34.8, 11.5, 43.5, 28.2),
    ("Red Sea and Aden", 32.4, 21.0, 34.8, 29.6),
    ("Red Sea and Aden", 42.0, 10.3, 51.3, 16.0),
    ("Eastern Mediterranean", 22.0, 29.8, 36.5, 37.0),
    ("Coastal Arabian Sea", 51.0, 10.0, 75.0, 26.0),
)


def zone(lon: float, lat: float) -> str:
    for name, west, south, east, north in ZONES:
        if west <= lon <= east and south <= lat <= north:
            return name
    return "Other"


def distance_m(lon1: float, lat1: float, lon2: float, lat2: float) -> float:
    """Good to better than 1% over the few hundred metres used here."""
    across = (lon1 - lon2) * math.cos(math.radians((lat1 + lat2) / 2))
    return math.hypot(across, lat1 - lat2) * METRES_PER_DEGREE


def bearing(lon1: float, lat1: float, lon2: float, lat2: float) -> float:
    """Degrees clockwise from north, for the short lines used here."""
    across = (lon2 - lon1) * math.cos(math.radians((lat1 + lat2) / 2))
    return math.degrees(math.atan2(across, lat2 - lat1)) % 360


def box(lon: float, lat: float) -> tuple[float, float, float, float]:
    """South, north, west and east of all that is within reach of a fixed object."""
    high = FIXED_OBJECT_M / METRES_PER_DEGREE
    wide = high / max(0.05, math.cos(math.radians(lat)))
    return lat - high, lat + high, lon - wide, lon + wide


def fixed_objects_at(db: sqlite3.Connection, lon: float, lat: float) -> list[int]:
    rows = db.execute(
        """SELECT id, lon, lat FROM fixed_object
           WHERE removed = 0 AND lat BETWEEN ? AND ? AND lon BETWEEN ? AND ?""",
        box(lon, lat),
    )
    return [r["id"] for r in rows if distance_m(lon, lat, r["lon"], r["lat"]) <= FIXED_OBJECT_M]


def judge(
    db: sqlite3.Connection, land: LandMap, lon: float, lat: float, where: str = "sea"
) -> tuple[str | None, list[str]]:
    """Why a detection must be removed, if it must, and what to warn about (FLT-1, FLT-2).

    `where` is what the algorithm says: its targets are at sea, on land, or anywhere.
    """
    flags: list[str] = []
    if where != "anywhere":
        place = land.describe(lon, lat)
        flags = {"near_shore": ["near_shore"], "unknown": ["no_coastline"]}.get(place, [])
        # Near the shore counts for neither, because the coastline is not that exact.
        if (where, place) in (("sea", "land"), ("land", "sea")):
            return "land" if place == "land" else "water", []
    if fixed_objects_at(db, lon, lat):
        return "fixed_object", flags
    return None, flags


def load_fixed_objects(db: sqlite3.Connection, package: Path) -> None:
    """Takes over a new package of fixed objects, and keeps what the operator changed."""
    if not package.is_file():
        return
    content = json.loads(package.read_text("utf-8"))
    source = content["name"]
    if db.execute("SELECT 1 FROM fixed_object WHERE source = ? LIMIT 1", (source,)).fetchone():
        return
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    taken_off = db.execute(
        "SELECT lon, lat FROM fixed_object WHERE source <> 'operator' AND removed = 1"
    ).fetchall()
    db.execute("DELETE FROM fixed_object WHERE source <> 'operator'")
    db.executemany(
        "INSERT INTO fixed_object (lon, lat, kind, source, added_utc) VALUES (?, ?, ?, ?, ?)",
        ((lon, lat, kind, source, now) for lon, lat, kind in content["objects"]),
    )
    for row in taken_off:
        db.execute(
            """UPDATE fixed_object SET removed = 1
               WHERE source = ? AND abs(lat - ?) < 0.0003 AND abs(lon - ?) < 0.0003""",
            (source, row["lat"], row["lon"]),
        )
