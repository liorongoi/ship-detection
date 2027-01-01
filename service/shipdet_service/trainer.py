"""The operator's own training of the detectors, and which version finds the ships (DET-9).

The worker does the training in a folder of its own, one at a time, while the job queue waits.
A finished version is only used after the operator chose it, and the published detector stays.
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import sqlite3
import subprocess
import threading
import uuid
from collections.abc import Callable, Sequence
from pathlib import Path

from shipdet_contracts.api import OwnDetector, OwnTraining, OwnVersion, Satellite, TrainingProgress
from shipdet_contracts.detector import DetectorDescription
from shipdet_worker.descriptions import DESCRIPTIONS, describe

from .jobs import InUse, JobManager, JobProblem, now
from .processes import QUIET, WORKER
from .store import Store, own

log = logging.getLogger("shipdet.trainer")
SHIPS_NEEDED, IMAGES_NEEDED = 100, 4
UNEXPECTED = (
    "The training stopped unexpectedly. Try again. If it happens twice, run the self-test in "
    "Settings."
)
# The part of the ships that is kept apart to compare the versions with, and its limits.
KEPT_APART, AT_LEAST, AT_MOST = 0.2, 0.1, 0.4
DOUBTFUL_ABOVE = 0.3  # score; most detections below are waves, which nobody has to review
FREE_BYTES = 18 * 10**9
IN_USE = "in-use.json"
APART = "kept-apart.json"  # the images that the versions of each detector are compared on
NOT_SHOWN = ("detector", "sha256")

REVIEWED = """
    SELECT i.id AS image, i.path, earlier.path AS earlier, d.lon, d.lat,
           CASE d.review WHEN 'unreviewed' THEN 'unknown' WHEN 'declined' THEN 'other'
                ELSE 'ship' END AS label
      FROM detection d
      JOIN image i ON i.id = d.image_id
      LEFT JOIN job j ON j.id = d.job_id
      LEFT JOIN image earlier ON earlier.id = j.earlier_image_id
     WHERE i.satellite IN (SELECT value FROM json_each(?))
       AND (d.review <> 'unreviewed' OR d.score > ?)
       AND EXISTS (SELECT 1 FROM detection r WHERE r.image_id = i.id AND r.review <> 'unreviewed')
     ORDER BY i.id, d.number
"""
COUNTS = """
    SELECT i.satellite, count(DISTINCT i.id) AS images, sum(d.review <> 'declined') AS ships,
           sum(d.review = 'declined') AS others
      FROM detection d JOIN image i ON i.id = d.image_id
     WHERE d.review <> 'unreviewed' GROUP BY i.satellite
