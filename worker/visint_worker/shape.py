"""How large a find is and which way it lies, from its box or outline."""

from __future__ import annotations

import math

from shapely.geometry import Polygon
from visint_contracts.detector import RawDetection

from .scenes import Scene
from .tiling import polygon


def measured(scene: Scene, find: RawDetection) -> dict:
    """What the plug-in measured itself, and for the rest what follows from the shape."""
    values = {
        "length": find.length_m,
        "width": find.width_m,
        "heading": find.heading,
        "speed": find.speed_kn,
        "kind": find.kind,
    }
    size = abs(scene.transform.a)
    if find.outline:
        shape = polygon(find.outline)
        long, wide = _sides(shape)
        values["length"] = values["length"] or long * size
        values["width"] = values["width"] or wide * size
        values["area"] = round(shape.area * size * size, 1)
        values["outline"] = {
            "type": "Polygon",
            "coordinates": [
                [[round(v, 7) for v in scene.lonlat(x, y)] for x, y in ring]
                for ring in find.outline
            ],
        }
    elif find.box:
        left, top, right, bottom = find.box
        wide, long = sorted((abs(right - left), abs(bottom - top)))
        values["length"] = values["length"] or long * size
        values["width"] = values["width"] or wide * size
    if find.moving is not None:
        values["motion"] = "moving" if find.moving else "standing"
    for name in ("length", "width", "heading", "speed"):
        if values[name] is not None:
            values[name] = round(values[name], 1)
    return {name: value for name, value in values.items() if value is not None}


def _sides(shape: Polygon) -> tuple[float, float]:
    """The long and the short side of the smallest box around it, turned as it lies."""
    corners = list(shape.minimum_rotated_rectangle.exterior.coords)
    a, b = (math.dist(corners[n], corners[n + 1]) for n in (0, 1))
    return max(a, b), min(a, b)
