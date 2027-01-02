"""What the reviewed targets of many images tell about an area (the Insights screen and its report).

The rules here are strict, because an image shows only one moment:

- Only targets that the operator kept count, and only where both radar and optical images looked.
- What was not seen is not zero. Every count is divided by how much ground was seen, how often.
- A pattern is named only if chance would hardly make it (`patterns.py`).
- Every kind of number is worked out a second time in another way (`Study._checks`). If the two
  differ, all that rests on it is left out, and the report says so.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import subprocess
import threading
import webbrowser
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path

import numpy as np
from numpy.typing import NDArray
from visint_contracts.api import AreaImages, Insights, Language, Report
from visint_worker.align import VIEWS

from . import pdf, report
from .jobs import JobProblem, _ring
from .moves import move_of
from .plugins import Plugins
from .processes import QUIET, WORKER
from .store import Store, own, safe_parts
from .study import Study

log = logging.getLogger(__name__)

Numbers = NDArray[np.float64]
Mask = NDArray[np.bool_]
Box = tuple[float, float, float, float]
SECONDS_TO_COMPARE = 1800

TARGETS = """
    SELECT d.*
      FROM detection d LEFT JOIN job j ON j.id = d.job_id
     WHERE d.image_id = ? AND d.review NOT IN ('declined', 'unreviewed')
       AND (d.source = 'manual' OR j.state = 'done')
     ORDER BY d.number
