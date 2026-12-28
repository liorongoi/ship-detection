"""Finds the targets in one open scene."""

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
from numpy.typing import NDArray
from rasterio.transform import Affine
from visint_contracts.detector import RawDetection, TargetDetection
from visint_contracts.plugin import Detector, Plugin

from .plugins import Piece, Runner
from .readers import DistantScene
from .scenes import Scene
from .tiling import Tile, merge_areas, merge_duplicates, plan_tiles

# Kept so that the operator can lower the cut-off later without a new run (DET-7).
LOWEST_SCORE = 0.05
NEIGHBOURS = 8  # tiles

Pixels = NDArray[np.float32]


@dataclass
class DetectionRun:
    targets: list[TargetDetection]
    tiles_total: int
    tiles_skipped: int
    batch_size: int
    seconds: float


def _load(scene: Scene | DistantScene, runner: Runner, tile: Tile) -> Pixels | None:
    """The pixels of a tile, or None if it has no data or cannot hold a target (PER-11)."""
    seen = scene.look(tile)
    if not seen.any() or not runner.worth(seen):
        return None
    pixels = scene.complete(tile, seen)
    if runner.detector.earlier_image and len(pixels) == len(seen):
        # Without an earlier image the algorithm gets an empty one, always as many bands.
        pixels = np.concatenate([seen, np.zeros_like(seen)])
    return pixels


def _groups(
    scenes: Sequence[Scene | DistantScene],
    runner: Runner,
    tiles: list[Tile],
    size: int,
) -> Iterator[tuple[tuple[Tile, Pixels | None], ...]]:
    """Reads ahead while the model works, and gives the tiles in their order.

    One thread for each scene, because an open image may not be shared by threads. With
    several, each reads a run of neighbours, which share pieces of the file.
    """
    run = size if len(scenes) == 1 else max(size, NEIGHBOURS)
    idle: SimpleQueue[Scene | DistantScene] = SimpleQueue()
    for scene in scenes:
        idle.put(scene)
    ended = Event()

    def read(part: tuple[Tile, ...]) -> list[tuple[Tile, Pixels | None]]:
        scene = idle.get()
        try:
            return [(tile, _load(scene, runner, tile)) for tile in part if not ended.is_set()]
        finally:
            idle.put(scene)

    def in_order() -> Iterator[tuple[Tile, Pixels | None]]:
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


def _find(runner: Runner, tiles: Sequence[Piece]) -> list[list[RawDetection]]:
    """Halves the group when the graphics card runs out of memory (PER-10)."""
    most = runner.at_once or len(tiles)
    if len(tiles) > most:
        return [found for part in batched(tiles, most) for found in runner.find(part)]
    try:
        return runner.find(tiles)
    except torch.OutOfMemoryError:
        if len(tiles) == 1:
            raise
    torch.cuda.empty_cache()
    half = len(tiles) // 2
    return _find(runner, tiles[:half]) + _find(runner, tiles[half:])


@dataclass
class GroupResult:
    """What one group of tiles gave: targets in image pixels, before duplicates are joined."""

    tiles: int
    skipped: int
    targets: list[RawDetection]


def search(
    scene: Scene,
    runner: Runner,
    tiles: list[Tile],
    batch_size: int,
    helpers: Sequence[DistantScene] = (),
) -> Iterator[GroupResult]:
    """Runs the algorithm over the tiles, one group at a time. `helpers` read along with `scene`."""
    for group in _groups([scene, *helpers], runner, tiles, batch_size):
        pieces = [
            Piece(
                pixels,
                tile,
                scene.transform * Affine.translation(tile.column, tile.row),
                scene.crs,
            )
            for tile, pixels in group
            if pixels is not None
        ]
        targets: list[RawDetection] = []
        if pieces:
            for piece, seen in zip(pieces, _find(runner, pieces), strict=True):
                targets += [
                    _place(target, piece.tile) for target in seen if target.score > LOWEST_SCORE
                ]
        yield GroupResult(len(group), len(group) - len(pieces), targets)


def join(plugin: Plugin, detector: Detector, found: list[RawDetection]) -> list[RawDetection]:
    """Makes one of what several tiles found of the same target."""
    if plugin.shape == "area":
        return merge_areas(found)
    return merge_duplicates(found, detector.same_within_px)


def finish(
    scene: Scene,
    runner: Runner,
    found: list[RawDetection],
    cutoff: float,
    keep_doubtful: bool = False,
) -> list[TargetDetection]:
    """Joins duplicates and keeps the targets above the cut-off, best score first.

    With `keep_doubtful` those below stay too, so that the cut-off can be lowered later.
    """
    joined = join(runner.plugin, runner.detector, found)
    targets = [s for s in joined if keep_doubtful or s.score > cutoff]
    return in_order(scene, runner.finish(scene, targets))


def in_order(scene: Scene, targets: list[RawDetection]) -> list[TargetDetection]:
    targets = sorted(targets, key=lambda s: (-s.score, s.x, s.y))
    return [TargetDetection(target, *scene.lonlat(target.x, target.y)) for target in targets]


def detect(
    scene: Scene,
    runner: Runner,
    batch_size: int = 2,
    cutoff: float | None = None,
    overlap: int | None = None,
    progress: Callable[[int, int], None] | None = None,
) -> DetectionRun:
    """Returns every target above the cut-off, best score first."""
    about = runner.detector
    cutoff = about.cutoff if cutoff is None else cutoff
    started = time.perf_counter()
    tiles = plan_tiles(
        scene.width, scene.height, about.tile_size, about.overlap if overlap is None else overlap
    )
    found: list[RawDetection] = []
    skipped = done = 0
    for result in search(scene, runner, tiles, batch_size):
        found += result.targets
        skipped += result.skipped
        done += result.tiles
        if progress:
            progress(done, len(tiles))
    return DetectionRun(
        targets=finish(scene, runner, found, cutoff),
        tiles_total=len(tiles),
        tiles_skipped=skipped,
        batch_size=batch_size,
        seconds=time.perf_counter() - started,
    )


def _place(target: RawDetection, tile: Tile) -> RawDetection:
    """Moves a detection from tile pixels to image pixels."""
    right, down = tile.column, tile.row
    box = outline = None
    if target.box:
        left, top, end, bottom = target.box
        box = (left + right, top + down, end + right, bottom + down)
    if target.outline:
        outline = tuple(tuple((x + right, y + down) for x, y in ring) for ring in target.outline)
    return replace(target, x=target.x + right, y=target.y + down, box=box, outline=outline)
