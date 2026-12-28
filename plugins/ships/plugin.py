"""Ship detection: the published Skylight networks, and what the app learned to check after them.

`docs/models.md` tells where the models and the numbers come from.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from itertools import batched
from pathlib import Path

import torch
from shipfinder import learn as training
from shipfinder.attributes import describe_ships
from shipfinder.detectors import LandsatDetector, load_detector
from shipfinder.sea import sea_flags
from shipfinder.surf import SEEN_ABOVE, looks_like_wave
from visint_contracts.detector import RawDetection
from visint_worker.land import LandMap
from visint_worker.plugins import Check, Piece, Setup
from visint_worker.scenes import Scene
from visint_worker.tiling import Tile

MODELS = "models"
FILE_BLOCK = 1024  # pixels
DESCRIBED_ABOVE = 0.3  # score; the many doubtful ones below are hidden, and would cost minutes


class Ships:
    def __init__(self, setup: Setup) -> None:
        self.models, self.device, self.cutoff = setup.folder / MODELS, setup.device, setup.cutoff
        self.detector = load_detector(
            setup.satellite,
            self.models,
            setup.device,
            setup.threads,
            allow_graphics=setup.allow_graphics,
            learned=setup.learned,
        )

    @property
    def ran_on(self) -> str:
        if self.device.type == "cuda":
            return torch.cuda.get_device_name(self.device)
        fast = self.detector.fast
        return "Intel graphics" if fast is not None and fast.on_graphics else "Processor"

    def worth(self, pixels) -> bool:
        return self.detector.may_hold_ship(pixels)

    def find(self, tiles: Sequence[Piece]) -> list[list[RawDetection]]:
        return self.detector.predict(
            torch.stack([self.detector.prepare(piece.pixels) for piece in tiles])
        )

    def finish(self, scene: Scene, found: list[RawDetection]) -> list[RawDetection]:
        """Drops doubtful Landsat detections above the cut-off that the ship check refuses."""
        detector = self.detector
        if not isinstance(detector, LandsatDetector):
            return found
        size = detector.crop_size
        doubtful = [s for s in found if self.cutoff < s.score <= detector.sure_above]
        kept = [s for s in found if s.score <= self.cutoff or s.score > detector.sure_above]
        for group in batched(doubtful, 32):
            corners = [(int(s.x) - size // 2, int(s.y) - size // 2) for s in group]
            crops = [detector.prepare(scene.read(Tile(*corner, size))) for corner in corners]
            chances = detector.check(torch.stack(crops))
            kept += [s for s, p in zip(group, chances, strict=True) if p >= detector.check_cutoff]
        return kept

    def check(self, job: Check, found: list[dict]) -> bool:
        """Marks breaking waves and doubtful water, then measures the ships and their wakes."""
        land = LandMap(job.land) if job.land else None
        try:
            if land:
                _mark_waves(job, land, found)
            _warn(job, found)
            return self._measure(job, land, found)
        finally:
            if land:
                land.close()

    def _measure(self, job: Check, land: LandMap | None, found: list[dict]) -> bool:
        """Adds length, course and movement. False if the job was paused before the end."""
        worth = _in_file_order(ship for ship in found if ship["score"] >= DESCRIBED_ABOVE)
        places = [(ship["column"], ship["row"]) for ship in worth]
        done = 0
        for records in describe_ships(
            job.scene, job.product, self.models, self.device, places, land
        ):
            for ship, record in zip(worth[done:], records, strict=False):
                flags = ship.get("flags", []) + record.get("flags", [])
                ship |= record | ({"flags": flags} if flags else {})
            done += len(records)
            job.say({"stage": f"Measuring targets, {done} of {len(worth)}"})
            if job.paused() and done < len(worth):
                return False
        return True


def _mark_waves(job: Check, land: LandMap, found: list[dict]) -> None:
    """Gives breaking waves near the shore their reason (FLT-7)."""
    for ship in found:
        if "reason" not in ship and ship["score"] >= SEEN_ABOVE:
            if looks_like_wave(job.scene, land, ship["column"], ship["row"], ship["score"]):
                ship["reason"] = "shore_wave"


def _warn(job: Check, found: list[dict]) -> None:
    """Flags ships in glint, dust or radar interference (FLT-3)."""
    ascending = job.product.orbit_direction and job.product.orbit_direction == "ASCENDING"
    for ship in _in_file_order(ship for ship in found if ship["score"] >= DESCRIBED_ABOVE):
        if flags := sea_flags(job.scene, ship["column"], ship["row"], ascending):
            ship["flags"] = ship.get("flags", []) + flags


def _in_file_order(ships: Iterable[dict]) -> list[dict]:
    """Neighbours together, so that each piece of the file is unpacked only once."""
    return sorted(ships, key=lambda s: (s["row"] // FILE_BLOCK, s["column"] // FILE_BLOCK))


def load(setup: Setup) -> Ships:
    return Ships(setup)


def learn(folder: Path, order: dict, say: Callable[[dict], None]) -> dict:
    """Trains one of the detectors further on reviewed ships (DET-9)."""
    return training.run(folder, order, Path(__file__).parent / MODELS, say)
