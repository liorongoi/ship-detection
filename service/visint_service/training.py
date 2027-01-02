"""Gathers the reviewed targets for an export as training data (OUT-9)."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path

from .jobs import JobProblem
from .processes import QUIET, WORKER
from .store import Store

TARGETS = """
    SELECT i.id AS image, i.path, i.sea_level, earlier.path AS earlier,
           r.east_m, r.north_m, d.id, d.source, d.lon, d.lat,
           d.length_m, d.width_m, d.heading_deg, d.target_type, d.motion, d.motion_by, d.score,
           iif(d.review = 'declined', 'not a target', 'target') AS label
      FROM detection d
      JOIN image i ON i.id = d.image_id
      LEFT JOIN job j ON j.id = d.job_id
      LEFT JOIN image earlier ON earlier.id = j.earlier_image_id
      LEFT JOIN registration r ON r.image_id = i.id
     WHERE d.review <> 'unreviewed'
     ORDER BY i.id, d.number
"""

LONGEST_S = 6 * 3600  # a library of hundreds of images takes long


def export(store: Store, target: Path, worker: Sequence[str] = WORKER) -> tuple[Path, int, int]:
    """The new folder, and how many targets are in it and were left out."""
    with store.transaction() as db:
        rows = [dict(row) for row in db.execute(TARGETS)]
    if not rows:
        raise JobProblem("There are no reviewed targets yet. Accept or decline some first.")
    images: dict[tuple, dict] = {}
    for row in rows:
        key = row.pop("image"), row.pop("path"), row.pop("earlier")
        move = row.pop("east_m") or 0, row.pop("north_m") or 0
        about = {"path": key[1], "earlier": key[2], "move": move}
        about["sea_level"] = bool(row.pop("sea_level"))
        images.setdefault(key, about | {"targets": []})["targets"].append(row)
    folder = target / f"target training data {datetime.now():%Y-%m-%d %H.%M.%S}"
    try:
        done = subprocess.run(  # noqa: S603
            [*worker, "training", str(folder)],
            input=json.dumps(list(images.values())),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            check=False,
            timeout=LONGEST_S,
            **QUIET,
        )
        saved, left_out = json.loads(done.stdout)
    except subprocess.TimeoutExpired as error:
        raise JobProblem(
            f"Saving took too long and was stopped. What was saved is in {folder.name}."
        ) from error
    except ValueError as error:
        raise JobProblem(
            "The targets could not be written. Check that the disk is not full, or choose another "
            "folder."
        ) from error
    return folder, saved, left_out
