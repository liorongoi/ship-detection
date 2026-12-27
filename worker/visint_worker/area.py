"""The part of an image that the operator drew (JOB-2)."""

from __future__ import annotations

from collections.abc import Sequence

Point = tuple[float, float]


def inside(x: float, y: float, ring: Sequence[Point]) -> bool:
    """Whether a point lies in a polygon, by counting the edges to its right."""
    odd = False
    for (x1, y1), (x2, y2) in zip(ring, [*ring[1:], ring[0]], strict=True):
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            odd = not odd
    return odd


def touches(left: float, top: float, right: float, bottom: float, ring: Sequence[Point]) -> bool:
    """Whether a box and a polygon share any ground. Boxes on the border may count too."""
    if inside(left, top, ring) or any(left <= x <= right and top <= y <= bottom for x, y in ring):
        return True
    corners = [(left, top), (right, top), (right, bottom), (left, bottom)]
    sides = list(zip(corners, [*corners[1:], corners[0]], strict=True))
    edges = zip(ring, [*ring[1:], ring[0]], strict=True)
    return any(_cross(a, b, c, d) for a, b in edges for c, d in sides)


def _cross(a: Point, b: Point, c: Point, d: Point) -> bool:
    def side(p: Point, q: Point, r: Point) -> float:
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])

    return side(a, b, c) * side(a, b, d) <= 0 and side(c, d, a) * side(c, d, b) <= 0
