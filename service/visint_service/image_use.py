"""What an image is in use for. A search and a geo-registration never touch one image together."""

from __future__ import annotations

import sqlite3

from .problems import JobProblem

UNFINISHED = ("queued", "running", "paused")  # of a run
ACTIVE = ("waiting", "running")  # of a geo-registration


def searched(db: sqlite3.Connection, image_id: str) -> bool:
    return bool(
        db.execute(
            "SELECT 1 FROM job WHERE image_id = ? AND state IN (?, ?, ?)", (image_id, *UNFINISHED)
        ).fetchone()
    )


def registered(db: sqlite3.Connection, image_id: str) -> bool:
    return bool(
        db.execute(
            "SELECT 1 FROM registration WHERE image_id = ? AND state IN (?, ?)", (image_id, *ACTIVE)
        ).fetchone()
    )


def refuse_searched(db: sqlite3.Connection, image_id: str) -> None:
    if searched(db, image_id):
        raise JobProblem("This image is being processed. Stop the run first.")


def refuse_registered(db: sqlite3.Connection, image_id: str) -> None:
    if registered(db, image_id):
        raise JobProblem("This image is being geo-registered. Wait until it is done, or stop it.")
