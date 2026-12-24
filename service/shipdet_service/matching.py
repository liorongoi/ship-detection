"""Compares the ships in an image with AIS (AIS-5 to AIS-11).

Everything here works on the reports of one or two hours around an image. The steps are:
leave out false positions, work out where each AIS ship was at the moment of the image,
allow for the shift of moving ships in radar images, and join what fits together.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from itertools import pairwise

from .places import METRES_PER_DEGREE, bearing, distance_m

KNOT = 0.514444  # metres in a second

# ---- false positions (AIS-5). All proposed values. ----
FASTEST_KN = 60
JUMP_M = 2000  # shorter steps can come from late or mixed-up reports
CIRCLES = 2  # full turns in the same direction, while sailing
CIRCLING_KN = 4
STACKED, STACKED_M = 5, 10  # so many ships on one point
FAILURES, FAILURE_SHARE, FAILURE_M = 3, 0.2, 20_000  # makes AIS unreliable around a place
COVERED_M = 50_000  # a detection further than this from every AIS ship has no AIS coverage

# ---- positions at the moment of the image ----
BRIDGED_S = 3600  # between two reports
CARRIED_S = 900  # after or before the only report
STILL_KN = 0.5

# ---- matching ----
PLACE_ERROR_M = 40.0  # antenna, image position and the middle of the ship
REACH = 3.0  # errors
MOST_REACH_M = 2000.0
WORST = 14.0  # sum of squared errors
CLEAR = 4.0  # a second answer closer than this makes a match doubtful
STANDS_BELOW_KN = 1.0  # WAK-7


@dataclass(frozen=True)
class Report:
    number: int
    seconds: float  # from the moment of the image
    lon: float
    lat: float
    speed: float | None
    course: float | None
    length: float | None


@dataclass
class AisShip:
    """Where an AIS ship should be in the image."""

    mmsi: str
    number: int
    lon: float
    lat: float
    error_m: float
    speed: float | None
    course: float | None
    length: float | None
    rejected: str | None = None


@dataclass
class Found:
    """A detection, or a ship that the operator drew."""

    id: str
    lon: float
    lat: float
    length: float | None
    heading: float | None  # stern and bow may be exchanged
    chosen: str | None = None  # by the operator; empty text: none of them


@dataclass
class Radar:
    """What is needed to undo the shift of moving ships in a Sentinel-1 image (AIS-6).

    A radar finds the place along its track from the change of the distance to the target.
    A ship that sails towards the radar is therefore drawn ahead of its true place, and one
    that sails away behind it.
    """

    track: float  # direction of flight, in degrees
    near: float  # metres across the track, from the origin, of the near and far edge
    far: float
    origin: tuple[float, float]
    first: float  # metres along the track where the image begins
    last: float

    SPEED = 7600.0  # of the satellite, metres in a second
    SECONDS = 25.0  # to fly along one image

    @classmethod
    def of(cls, ring: list, ascending: bool) -> Radar:
        lon = sum(p[0] for p in ring) / len(ring)
        lat = sum(p[1] for p in ring) / len(ring)
        # The angle at which an orbit of 98.18 degrees crosses this latitude.
        lean = math.degrees(math.asin(-0.1423 / max(0.2, math.cos(math.radians(lat)))))
        lean -= 3.5 * math.cos(math.radians(lat))  # the earth turns below it
        track = lean % 360 if ascending else (180 - lean) % 360
        made = cls(track, 0, 0, (lon, lat), 0, 0)
        places = [made.place(*point[:2]) for point in ring]
        along, across = zip(*places, strict=True)
        made.first, made.last = min(along), max(along)
        made.near, made.far = min(across), max(across)
        return made

    def place(self, lon: float, lat: float) -> tuple[float, float]:
        """Metres along the track and to the right of it, where the radar looks."""
        east = (lon - self.origin[0]) * math.cos(math.radians(self.origin[1])) * METRES_PER_DEGREE
        north = (lat - self.origin[1]) * METRES_PER_DEGREE
        angle = math.radians(self.track)
        return (
            east * math.sin(angle) + north * math.cos(angle),
            east * math.cos(angle) - north * math.sin(angle),
        )

    def seconds(self, lon: float, lat: float) -> float:
        """After the beginning of the image."""
        along, _ = self.place(lon, lat)
        part = (along - self.first) / max(1.0, self.last - self.first)
        return self.SECONDS * min(1.0, max(0.0, part))

    def shift(self, lon: float, lat: float, speed: float, course: float) -> float:
        """Metres ahead of its true place, along the track."""
        _, across = self.place(lon, lat)
        part = min(1.0, max(0.0, (across - self.near) / max(1.0, self.far - self.near)))
        incidence = math.radians(30.0 + 16.0 * part)
        distance = 800_000 + 160_000 * part
        away = speed * KNOT * math.cos(math.radians(course - self.track - 90))
        return -away * math.sin(incidence) * distance / self.SPEED


def move(lon: float, lat: float, metres: float, direction: float) -> tuple[float, float]:
    angle = math.radians(direction)
    north = metres * math.cos(angle) / METRES_PER_DEGREE
    east = metres * math.sin(angle) / METRES_PER_DEGREE
    return lon + east / max(0.05, math.cos(math.radians(lat))), lat + north


# ---- false positions ----


def is_ship(mmsi: str) -> bool:
    """Not a shore station, a buoy, an aircraft or a rescue beacon."""
    return len(mmsi) == 9 and mmsi[0] in "234567"


def _speed_kn(a: Report, b: Report) -> float:
    return distance_m(a.lon, a.lat, b.lon, b.lat) / max(1.0, abs(b.seconds - a.seconds)) / KNOT


def _possible(a: Report, b: Report) -> bool:
    return distance_m(a.lon, a.lat, b.lon, b.lat) < JUMP_M or _speed_kn(a, b) <= FASTEST_KN


def without_jumps(reports: list[Report]) -> tuple[list[Report], list[Report]]:
    """Splits the reports of one ship, in order of time, into believed and impossible ones."""
    parts: list[list[Report]] = []
    for report in reports:
        # A false place often alternates with the true one, so look for the part it belongs to.
        home = next((part for part in reversed(parts) if _possible(part[-1], report)), None)
        if home is None:
            parts.append([report])
        else:
            home.append(report)
    if len(parts) <= 1:
        return reports, []
    parts.sort(key=len, reverse=True)
    if len(parts[0]) == len(parts[1]):  # nothing tells which one is true
        return [], reports
    believed = parts[0]
    return believed, [r for part in parts[1:] for r in part]


def circles(reports: list[Report]) -> bool:
    """A favourite of those who send false positions: sailing round and round."""
    turned = way = 0.0
    last = None
    first = None
    for a, b in pairwise(reports):
        step = distance_m(a.lon, a.lat, b.lon, b.lat)
        if step < 20:
            continue
        way += step
        first = first or a
        direction = bearing(a.lon, a.lat, b.lon, b.lat)
        if last is not None:
            turned += (direction - last + 180) % 360 - 180
        last = direction
    if first is None or abs(turned) < CIRCLES * 360:
        return False
    return way / max(1.0, reports[-1].seconds - first.seconds) / KNOT > CIRCLING_KN


# ---- positions at the moment of the image ----


def at_moment(mmsi: str, reports: list[Report], seconds: float = 0.0) -> AisShip | None:
    """Where a ship was, or nothing if its reports are too far away in time."""
    before = next((r for r in reversed(reports) if r.seconds <= seconds), None)
    after = next((r for r in reports if r.seconds > seconds), None)
    near = min(
        (r for r in (before, after) if r), key=lambda r: abs(r.seconds - seconds), default=None
    )
    if near is None:
        return None
    gap = abs(near.seconds - seconds)
    length = next((r.length for r in reports if r.length), None)
    if before and after and after.seconds - before.seconds <= BRIDGED_S:
        part = (seconds - before.seconds) / (after.seconds - before.seconds)
        lon = before.lon + part * (after.lon - before.lon)
        lat = before.lat + part * (after.lat - before.lat)
        between = _speed_kn(before, after)
        speed = near.speed if near.speed is not None else between
        course = near.course
        if course is None and distance_m(before.lon, before.lat, after.lon, after.lat) > 50:
            course = bearing(before.lon, before.lat, after.lon, after.lat)
        error = 0.15 * max(between, speed) * KNOT * gap
    else:
        still = near.speed is not None and near.speed < STILL_KN
        if gap > (BRIDGED_S if still else CARRIED_S):
            return None
        speed, course = near.speed, near.course
        lon, lat = near.lon, near.lat
        if still:
            error = 0.05 * gap
        elif speed is not None and course is not None:
            lon, lat = move(lon, lat, speed * KNOT * (seconds - near.seconds), course)
            error = 0.3 * speed * KNOT * gap
        else:
            error = (speed if speed is not None else 10) * KNOT * gap
    return AisShip(mmsi, near.number, lon, lat, error, speed, course, length)


def ships_at_image(
    reports: dict[str, list[Report]],
    radar: Radar | None,
    on_land: Callable[[float, float], bool],
) -> tuple[list[AisShip], list[tuple[float, float]]]:
    """All AIS ships at the moment of the image, and the places where AIS cannot be believed."""
    ships: list[AisShip] = []
    failures: list[tuple[float, float]] = []
    for mmsi, all_reports in reports.items():
        if not is_ship(mmsi):
            continue
        all_reports = sorted(all_reports, key=lambda r: r.seconds)
        believed, impossible = without_jumps(all_reports)
        why = "jumped"
        if believed and circles(believed):
            believed, impossible, why = [], believed, "circled"
        if impossible:
            failures += {(round(r.lon, 2), round(r.lat, 2)) for r in impossible}
            failures += {(round(r.lon, 2), round(r.lat, 2)) for r in believed}
        ship = at_moment(mmsi, believed or impossible)
        if ship is None:
            continue
        if radar:
            again = at_moment(mmsi, believed or impossible, radar.seconds(ship.lon, ship.lat))
            ship = again or ship
        if not believed:
            ship.rejected = why
        elif on_land(ship.lon, ship.lat):
            ship.rejected = "on_land"
            failures.append((ship.lon, ship.lat))
        ships.append(ship)
    failures += _stacked(ships)
    if radar:
        for ship in ships:
            if ship.speed and ship.course is not None:
                ahead = radar.shift(ship.lon, ship.lat, ship.speed, ship.course)
                ship.lon, ship.lat = move(ship.lon, ship.lat, ahead, radar.track)
                ship.error_m += 0.15 * abs(ahead)
    return ships, failures


def _stacked(ships: list[AisShip]) -> list[tuple[float, float]]:
    """Marks ships that all claim the same point."""
    cells = defaultdict(list)
    size = STACKED_M / METRES_PER_DEGREE
    for ship in ships:
        cells[round(ship.lon / size), round(ship.lat / size)].append(ship)
    failures = []
    for group in cells.values():
        if len(group) >= STACKED:
            for ship in group:
                ship.rejected = ship.rejected or "stacked"
                failures.append((ship.lon, ship.lat))
    return failures


# ---- matching ----


@dataclass
class Answer:
    status: dict[str, str] = field(default_factory=dict)  # of each detection
    match: dict[str, tuple[AisShip, float]] = field(default_factory=dict)  # with the distance
    doubtful: set[str] = field(default_factory=set)  # AIS ships


def cost(found: Found, ship: AisShip) -> float | None:
    """How badly the two fit, as a sum of squared errors. Nothing if they cannot be the same."""
    error = math.hypot(PLACE_ERROR_M, (ship.length or 0) / 3, ship.error_m)
    apart = distance_m(found.lon, found.lat, ship.lon, ship.lat)
    if apart > min(REACH * error, MOST_REACH_M):
        return None
    total = (apart / error) ** 2
    if found.length and ship.length:
        total += min(9.0, ((found.length - ship.length) / (15 + 0.25 * ship.length)) ** 2)
    if found.heading is not None and ship.course is not None and (ship.speed or 0) > 3:
        off = abs((found.heading - ship.course + 90) % 180 - 90)
        total += min(4.0, (off / 25) ** 2)
    return total if total <= WORST else None


def match(
    detections: Iterable[Found], ships: list[AisShip], failures: list[tuple[float, float]]
) -> Answer:
    detections = list(detections)
    answer = Answer()
    by_name = {ship.mmsi: ship for ship in ships}
    for found in detections:  # what the operator decided stands (AIS-11)
        if found.chosen is not None:
            answer.status[found.id] = "matched" if found.chosen else "no_match"
            if ship := by_name.pop(found.chosen, None):
                apart = distance_m(found.lon, found.lat, ship.lon, ship.lat)
                answer.match[found.id] = (ship, apart)
    believed = [ship for ship in by_name.values() if not ship.rejected]
    grid = _grid(believed)
    free = [found for found in detections if found.chosen is None]
    costs: dict[str, dict[str, float]] = {}
    for found in free:
        row = {}
        for ship in _near(grid, found.lon, found.lat):
            if (value := cost(found, ship)) is not None:
                row[ship.mmsi] = value
        costs[found.id] = row
    taken: dict[str, str] = {}
    pairs: dict[str, str] = {}
    for _, name, mmsi in sorted((v, d, m) for d, row in costs.items() for m, v in row.items()):
        if name not in pairs and mmsi not in taken:
            pairs[name], taken[mmsi] = mmsi, name
    doubtful = _doubtful(costs, pairs, taken)
    places = {found.id: found for found in free}
    for name, mmsi in pairs.items():
        ship = by_name[mmsi]
        if name in doubtful:
            answer.doubtful.add(mmsi)
        else:
            found = places[name]
            answer.match[name] = (ship, distance_m(found.lon, found.lat, ship.lon, ship.lat))
    trouble, coverage = Around(failures), Around([(s.lon, s.lat) for s in ships])
    for found in free:
        if found.id in answer.match:
            status = "matched"
        elif found.id in doubtful:
            status = "ambiguous"
        elif unreliable(found.lon, found.lat, trouble, coverage):
            status = "unreliable"
        elif not coverage.count(found.lon, found.lat, COVERED_M):
            status = "no_coverage"
        else:
            status = "no_match"
        answer.status[found.id] = status
    return answer


def _doubtful(
    costs: dict[str, dict[str, float]], pairs: dict[str, str], taken: dict[str, str]
) -> set[str]:
    """Detections whose match could just as well be another one."""
    seen: dict[str, list[str]] = defaultdict(list)
    for name, row in costs.items():
        for mmsi in row:
            seen[mmsi].append(name)
    doubtful = set()
    for name, mmsi in pairs.items():
        own = costs[name][mmsi]
        for other, value in costs[name].items():
            if other == mmsi:
                continue
            rival = taken.get(other)
            if rival is None:
                if value - own < CLEAR:
                    doubtful.add(name)
            elif mmsi in costs[rival]:
                if value + costs[rival][mmsi] - own - costs[rival][other] < CLEAR:
                    doubtful |= {name, rival}
        for rival in seen[mmsi]:
            if rival not in pairs and costs[rival][mmsi] - own < CLEAR:
                doubtful.add(name)
    return doubtful


def unreliable(lon: float, lat: float, trouble: Around, ships: Around) -> bool:
    bad = trouble.count(lon, lat, FAILURE_M)
    return bad >= FAILURES and bad >= FAILURE_SHARE * (bad + ships.count(lon, lat, FAILURE_M))


CELL = 0.5  # degrees


def _cell(lon: float, lat: float) -> tuple[int, int]:
    return math.floor(lon / CELL), math.floor(lat / CELL)


def _grid(ships: list[AisShip]) -> dict[tuple[int, int], list[AisShip]]:
    grid = defaultdict(list)
    for ship in ships:
        grid[_cell(ship.lon, ship.lat)].append(ship)
    return grid


def _near(grid: dict, lon: float, lat: float) -> Iterable[AisShip]:
    x, y = _cell(lon, lat)
    for across in (x - 1, x, x + 1):
        for up in (y - 1, y, y + 1):
            yield from grid.get((across, up), ())


class Around:
    """Counts places around a point. Answers for near points are the same, and are kept."""

    def __init__(self, places: list[tuple[float, float]]) -> None:
        self.places = places
        self._kept: dict[tuple, int] = {}

    def count(self, lon: float, lat: float, metres: float) -> int:
        key = (round(lon, 2), round(lat, 2), metres)
        if key not in self._kept:
            self._kept[key] = sum(distance_m(*key[:2], *p) <= metres for p in self.places)
        return self._kept[key]
