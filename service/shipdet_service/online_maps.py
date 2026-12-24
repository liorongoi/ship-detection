"""Map backgrounds from the internet (MAP-2). They pass through the service, so that the
interface itself never contacts anything outside this computer."""

from __future__ import annotations

import urllib.error

from .internet import Internet
from .jobs import JobProblem

MAPS = {
    "satellite": (
        "https://tiles.maps.eox.at/wmts/1.0.0/s2cloudless-2020_3857/default/g/{z}/{y}/{x}.jpg",
        14,
    ),
    "streets": ("https://tile.openstreetmap.org/{z}/{x}/{y}.png", 19),
    "seamarks": ("https://tiles.openseamap.org/seamark/{z}/{x}/{y}.png", 18),
}
MOST_BYTES = 5 * 10**6
KINDS = {b"\x89PN": "image/png", b"\xff\xd8\xff": "image/jpeg"}


def tile(internet: Internet, name: str, z: int, x: int, y: int) -> tuple[bytes, str] | None:
    address, deepest = MAPS.get(name, ("", -1))
    if not (0 <= z <= deepest and 0 <= x < 2**z and 0 <= y < 2**z) or not internet.on:
        return None
    try:
        with internet.open(address.format(z=z, x=x, y=y)) as answer:
            content = answer.read(MOST_BYTES)
    except (urllib.error.URLError, OSError, JobProblem):
        return None  # the map's own background stays visible
    kind = KINDS.get(content[:3])
    return (content, kind) if kind else None
