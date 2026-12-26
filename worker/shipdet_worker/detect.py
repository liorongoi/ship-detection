"""Finds the ships in one open scene."""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, replace
from itertools import batched
from queue import SimpleQueue
from threading import Event

import numpy as np
import torch
from shipdet_contracts.detector import RawDetection, ShipDetection
from torch import Tensor

from .detectors import LandsatDetector, SkylightDetector
from .readers import DistantScene
from .scenes import Scene
from .tiling import Tile, merge_duplicates, plan_tiles

# Kept so that the operator can lower the cut-off later without a new run (DET-7).
LOWEST_SCORE = 0.05
NEIGHBOURS = 8  # tiles


@dataclass
class DetectionRun:
    ships: list[ShipDetection]
    tiles_total: int
    tiles_skipped: int
    batch_size: int
    seconds: float


def _load(scene: Scene | DistantScene, detector: SkylightDetector, tile: Tile) -> Tensor | None:
    """A prepared tile, or None if it has no data or cannot hold a ship (PER-11)."""
    seen = scene.look(tile)
    if not seen.any() or not detector.may_hold_ship(seen):
        return None
    return detector.prepare(scene.complete(tile, seen))


def _groups(
    scenes: Sequence[Scene | DistantScene],
    detector: SkylightDetector,
    tiles: list[Tile],
    size: int,
) -> Iterator[tuple[tuple[Tile, Tensor | None], ...]]:
    """Reads ahead while the model works, and gives the tiles in their order.

    One thread for each scene, because an open image may not be shared by threads. With
    several, each reads a run of neighbours, which share pieces of the file.
    """
    run = size if len(scenes) == 1 else max(size, NEIGHBOURS)
    idle: SimpleQueue[Scene | DistantScene] = SimpleQueue()
    for scene in scenes:
        idle.put(scene)
    ended = Event()

    def read(part: tuple[Tile, ...]) -> list[tuple[Tile, Tensor | None]]:
        scene = idle.get()
        try:
            return [(tile, _load(scene, detector, tile)) for tile in part if not ended.is_set()]
        finally:
            idle.put(scene)

    def in_order() -> Iterator[tuple[Tile, Tensor | None]]:
        waiting: deque[Future] = deque()
        for part in batched(tiles, run):
            waiting.append(reader.submit(read, part))
            if len(waiting) > len(scenes):
                yield from waiting.popleft().result()
        while waiting:
            yield from waiting.popleft().result()

    reader = ThreadPoolExecutor(max_workers=len(scenes))
    try:
        yield from batched(in_order(), size)
    finally:
        ended.set()  # a paused job does not wait for tiles that nobody needs
        reader.shutdown(cancel_futures=True)


def _predict(detector: SkylightDetector, tiles: Tensor) -> list[list[RawDetection]]:
    """Halves the group when the graphics card runs out of memory (PER-10)."""
    try:
        return detector.predict(tiles)
    except torch.OutOfMemoryError:
        if len(tiles) == 1:
            raise
    torch.cuda.empty_cache()
    half = len(tiles) // 2
    return _predict(detector, tiles[:half]) + _predict(detector, tiles[half:])


def _second_look(
    scene: Scene, detector: LandsatDetector, ships: list[RawDetection], cutoff: float
) -> list[RawDetection]:
    """Drops doubtful Landsat detections above the cut-off that the ship check refuses."""
    size = detector.crop_size
    doubtful = [s for s in ships if cutoff < s.score <= detector.sure_above]
    kept = [s for s in ships if s.score <= cutoff or s.score > detector.sure_above]
    for group in batched(doubtful, 32):
        crops = torch.stack(
            [
                detector.prepare(scene.read(Tile(int(s.x) - size // 2, int(s.y) - size // 2, size)))
                for s in group
            ]
        )
        chances = detector.check(crops)
        kept += [s for s, p in zip(group, chances, strict=True) if p >= detector.check_cutoff]
    return kept


@dataclass
class GroupResult:
    """What one group of tiles gave: ships in image pixels, before duplicates are joined."""

    tiles: int
    skipped: int
    ships: list[RawDetection]


def search(
    scene: Scene,
    detector: SkylightDetector,
    tiles: list[Tile],
    batch_size: int,
    helpers: Sequence[DistantScene] = (),
) -> Iterator[GroupResult]:
    """Runs the detector over the tiles, one group at a time. `helpers` read along with `scene`."""
    for group in _groups([scene, *helpers], detector, tiles, batch_size):
        full = [(tile, pixels) for tile, pixels in group if pixels is not None]
        ships: list[RawDetection] = []
        if full:
            results = _predict(detector, torch.stack([pixels for _, pixels in full]))
            for (tile, _), seen in zip(full, results, strict=True):
                ships += [_place(ship, tile) for ship in seen if ship.score > LOWEST_SCORE]
        yield GroupResult(len(group), len(group) - len(full), ships)


def finish(
    scene: Scene,
    detector: SkylightDetector,
    found: list[RawDetection],
    cutoff: float,
    keep_doubtful: bool = False,
) -> list[ShipDetection]:
    """Joins duplicates and keeps the ships above the cut-off, best score first.

    With `keep_doubtful` those below stay too, so that the cut-off can be lowered later.
    """
    ships = [s for s in merge_duplicates(found) if keep_doubtful or s.score > cutoff]
    if isinstance(detector, LandsatDetector):
        ships = _second_look(scene, detector, ships, cutoff)
    ships.sort(key=lambda s: (-s.score, s.x, s.y))
    return [on_map(scene, ship) for ship in ships]


def detect(
    scene: Scene,
    detector: SkylightDetector,
    batch_size: int = 2,
    cutoff: float | None = None,
    overlap: int | None = None,
    progress: Callable[[int, int], None] | None = None,
) -> DetectionRun:
    """Returns every ship above the cut-off, best score first."""
    about = detector.description
    cutoff = about.score_cutoff if cutoff is None else cutoff
    started = time.perf_counter()
    tiles = plan_tiles(
        scene.width, scene.height, about.tile_size, about.overlap if overlap is None else overlap
    )
    found: list[RawDetection] = []
    skipped = done = 0
    for result in search(scene, detector, tiles, batch_size):
        found += result.ships
        skipped += result.skipped
        done += result.tiles
        if progress:
            progress(done, len(tiles))
    return DetectionRun(
        ships=finish(scene, detector, found, cutoff),
        tiles_total=len(tiles),
        tiles_skipped=skipped,
        batch_size=batch_size,
        seconds=time.perf_counter() - started,
    )


def _place(ship: RawDetection, tile: Tile) -> RawDetection:
    """Moves a detection from tile pixels to image pixels."""
    shift = np.array([tile.column, tile.row, tile.column, tile.row], dtype=float)
    box = tuple((np.array(ship.box) + shift).tolist()) if ship.box else None
    return replace(ship, x=ship.x + tile.column, y=ship.y + tile.row, box=box)


def on_map(scene: Scene, ship: RawDetection) -> ShipDetection:
    lon, lat = scene.lonlat(ship.x, ship.y)
    return ShipDetection(ship.x, ship.y, lon, lat, ship.score, ship.box)
