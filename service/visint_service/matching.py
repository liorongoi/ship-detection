"""Compares the targets in an image with AIS (AIS-5 to AIS-11).

Everything here works on the reports of one or two hours around an image. The steps are:
leave out false positions, work out where each AIS target was at the moment of the image,
allow for the shift of moving targets in radar images, and join what fits together.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from itertools import pairwise

from visint_worker.radar import KNOT, Radar

from .places import METRES_PER_DEGREE, bearing, distance_m

# ---- false positions (AIS-5). All proposed values. ----
FASTEST_KN = 60
JUMP_M = 2000  # shorter steps can come from late or mixed-up reports
CIRCLES = 2  # full turns in the same direction, while sailing
CIRCLING_KN = 4
STACKED, STACKED_M = 5, 10  # so many targets on one point
FAILURES, FAILURE_SHARE, FAILURE_M = 3, 0.2, 20_000  # makes AIS unreliable around a place
COVERED_M = 50_000  # a detection further than this from every AIS target has no AIS coverage

# ---- positions at the moment of the image ----
BRIDGED_S = 3600  # between two reports
CARRIED_S = 900  # after or before the only report
STILL_KN = 0.5

# ---- matching ----
PLACE_ERROR_M = 40.0  # antenna, image position and the middle of the target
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
class AisTarget:
    """Where an AIS target should be in the image."""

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
    """A detection, or a target that the operator drew."""

    id: str
    lon: float
    lat: float
    length: float | None
    heading: float | None  # start and end may be exchanged
    chosen: str | None = None  # by the operator; empty text: none of them


def move(lon: float, lat: float, metres: float, direction: float) -> tuple[float, float]:
    angle = math.radians(direction)
    north = metres * math.cos(angle) / METRES_PER_DEGREE
    east = metres * math.sin(angle) / METRES_PER_DEGREE
    return lon + east / max(0.05, math.cos(math.radians(lat))), lat + north


# ---- false positions ----


def is_target(mmsi: str) -> bool:
    """Not a shore station, a buoy, an aircraft or a rescue beacon."""
    return len(mmsi) == 9 and mmsi[0] in "234567"


def _speed_kn(a: Report, b: Report) -> float:
    return distance_m(a.lon, a.lat, b.lon, b.lat) / max(1.0, abs(b.seconds - a.seconds)) / KNOT


def _possible(a: Report, b: Report) -> bool:
    return distance_m(a.lon, a.lat, b.lon, b.lat) < JUMP_M or _speed_kn(a, b) <= FASTEST_KN


def without_jumps(reports: list[Report]) -> tuple[list[Report], list[Report]]:
    """Splits the reports of one target, in order of time, into believed and impossible ones."""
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


def at_moment(mmsi: str, reports: list[Report], seconds: float = 0.0) -> AisTarget | None:
    """Where a target was, or nothing if its reports are too far away in time."""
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
    return AisTarget(mmsi, near.number, lon, lat, error, speed, course, length)


def targets_at_image(
    reports: dict[str, list[Report]],
    radar: Radar | None,
    on_land: Callable[[float, float], bool],
) -> tuple[list[AisTarget], list[tuple[float, float]]]:
    """All AIS targets at the moment of the image, and the places where AIS cannot be believed."""
    targets: list[AisTarget] = []
    failures: list[tuple[float, float]] = []
    for mmsi, all_reports in reports.items():
        if not is_target(mmsi):
            continue
        all_reports = sorted(all_reports, key=lambda r: r.seconds)
        believed, impossible = without_jumps(all_reports)
        why = "jumped"
        if believed and circles(believed):
            believed, impossible, why = [], believed, "circled"
        if impossible:
            failures += {(round(r.lon, 2), round(r.lat, 2)) for r in impossible}
            failures += {(round(r.lon, 2), round(r.lat, 2)) for r in believed}
        target = at_moment(mmsi, believed or impossible)
        if target is None:
            continue
        if radar:
            again = at_moment(mmsi, believed or impossible, radar.seconds(target.lon, target.lat))
            target = again or target
        if not believed:
            target.rejected = why
        elif on_land(target.lon, target.lat):
            target.rejected = "on_land"
            failures.append((target.lon, target.lat))
        targets.append(target)
    failures += _stacked(targets)
    if radar:
        for target in targets:
            if target.speed and target.course is not None:
                ahead = radar.shift(target.lon, target.lat, target.speed, target.course)
                target.lon, target.lat = move(target.lon, target.lat, ahead, radar.track)
                target.error_m += 0.15 * abs(ahead)
    return targets, failures


def _stacked(targets: list[AisTarget]) -> list[tuple[float, float]]:
    """Marks targets that all claim the same point."""
    cells = defaultdict(list)
    size = STACKED_M / METRES_PER_DEGREE
    for target in targets:
        cells[round(target.lon / size), round(target.lat / size)].append(target)
    failures = []
    for group in cells.values():
        if len(group) >= STACKED:
            for target in group:
                target.rejected = target.rejected or "stacked"
                failures.append((target.lon, target.lat))
    return failures


# ---- matching ----


@dataclass
class Answer:
    status: dict[str, str] = field(default_factory=dict)  # of each detection
    match: dict[str, tuple[AisTarget, float]] = field(default_factory=dict)  # with the distance
    doubtful: set[str] = field(default_factory=set)  # AIS targets


def cost(found: Found, target: AisTarget) -> float | None:
    """How badly the two fit, as a sum of squared errors. Nothing if they cannot be the same."""
    error = math.hypot(PLACE_ERROR_M, (target.length or 0) / 3, target.error_m)
    apart = distance_m(found.lon, found.lat, target.lon, target.lat)
    if apart > min(REACH * error, MOST_REACH_M):
        return None
    total = (apart / error) ** 2
    if found.length and target.length:
        total += min(9.0, ((found.length - target.length) / (15 + 0.25 * target.length)) ** 2)
    if found.heading is not None and target.course is not None and (target.speed or 0) > 3:
        off = abs((found.heading - target.course + 90) % 180 - 90)
        total += min(4.0, (off / 25) ** 2)
    return total if total <= WORST else None


def match(
    detections: Iterable[Found], targets: list[AisTarget], failures: list[tuple[float, float]]
) -> Answer:
    detections = list(detections)
    answer = Answer()
    by_name = {target.mmsi: target for target in targets}
    for found in detections:  # what the operator decided stands (AIS-11)
        if found.chosen is not None:
            answer.status[found.id] = "matched" if found.chosen else "no_match"
            if target := by_name.pop(found.chosen, None):
                apart = distance_m(found.lon, found.lat, target.lon, target.lat)
                answer.match[found.id] = (target, apart)
    believed = [target for target in by_name.values() if not target.rejected]
    grid = _grid(believed)
    free = [found for found in detections if found.chosen is None]
    costs: dict[str, dict[str, float]] = {}
    for found in free:
        row = {}
        for target in _near(grid, found.lon, found.lat):
            if (value := cost(found, target)) is not None:
                row[target.mmsi] = value
        costs[found.id] = row
    taken: dict[str, str] = {}
    pairs: dict[str, str] = {}
    for _, name, mmsi in sorted((v, d, m) for d, row in costs.items() for m, v in row.items()):
        if name not in pairs and mmsi not in taken:
            pairs[name], taken[mmsi] = mmsi, name
    doubtful = _doubtful(costs, pairs, taken)
    places = {found.id: found for found in free}
    for name, mmsi in pairs.items():
        target = by_name[mmsi]
        if name in doubtful:
            answer.doubtful.add(mmsi)
        else:
            found = places[name]
            answer.match[name] = (target, distance_m(found.lon, found.lat, target.lon, target.lat))
    trouble, coverage = Around(failures), Around([(s.lon, s.lat) for s in targets])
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


def unreliable(lon: float, lat: float, trouble: Around, targets: Around) -> bool:
    bad = trouble.count(lon, lat, FAILURE_M)
    return bad >= FAILURES and bad >= FAILURE_SHARE * (bad + targets.count(lon, lat, FAILURE_M))


CELL = 0.5  # degrees


def _cell(lon: float, lat: float) -> tuple[int, int]:
    return math.floor(lon / CELL), math.floor(lat / CELL)


def _grid(targets: list[AisTarget]) -> dict[tuple[int, int], list[AisTarget]]:
    grid = defaultdict(list)
    for target in targets:
        grid[_cell(target.lon, target.lat)].append(target)
    return grid


def _near(grid: dict, lon: float, lat: float) -> Iterable[AisTarget]:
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