"""


class Trainer:
    def __init__(
        self,
        store: Store,
        folder: Path,
        models: Path,
        jobs: JobManager,
        progressed: Callable[[], None],
        changed: Callable[[], None],
        worker: Sequence[str] = WORKER,
    ) -> None:
        self.store, self.folder, self.models, self.jobs = store, folder, models, jobs
        self._progressed, self._changed, self._worker = progressed, changed, worker
        self._lock = threading.Lock()
        self._process: subprocess.Popen | None = None
        self._progress: TrainingProgress | None = None
        self._stopped = False
        self._problem: str | None = None
        self._damaged: set[str] = set()  # versions that the log names already
        jobs.learned, jobs.learned_part = self.in_use, self.part
        for left in self._folders():  # the app ended while it trained
            if not (left / "about.json").is_file():
                shutil.rmtree(left, ignore_errors=True)

    def _folders(self) -> list[Path]:
        return [f for f in self.folder.glob("*") if re.fullmatch(r"[0-9a-f]{32}", f.name)]

    # ---- the versions ----

    def _versions(self, about: DetectorDescription) -> list[dict]:
        every = [
            version
            for folder in self._folders()
            if (folder / "about.json").is_file() and (version := self._version(folder))
        ]
        mine = [v for v in every if v["detector"] == f"{about.name} {about.version}"]
        return sorted(mine, key=lambda v: v["number"])

    def _version(self, folder: Path) -> dict | None:
        """Nothing for a damaged one, which must not hold up the jobs and the other versions."""
        try:
            version = json.loads((folder / "about.json").read_text("utf-8")) | {"id": folder.name}
            if not all(isinstance(version[name], str) for name in ("detector", "sha256")):
                raise ValueError("not a version")
            _shown(version, in_use=False)
        except (OSError, ValueError, KeyError, TypeError) as error:
            if folder.name not in self._damaged:
                self._damaged.add(folder.name)
                log.error("the trained version %s cannot be read: %s", folder.name, error)
            return None
        return version

    def _chosen(self) -> dict[str, str]:
        try:
            chosen = json.loads((self.folder / IN_USE).read_text("utf-8"))
        except (OSError, ValueError):
            return {}
        return chosen if isinstance(chosen, dict) else {}

    def in_use(self, satellite: str) -> InUse | None:
        """The version for new jobs. None: the published one."""
        about = describe(Satellite(satellite))
        chosen = self._chosen().get(about.name)
        for version in self._versions(about):
            if version["id"] == chosen:
                return InUse(chosen, _name(about, version["number"]), version["cutoff"])
        return None

    def part(self, number: str) -> dict:
        """What the worker needs to load a version (SEC-4)."""
        for about in DESCRIPTIONS:
            for version in self._versions(about):
                if version["id"] == number:
                    return {
                        "folder": str(own(self.folder, number)),
                        "file": "learned.safetensors",
                        "sha256": version["sha256"],
                        "version": _name(about, version["number"]),
                    }
        raise JobProblem(
            "The trained version of the detector for this run is not there any more. "
            "Stop the run and start it again."
        )

    def use(self, satellite: Satellite, number: str | None) -> None:
        """Counts for images that are processed from now on."""
        about = describe(satellite)
        if number and number not in {v["id"] for v in self._versions(about)}:
            raise JobProblem("This version is not there any more.")
        chosen = self._chosen() | {about.name: number}
        self.folder.mkdir(parents=True, exist_ok=True)
        new = self.folder / f"{IN_USE}.new"
        new.write_text(json.dumps(chosen), "utf-8")
        new.replace(self.folder / IN_USE)
        self._changed()

    @property
    def progress(self) -> TrainingProgress | None:
        return self._progress

    def state(self) -> OwnTraining:
        with self.store.transaction() as db:
            counts = {row["satellite"]: row for row in db.execute(COUNTS)}
        chosen, detectors = self._chosen(), []
        for about in DESCRIPTIONS:
            rows = [counts[s.value] for s in about.satellites if s.value in counts]
            ships, others, images = (
                sum(row[what] for row in rows) for what in ("ships", "others", "images")
            )
            detectors.append(
                OwnDetector(
                    satellite=about.satellites[0],
                    ships=ships,
                    others=others,
                    images=images,
                    missing=_missing(ships, images),
                    versions=[
                        _shown(version, in_use=version["id"] == chosen.get(about.name))
                        for version in self._versions(about)
                    ],
                )
            )
        return OwnTraining(detectors=detectors, problem=self._problem)

    # ---- the training ----

    def start(self, satellite: Satellite) -> None:
        about = describe(satellite)
        images = self._images(about)
        if shutil.disk_usage(self.folder.parent).free < FREE_BYTES:
            raise JobProblem("Training needs 18 GB of free disk space for a while. Free some.")
        with self._lock:
            if self._process:
                raise JobProblem("A training is already running.")
            self.jobs.hold()
            try:
                number = uuid.uuid4().hex
                folder = own(self.folder, number)
                folder.mkdir(parents=True)
                order = {"satellite": about.satellites[0], "models": str(self.models)}
                (folder / "order.json").write_text(json.dumps(order | {"images": images}), "utf-8")
                self._stopped, self._problem = False, None
                with (folder / "worker.log").open("wb") as errors:
                    self._process = subprocess.Popen(  # noqa: S603
                        [*self._worker, "learn", str(folder)],
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.PIPE,
                        stderr=errors,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        **QUIET,
                    )
            except BaseException:
                self.jobs.release()
                raise
            self._progress = TrainingProgress(satellite=about.satellites[0], stage="Starting")
        threading.Thread(target=self._follow, args=(about, folder), daemon=True).start()
        self._changed()

    def _images(self, about: DetectorDescription) -> list[dict]:
        with self.store.transaction() as db:
            rows = db.execute(REVIEWED, (json.dumps(about.satellites), DOUBTFUL_ABOVE)).fetchall()
        images = _by_image(rows)
        ships = sum(_ships(image) for image in images)
        reviewed = sum(any(s["label"] != "unknown" for s in image["ships"]) for image in images)
        if missing := _missing(ships, reviewed):
            raise JobProblem(missing)
        # The images of the last version are kept apart again, so that the versions can be compared.
        kept = self._kept_apart().get(about.name, [])
        for image in images:
            image["check"] = image["id"] in kept
        apart = sum(_ships(image) for image in images if image["check"])
        if apart > AT_MOST * ships:  # too little would be left to learn from
            for image in images:
                image["check"] = False
            apart = 0
        if apart < AT_LEAST * ships:  # the first time, or the library grew: others join them
            for image in images:
                mine = _ships(image)
                if (
                    not image["check"]
                    and apart < KEPT_APART * ships
                    and 0 < apart + mine <= AT_MOST * ships
                ):
                    image["check"] = True
                    apart += mine
        if apart < AT_LEAST * ships:
            raise JobProblem(
                "Most of the reviewed ships are in one image. Review ships in more images, so that "
                "some can be kept apart to check the result."
            )
        return images

    def _kept_apart(self) -> dict[str, list[str]]:
        """For each detector, the numbers of the images that its last version was checked on."""
        path = self.folder / APART
        if not path.is_file():
            return {}
        try:
            kept = json.loads(path.read_text("utf-8"))
            if not all(isinstance(images, list) for images in kept.values()):
                raise ValueError("not lists of images")
        except (OSError, ValueError, AttributeError) as error:
            log.error("the images that were kept apart are not known any more: %s", error)
            return {}
        return kept

    def stop(self) -> None:
        with self._lock:
            if self._process:
                self._stopped = True
                self._process.kill()

    def close(self) -> None:
        self.stop()

    def _follow(self, about: DetectorDescription, folder: Path) -> None:
        """Whatever happens here, the images that wait must go on."""
        try:
            self._listen(about, folder)
        except Exception:
            log.exception("the training was lost")
            self._process.kill()
            self._process.wait()
            self._problem = UNEXPECTED
        finally:
            if not (folder / "about.json").is_file():
                shutil.rmtree(folder, ignore_errors=True)
            with self._lock:
                self._process = self._progress = None
            self.jobs.release()
            self._changed()

    def _listen(self, about: DetectorDescription, folder: Path) -> None:
        problem = None
        for line in self._process.stdout or ():
            try:
                message = json.loads(line)
                if "stage" in message:
                    total = message.get("total")
                    self._progress = TrainingProgress(
                        satellite=about.satellites[0],
                        stage=message["stage"],
                        progress=message["done"] / total if total else None,
                    )
                    self._progressed()
                elif "problem" in message:
                    problem = str(message["problem"])
            except (ValueError, TypeError, KeyError, AttributeError):
                continue  # a library may print anything
        code = self._process.wait()
        self._process.stdout.close()
        try:
            if code == 0 and not self._stopped:
                self._keep(about, folder)
            elif not self._stopped:
                words = (folder / "worker.log").read_text("utf-8", "replace")[-4000:]
                log.error("the training ended with code %s\n%s", code, words)
                self._problem = problem or UNEXPECTED
        except (OSError, ValueError, KeyError):
            log.exception("the training could not be kept")
            self._problem = (
                "The trained version could not be saved. Check that the disk is not full."
            )

    def _keep(self, about: DetectorDescription, folder: Path) -> None:
        result = json.loads((folder / "result.json").read_text("utf-8"))
        number = max((v["number"] for v in self._versions(about)), default=0) + 1
        record = {
            "detector": f"{about.name} {about.version}",
            "number": number,
            "made_utc": now(),
            "sha256": result["sha256"],
            "cutoff": result["cutoff"],
            "ships": result["learned_ships"],
            "others": result["learned_others"],
            "lost_images": result["lost_images"],
            "checked": result["ships"],
            "before": result["before"],
            "after": result["after"],
        }
        order = json.loads((folder / "order.json").read_text("utf-8"))
        kept = {about.name: [image["id"] for image in order["images"] if image["check"]]}
        new = self.folder / f"{APART}.new"
        new.write_text(json.dumps(self._kept_apart() | kept), "utf-8")
        new.replace(self.folder / APART)
        # Holds the places of ships, which no version needs.
        (folder / "order.json").unlink()
        new = folder / "about.json.new"
        new.write_text(json.dumps(record), "utf-8")
        new.replace(folder / "about.json")


def _shown(version: dict, in_use: bool) -> OwnVersion:
    return OwnVersion(**{k: v for k, v in version.items() if k not in NOT_SHOWN}, in_use=in_use)


def _name(about: DetectorDescription, number: int) -> str:
    return f"{about.version}+own{number}"


def _missing(ships: int, images: int) -> str | None:
    """What has to be reviewed before a training makes sense."""
    if ships >= SHIPS_NEEDED and images >= IMAGES_NEEDED:
        return None
    return (
        f"Needs {SHIPS_NEEDED} reviewed ships in {IMAGES_NEEDED} images or more. "
        f"There are {ships} in {images}."
    )


def _by_image(rows: list[sqlite3.Row]) -> list[dict]:
    images: dict[str, dict] = {}
    for row in rows:
        image = images.setdefault(
            row["image"], {"id": row["image"], "path": row["path"], "earlier": None, "ships": []}
        )
        image["earlier"] = image["earlier"] or row["earlier"]  # a drawn ship has no job
        image["ships"].append({"lon": row["lon"], "lat": row["lat"], "label": row["label"]})
    return list(images.values())


def _ships(image: dict) -> int:
    return sum(ship["label"] == "ship" for ship in image["ships"])