"""


@dataclass(frozen=True)
class Look:
    """One image, and the part of it that was searched for targets."""

    id: str
    name: str
    satellite: str
    time: datetime
    ring: list
    areas: list  # rings that the operator drew; the image counts only inside all of them
    hidden: list  # polygons, each a list of rings
    ascending: bool | None

    @property
    def radar(self) -> bool:
        return self.satellite == "S1"

    def seen(self, lon: Numbers, lat: Numbers) -> Mask:
        """Which places were searched and not under clouds."""
        found = within(lon, lat, self.ring)
        for area in self.areas:
            found &= within(lon, lat, area)
        for outer, *holes in self.hidden:
            under = within(lon, lat, outer)
            for hole in holes:
                under &= ~within(lon, lat, hole)
            found &= ~under
        return found

    def reach(self) -> Box:
        """The box around all that it can show."""
        box = _bounds(self.ring)
        for ring in self.areas:
            box = _overlap(box, _bounds(ring))
        return box


def within(lon: Numbers, lat: Numbers, ring: Sequence) -> Mask:
    """`inside` for many places at once."""
    odd = np.zeros(np.shape(lon), bool)
    points = np.asarray([p[:2] for p in ring], float)
    for (x1, y1), (x2, y2) in zip(points, np.roll(points, -1, axis=0), strict=True):
        if y1 != y2:
            cross = (y1 > lat) != (y2 > lat)
            odd ^= cross & (lon < x1 + (lat - y1) * (x2 - x1) / (y2 - y1))
    return odd


class InsightsMaker:
    def __init__(
        self,
        store: Store,
        folder: Path,
        area: Path,
        worker: Sequence[str] = WORKER,
        plugins: Plugins | None = None,
    ) -> None:
        self.store, self.folder, self.area = store, folder, area
        self.worker, self.plugins = tuple(worker), plugins
        self._compared = folder / "accuracy.json"
        self._lock = threading.Lock()
        self._last: tuple[tuple, Insights] | None = None
        self._failed = False  # the images could not be compared this time

    @property
    def where(self) -> str:
        """Where the targets of this library can be: at sea, on land, or anywhere."""
        return now.where if self.plugins and (now := self.plugins.now) else "anywhere"

    @property
    def motion(self) -> bool:
        """Whether targets can move. If not, nothing is said about lanes and speeds."""
        return bool(self.plugins and (now := self.plugins.now) and "motion" in now.features)

    @property
    def classes(self) -> dict[str, str]:
        now = self.plugins.now if self.plugins else None
        return {name: title.en for name, title in now.classes.items()} if now else {}

    # ---- which images ----

    def areas(self) -> list[AreaImages]:
        """Finished images, those that show the same place together, the largest group first."""
        return _areas(self._finished())

    def areas_by_group(self) -> list[AreaImages]:
        """The same for each of the operator's groups, the newest first, then for all together."""
        rows = self._finished()
        with self.store.transaction() as db:
            groups = [
                row["id"]
                for row in db.execute(
                    "SELECT id FROM image_group ORDER BY created_utc DESC, rowid DESC"
                )
            ]
        parts = [(one, [r for r in rows if r["group_id"] == one]) for one in [*groups, None]]
        parts = [(one, part) for one, part in parts if part]
        if all(one is None for one, _ in parts):
            return _areas(rows)
        found = [
            area.model_copy(update={"within": "group" if one else "none", "group_id": one})
            for one, part in parts
            for area in _areas(part)
        ]
        return found if len(parts) == 1 else [*found, *_areas(rows)]

    def _finished(self) -> list[sqlite3.Row]:
        with self.store.transaction() as db:
            return db.execute(
                """SELECT image.*, job.settings,
                          (SELECT count(*) FROM detection d WHERE d.image_id = image.id
                              AND d.review = 'unreviewed' AND d.filter_reason IS NULL) AS waiting
                     FROM image JOIN job ON job.image_id = image.id AND job.state = 'done'
                    ORDER BY time_utc"""
            ).fetchall()

    # ---- the work ----

    def make(self, image_ids: Sequence[str] | None = None, area: dict | None = None) -> Insights:
        """Everything about one area. Without `image_ids`: the largest group of images.

        Images that still have targets to review are left out and named in `left_out`. If no
        reviewed image remains, this is refused with a `JobProblem`.
        """
        if image_ids is None:
            groups = self.areas()
            if not groups:
                raise JobProblem("No image has been searched for targets yet.")
            image_ids = groups[0].image_ids
        ring = _ring(area) if area else None
        with self._lock:
            looks, targets, left_out, state = self._load(list(dict.fromkeys(image_ids)), ring)
            # Pictures that are made meanwhile show how well the images lie on each other.
            pictures = tuple(self._picture(look).is_file() for look in looks)
            key = (
                tuple(image_ids), json.dumps(area), state, pictures, self.where, self.motion
            )  # fmt: skip
            if self._last and self._last[0] == key:
                return self._last[1]
            if not looks:
                raise JobProblem("Review the targets of at least one of these images first.")
            self._failed = False
            made = Study(self, looks, targets, left_out).result()
            self._last = None if self._failed else (key, made)
            return made

    def facts(self, image_ids: Sequence[str] | None = None, area: dict | None = None) -> dict:
        """The same numbers as on the screen, small and ready for JSON, without the maps."""
        return self.make(image_ids, area).model_dump(
            mode="json", exclude={"grid": True, "shapes": True, "lanes": {"__all__": {"line"}}}
        )

    def report(
        self, image_ids: Sequence[str], area: dict | None = None, language: Language = "en"
    ) -> Report:
        """Writes the report of these images into a folder of its own."""
        found = self.make(image_ids, area)
        try:
            place, files = report.write(found, self.folder, self.area, datetime.now(), language)
        except OSError as error:
            raise JobProblem("The report could not be saved. Is the disk full?") from error
        return Report(folder=str(place), files=files)

    def open_report(self, name: str) -> None:
        """Shows a report in the browser, as a file of its own."""
        webbrowser.open(self._report(name).resolve().as_uri())

    def save_pdf(self, name: str, path: Path) -> None:
        """Saves a written report as a PDF where the operator chose."""
        made = pdf.make(self._report(name))
        if made is None:
            raise JobProblem(
                "Edge and Chrome could not make the PDF. Open the report, press Ctrl+P and choose "
                "to save it as a PDF."
            )
        try:
            path.write_bytes(made)
        except OSError as error:
            raise JobProblem(
                "The PDF could not be saved. If it is open in another program, close it there, or "
                "choose another name."
            ) from error

    def _report(self, name: str) -> Path:
        path = self.folder / name / "report.html"
        if safe_parts(name) != (name,) or not path.is_file():
            raise JobProblem("This report is not there any more.")
        return path

    def _load(self, image_ids: list[str], ring: list | None) -> tuple:
        looks, targets, left_out, state = [], [], [], []
        with self.store.transaction() as db:
            for image_id in image_ids:
                row = db.execute(
                    """SELECT image.*, job.settings, job.id AS job,
                              (SELECT count(*) FROM detection d WHERE d.image_id = image.id
                               AND d.review = 'unreviewed' AND d.filter_reason IS NULL) AS waiting
                         FROM image JOIN job ON job.image_id = image.id AND job.state = 'done'
                        WHERE image.id = ?""",
                    (image_id,),
                ).fetchone()
                if row is None:
                    raise JobProblem("One of these images has not been searched for targets yet.")
                if row["waiting"]:
                    left_out.append(row["id"])
                    continue
                look = _look(row)
                if ring:
                    look = replace(look, areas=[*look.areas, ring])
                looks.append(look)
                found = db.execute(TARGETS, (image_id,)).fetchall()
                targets.append(found)
                state.append((row["job"], row["waiting"], hash(tuple(tuple(s) for s in found))))
        order = sorted(range(len(looks)), key=lambda i: (looks[i].time, looks[i].id))
        return [looks[i] for i in order], [targets[i] for i in order], left_out, tuple(state)

    # ---- how well the images lie on each other ----

    def _picture(self, look: Look) -> Path:
        return own(self.folder.parent / "cache", look.id) / f"{VIEWS[look.satellite]}.tif"

    def compared(self, pairs: list[tuple[Look, Look]], middle: tuple[float, float]) -> dict:
        """Asks the worker for the pairs that were never compared. The answers are kept."""
        try:
            known = json.loads(self._compared.read_text("utf-8"))
        except (OSError, ValueError):
            known = {}
        wanted = []
        for a, b in pairs:
            key = f"{a.id} {b.id} {middle[0]:.1f} {middle[1]:.1f}"
            files = [self._picture(look) for look in (a, b)]
            if key in known or not all(file.is_file() for file in files):
                continue
            box = _overlap(_bounds(a.ring), _bounds(b.ring))
            box = _overlap(box, (middle[0] - 1, middle[1] - 1, middle[0] + 1, middle[1] + 1))
            wanted.append({"key": key, "first": str(files[0]), "second": str(files[1]), "box": box})
        if wanted:
            order = {"pairs": wanted, "middle": middle, "land": str(self.area / "land")}
            try:
                done = subprocess.run(  # noqa: S603
                    [*self.worker, "align"],
                    input=json.dumps(order),
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    timeout=SECONDS_TO_COMPARE,
                    check=True,
                    **QUIET,
                )
                known |= {answer["key"]: answer["shift"] for answer in json.loads(done.stdout)}
                self.folder.mkdir(parents=True, exist_ok=True)
                draft = self._compared.with_suffix(".new")
                draft.write_text(json.dumps(known), "utf-8")
                draft.replace(self._compared)
            except (subprocess.SubprocessError, ValueError) as error:
                self._failed = True
                log.warning("the images could not be compared: %s", getattr(error, "stderr", error))
        # The pictures were compared as their files say. Geo-registration may have moved them since.
        with self.store.transaction() as db:
            moves = {look.id: move_of(db, look.id) for pair in pairs for look in pair}
        answers = {}
        for a, b in pairs:
            shift = known.get(f"{a.id} {b.id} {middle[0]:.1f} {middle[1]:.1f}")
            if shift:
                (e1, n1), (e2, n2) = moves[a.id], moves[b.id]
                east, north = shift["east_m"] + e2 - e1, shift["north_m"] + n2 - n1
                shift = shift | {"east_m": east, "north_m": north}
            answers[a.id, b.id] = shift
        return answers


