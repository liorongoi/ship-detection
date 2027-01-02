"""What the modules for map and height services tell each other (GEO-2).

`sources.py` keeps the list, `map_services.py` reads what a service offers, `map_pieces.py` works
out what to ask it for, and `map_addresses.py` puts the addresses together. Only `sources.py` asks.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from pyproj import CRS

HALF = 20037508.342789244  # half of the map's width, in metres
MERCATOR = "EPSG:3857"
COPERNICUS = "https://copernicus-dem-90m.s3.amazonaws.com"


@dataclass(frozen=True)
class Kept:
    """One source as it is written down."""

    id: str
    purpose: str
    kind: str
    name: str
    address: str
    local: bool
    layer: str = ""
    user: str = ""
    password: str = ""  # sealed
    about: dict[str, Any] = field(default_factory=dict)  # what the kind needs for its requests
    credit: str = ""
    built_in: bool = False


@dataclass(frozen=True)
class Piece:
    """One request, and where its answer lies on the map: x and y of its left top corner."""

    url: str
    crs: str
    left: float
    top: float
    pixel_x: float
    pixel_y: float
    width: int
    height: int


@dataclass(frozen=True)
class Layer:
    name: str
    title: str
    about: dict[str, Any]


@dataclass(frozen=True)
class Offer:
    title: str
    layers: list[Layer]


def north_first(crs: str) -> bool:
    return CRS.from_user_input(crs).axis_info[0].direction.lower() in ("north", "south")


def unit_m(crs: str) -> float:
    found = CRS.from_user_input(crs)
    if found.is_geographic:
        return 2 * math.pi * 6378137.0 / 360
    return found.axis_info[0].unit_conversion_factor
