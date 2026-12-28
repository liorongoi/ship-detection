"""Cuts an image into overlapping tiles, and joins what was found in them again."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import replace
from typing import NamedTuple

from shapely import STRtree, unary_union
from shapely.geometry import Polygon
from visint_contracts.detector import Outline, RawDetection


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
    """Keeps the best-scoring detection of each target (DET-4).

    A detection is dropped if a better one, itself dropped or not, lies within
    `distance` pixels, so chains of close detections collapse into one. The result does not
    depend on the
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


def polygon(outline: Outline) -> Polygon:
    shape = Polygon(outline[0], outline[1:])
    return shape if shape.is_valid else shape.buffer(0)


def _outlines(shape) -> list[Outline]:
    """The rings of each separate piece, without pieces that are only a line or a point."""
    pieces = [p for p in getattr(shape, "geoms", [shape]) if p.geom_type == "Polygon" and p.area]
    return [
        tuple(tuple((x, y) for x, y, *_ in ring.coords) for ring in (p.exterior, *p.interiors))
        for p in pieces
    ]


def merge_areas(found: Sequence[RawDetection]) -> list[RawDetection]:
    """Joins areas of one kind that touch, so that the edge of a tile does not cut one in two.

    The whole has the best score of its parts. The result does not depend on their order.
    """
    joined = []
    for kind in sorted({d.kind or "" for d in found}):
        parts = sorted(
            (d for d in found if (d.kind or "") == kind and d.outline),
            key=lambda d: (-d.score, d.x, d.y, d.outline),
        )
        shapes = [polygon(d.outline) for d in parts]
        group = list(range(len(parts)))

        def first(n: int, group: list[int] = group) -> int:
            while group[n] != n:
                group[n] = n = group[group[n]]
            return n

        if shapes:
            for a, b in STRtree(shapes).query(shapes, predicate="intersects").T.tolist():
                low, high = sorted((first(a), first(b)))
                group[high] = low
        members: dict[int, list[int]] = {}
        for n in range(len(parts)):
            members.setdefault(first(n), []).append(n)
        for best, all_of_it in members.items():
            if len(all_of_it) == 1:
                joined.append(parts[best])
                continue
            for outline in _outlines(unary_union([shapes[n] for n in all_of_it])):
                joined.append(around(parts[best], outline))
    return joined


def around(find: RawDetection, outline: Outline) -> RawDetection:
    """The find with this outline. Its place is a point that is surely inside."""
    shape = polygon(outline)
    middle = shape.representative_point()
    return replace(find, x=middle.x, y=middle.y, box=shape.bounds, outline=outline)
