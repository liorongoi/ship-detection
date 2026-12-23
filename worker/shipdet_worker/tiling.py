"""Cuts an image into overlapping tiles, and joins their detections again."""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import NamedTuple

from shipdet_contracts.detector import RawDetection


class Tile(NamedTuple):
    column: int
    row: int
    size: int


def _starts(length: int, size: int, overlap: int) -> list[int]:
    """Start positions along one side. The last tile is moved back to end at the edge."""
    if length <= size:
        return [0]
    return [*range(0, length - size, size - overlap), length - size]


def plan_tiles(width: int, height: int, size: int, overlap: int) -> list[Tile]:
    if not 0 <= overlap < size:
        raise ValueError("overlap must be smaller than the tile")
    return [
        Tile(column, row, size)
        for row in _starts(height, size, overlap)
        for column in _starts(width, size, overlap)
    ]


def merge_duplicates(
    detections: Sequence[RawDetection], distance: float = 10.0
) -> list[RawDetection]:
    """Keeps the best-scoring detection of each ship (DET-4).

    A detection is dropped if a better one, itself dropped or not, lies within
    `distance` pixels. The published pipeline uses the same rule, so chains of
    close detections collapse in the same way. The result does not depend on the
    order of the input, so an interrupted job gives the same list (JOB-5).
    """
    ranked = sorted(detections, key=lambda d: (-d.score, d.x, d.y))
    cells: dict[tuple[int, int], list[RawDetection]] = {}
    kept = []
    for d in ranked:
        cx, cy = math.floor(d.x / distance), math.floor(d.y / distance)
        better = (
            other
            for i in range(cx - 1, cx + 2)
            for j in range(cy - 1, cy + 2)
            for other in cells.get((i, j), ())
        )
        if not any(math.hypot(d.x - o.x, d.y - o.y) <= distance for o in better):
            kept.append(d)
        cells.setdefault((cx, cy), []).append(d)
    return kept
