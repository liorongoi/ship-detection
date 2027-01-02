"""How far each image lies from where its files say, and what was found in it with it (GEO-4)."""

from __future__ import annotations

import json
import math
import sqlite3
from typing import Any

from visint_contracts.api import Registration
from visint_worker.land import METRES_PER_DEGREE

from .image_use import ACTIVE
from .shapefiles import ShapefileWriter

Move = tuple[float, float]  # metres to the east and to the north


def move_of(db: sqlite3.Connection, image_id: str) -> Move:
    """How far the image lies from where its files say."""
    row = db.execute(
        "SELECT east_m, north_m FROM registration WHERE image_id = ?", (image_id,)
    ).fetchone()
    return (row["east_m"], row["north_m"]) if row else (0.0, 0.0)


def shown(db: sqlite3.Connection, image_id: str) -> Registration | None:
    row = db.execute("SELECT * FROM registration WHERE image_id = ?", (image_id,)).fetchone()
    if row is None:
        return None
    result = json.loads(row["result"]) if row["result"] else {}
    active = row["state"] in ACTIVE
    east, north = row["east_m"], row["north_m"]
    done = row["state"] == "done"
    moved = math.hypot(east, north)
    return Registration(
        state=row["state"],
        reference=row["reference"],
        heights=row["heights"],
        moved_m=round(moved, 1) if done else None,
        bearing_deg=round(math.degrees(math.atan2(east, north)) % 360) if done else None,
        before_m=None if active else result.get("before_m"),
        check_m=None if active else result.get("check_m"),
        places=result.get("places", 0),
        target_m=json.loads(row["options"])["target_m"],
        note=row["note"],
        pictures=0 if active else result.get("pictures", 0),
        applied=bool(east or north),
    )


def searched_before(db: sqlite3.Connection, image_id: str) -> bool:
    return bool(
        db.execute(
            "SELECT 1 FROM job WHERE image_id = ? AND state = 'done'", (image_id,)
        ).fetchone()
    )


def on_earth(lon: float, lat: float) -> Move:
    """The same place with a longitude from -180 to 180, also after a step over the date line."""
    return lon if -180 <= lon <= 180 else (lon + 180) % 360 - 180, lat


def move(db: sqlite3.Connection, image_id: str, to: Move) -> None:
    """Moves an image, and with it all that was found in it, in the same transaction."""
    old = move_of(db, image_id)
    east, north = to[0] - old[0], to[1] - old[1]
    db.execute(
        "UPDATE registration SET east_m = ?, north_m = ? WHERE image_id = ?", (*to, image_id)
    )
    if not east and not north:
        return

    def moved(lon: float, lat: float) -> Move:
        wide = METRES_PER_DEGREE * max(0.05, math.cos(math.radians(lat)))
        return lon + east / wide, lat + north / METRES_PER_DEGREE

    def shape(text: str | None) -> str | None:
        if not text:
            return text
        whole = json.loads(text)

        def walk(part: Any) -> Any:
            if part and isinstance(part[0], int | float):
                return [round(v, 7) for v in moved(part[0], part[1])]
            return [walk(p) for p in part]

        inner = whole["outline"] if "outline" in whole else whole
        inner["coordinates"] = walk(inner["coordinates"])
        return json.dumps(whole)

    image = db.execute(
        "SELECT footprint, usable_area FROM image WHERE id = ?", (image_id,)
    ).fetchone()
    db.execute(
        "UPDATE image SET footprint = ?, usable_area = ? WHERE id = ?",
        (shape(image["footprint"]), shape(image["usable_area"]), image_id),
    )
    found = db.execute(
        "SELECT id, lon, lat, outline FROM detection WHERE image_id = ?", (image_id,)
    ).fetchall()
    db.executemany(
        "UPDATE detection SET lon = ?, lat = ?, outline = ? WHERE id = ?",
        [(*on_earth(*moved(r["lon"], r["lat"])), shape(r["outline"]), r["id"]) for r in found],
    )
    lines = db.execute("SELECT id, line FROM wake WHERE image_id = ?", (image_id,)).fetchall()
    db.executemany(
        "UPDATE wake SET line = ? WHERE id = ?", [(shape(r["line"]), r["id"]) for r in lines]
    )
    # A search that found nothing has a shapefile as well, and matches of AIS depend on the place.
    if found or searched_before(db, image_id):
        ShapefileWriter.mark(db, image_id)
