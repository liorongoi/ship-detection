"""Finds the ships in one open scene."""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, replace
from itertools import batched

import numpy as np
import torch
from shipdet_contracts.detector import RawDetection, ShipDetection
from torch import Tensor

from .detectors import LandsatDetector, SkylightDetector
from .scenes import Scene
from .tiling import Tile, merge_duplicates, plan_tiles

# Kept so that the operator can lower the cut-off later without a new run (DET-7).
LOWEST_SCORE = 0.05


@dataclass
class DetectionRun:
    ships: list[ShipDetection]
    tiles_total: int
    tiles_skipped: int
    batch_size: int
    seconds: float


def _load(scene: Scene, detector: SkylightDetector, tile: Tile) -> Tensor | None:
    """A prepared tile, or None if it has no data or cannot hold a ship (PER-11)."""
    seen = scene.look(tile)
    if not seen.any() or not detector.may_hold_ship(seen):
        return None
    return detector.prepare(scene.complete(tile, seen))


@dataclass
class Group:
    """Tiles that go through the model together."""

    size: int
    tiles: list[Tile]  # without those that were skipped
    pixels: Tensor | None
    maps: tuple[Tensor, ...] | None


def _groups(
    scene: Scene, detector: SkylightDetector, tiles: list[Tile], size: int
) -> Iterator[Group]:
    """Prepares one group ahead while the model works on the current one.

    A single preparing thread, because an open image may not be shared by threads.
    """

    def prepare(group: tuple[Tile, ...]) -> Group:
        loaded = [(tile, _load(scene, detector, tile)) for tile in group]
        full = [(tile, pixels) for tile, pixels in loaded if pixels is not None]
        if not full:
            return Group(len(group), [], None, None)
        pixels = torch.stack([pixels for _, pixels in full])
        return Group(len(group), [tile for tile, _ in full], pixels, detector.work_ahead(pixels))

    with ThreadPoolExecutor(max_workers=1) as worker:
        waiting: Future[Group] | None = None
        for group in batched(tiles, size):
            upcoming = worker.submit(prepare, group)
            if waiting is not None:
                yield waiting.result()
            waiting = upcoming
        if waiting is not None:
            yield waiting.result()


def _predict(
    detector: SkylightDetector, tiles: Tensor, maps: tuple[Tensor, ...] | None = None
) -> list[list[RawDetection]]:
    """Halves the group when the graphics card runs out of memory (PER-10)."""
    try:
        return detector.predict(tiles, maps)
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
    for group in _groups(scene, detector, tiles, batch_size):
        skipped += group.size - len(group.tiles)
        if group.pixels is not None:
            results = _predict(detector, group.pixels, group.maps)
            for tile, ships in zip(group.tiles, results, strict=True):
                found += [_place(ship, tile) for ship in ships if ship.score > LOWEST_SCORE]
        done += group.size
        if progress:
            progress(done, len(tiles))
    ships = [s for s in merge_duplicates(found) if s.score > cutoff]
    if isinstance(detector, LandsatDetector):
        ships = _second_look(scene, detector, ships, cutoff)
    ships.sort(key=lambda s: (-s.score, s.x, s.y))
    return DetectionRun(
        ships=[_on_map(scene, ship) for ship in ships],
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


def _on_map(scene: Scene, ship: RawDetection) -> ShipDetection:
    lon, lat = scene.lonlat(ship.x, ship.y)
    return ShipDetection(ship.x, ship.y, lon, lat, ship.score, ship.box)