def _areas(rows: Sequence[sqlite3.Row]) -> list[AreaImages]:
    looks = [_look(row) for row in rows]
    found = []
    for here in _together(looks):
        found.append(
            AreaImages(
                image_ids=[looks[i].id for i in here],
                to_review={looks[i].id: rows[i]["waiting"] for i in here if rows[i]["waiting"]},
                radar=sum(looks[i].radar for i in here),
                optical=sum(not looks[i].radar for i in here),
            )
        )
    return sorted(found, key=lambda a: -len(a.image_ids))


def _look(row: sqlite3.Row) -> Look:
    hidden = json.loads(row["usable_area"])["outline"] if row["usable_area"] else None
    polygons = []
    if hidden:
        shapes = hidden["coordinates"]
        polygons = [shapes] if hidden["type"] == "Polygon" else shapes
    direction = row["orbit_direction"]
    area = json.loads(row["settings"])["area"]
    return Look(
        id=row["id"],
        name=row["name"],
        satellite=row["satellite"],
        time=datetime.fromisoformat(row["time_utc"]),
        ring=[p[:2] for p in json.loads(row["footprint"])["coordinates"][0]],
        areas=[area] if area else [],
        hidden=[p for p in polygons if p],
        ascending=None if direction is None else direction == "ASCENDING",
    )


def _bounds(ring: Sequence) -> Box:
    xs, ys = [p[0] for p in ring], [p[1] for p in ring]
    return min(xs), min(ys), max(xs), max(ys)


def _overlap(a: Box, b: Box) -> Box:
    return max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])


def _together(looks: list[Look]) -> list[list[int]]:
    """Groups of images that show the same place, also by way of others in the group.

    An image is compared with one of a group only until it is found to belong there, because the
    images of one place are many.
    """
    boxes = np.array([look.reach() for look in looks], float).reshape(-1, 4)
    groups: list[list[int]] = []
    for new, look in enumerate(looks):
        west, south, east, north = boxes[new]
        near = (
            (boxes[:, 0] < east) & (boxes[:, 2] > west) & (boxes[:, 1] < north)
            & (boxes[:, 3] > south)
        )  # fmt: skip
        mine, others = [new], []
        for group in groups:
            if any(near[old] and _share_ground(look, looks[old]) for old in reversed(group)):
                mine += group
            else:
                others.append(group)
        groups = [*others, sorted(mine)]
    return sorted(groups)


def _share_ground(a: Look, b: Look) -> bool:
    west, south, east, north = _overlap(a.reach(), b.reach())
    if west >= east or south >= north:
        return False
    steps = (np.arange(20) + 0.5) / 20
    lon, lat = np.meshgrid(west + steps * (east - west), south + steps * (north - south))
    clear_a, clear_b = replace(a, hidden=[]), replace(b, hidden=[])
    return bool((clear_a.seen(lon, lat) & clear_b.seen(lon, lat)).sum() >= 4)
