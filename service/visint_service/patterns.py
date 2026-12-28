"""The arithmetic behind the insights: crowding, lanes, waiting places and distances.

Everything here works on plain numbers, in metres on a flat map around the middle of the area, x to
the east and y to the north. Nothing is learned and nothing is assumed about an area. A pattern
counts only if chance would hardly make it, and the limits for that are named at the top.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
from numpy.typing import NDArray

Numbers = NDArray[np.float64]
Whole = NDArray[np.int64]

# Two sightings belong to the same stream of traffic if they head the same way and one lies ahead
# of the other.
SAME_WAY = 20.0  # degrees
AHEAD_M, ASIDE_M = 12_000.0, 1_500.0
RARE = 0.01  # so seldom would so many of the targets around one head its way by chance
LEAST_IN_LANE = 5
LEAST_LANE_M, SLENDER = 8_000.0, 3.0  # a lane is at least so long, and so much longer than wide
DRAWS = 200  # of random headings, to see what chance would make
# Standing targets that wait together.
TOGETHER_M, LEAST_NEAR = 1_500.0, 4
LEAST_IN_PLACE = 5


def apart(a: Numbers | float, b: Numbers | float) -> Numbers:
    """The angle between two courses, from 0 to 180 degrees."""
    return np.abs((np.asarray(a) - b + 180) % 360 - 180)


def mean_course(degrees: Numbers) -> float:
    way = np.exp(1j * np.radians(degrees)).mean()
    return float(np.degrees(np.angle(way)) % 360)


def poisson_range(count: int) -> tuple[float, float]:
    """The 95 % range of the true mean when `count` was seen once (Byar's formula)."""
    low = count * (1 - 1 / (9 * count) - 1.96 / (3 * math.sqrt(count))) ** 3 if count else 0.0
    more = count + 1
    high = more * (1 - 1 / (9 * more) + 1.96 / (3 * math.sqrt(more))) ** 3
    return low, high


def chance_of_spread(counts: Numbers, share: Numbers) -> float | None:
    """How likely chance alone makes counts differ this much. `share` is what each could see."""
    expected = counts.sum() * share / share.sum()
    if len(counts) < 3 or expected.min() < 5:
        return None  # too little for this test
    value, free = float(((counts - expected) ** 2 / expected).sum()), len(counts) - 1
    # Wilson and Hilferty: the cube root of a chi-square is nearly normal.
    z = ((value / free) ** (1 / 3) - (1 - 2 / (9 * free))) / math.sqrt(2 / (9 * free))
    return 0.5 * math.erfc(z / math.sqrt(2))


# ---- crowding ----


def crowding(
    x: Numbers, y: Numbers, across: Numbers, down: Numbers, exposure: Numbers, reach: float
) -> Numbers:
    """Targets for each unit of `exposure` around each cell, with a soft edge of `reach` metres.

    `exposure` is the ground in each cell times how often it was seen, so a place that was seen
    more often, or that is half land, does not look busier or emptier for that reason.
    """

    def near(cells: Numbers, places: Numbers) -> Numbers:
        return np.exp(-((cells[:, None] - places[None]) ** 2) / (2 * reach**2))

    targets = near(down, y) @ near(across, x).T
    seen = near(down, down) @ exposure @ near(across, across).T
    whole = near(down, down).sum(axis=1).max() * near(across, across).sum(axis=1).max()
    enough = seen > 0.1 * whole * exposure.max(initial=0)
    return np.where(enough, targets / np.where(enough, seen, 1), np.nan)


# ---- groups ----


def join(count: int, first: Whole, second: Whole) -> Whole:
    """Numbers the groups that the pairs tie together."""
    parent = list(range(count))

    def top(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for a, b in zip(first.tolist(), second.tolist(), strict=True):
        parent[top(a)] = top(b)
    return np.unique([top(i) for i in range(count)], return_inverse=True)[1]


def _near_pairs(x: Numbers, y: Numbers, reach: float) -> tuple[Whole, Whole]:
    firsts, seconds = [], []
    for start in range(0, len(x), 1000):
        dx, dy = x[start : start + 1000, None] - x, y[start : start + 1000, None] - y
        a, b = np.nonzero(np.hypot(dx, dy) <= reach)
        a += start
        firsts.append(a[a < b])
        seconds.append(b[a < b])
    if not firsts:
        return np.zeros(0, np.int64), np.zeros(0, np.int64)
    return np.concatenate(firsts), np.concatenate(seconds)


@dataclass
class Lane:
    members: Whole
    line: Numbers  # points along the middle, in the direction of travel
    sides: tuple[float, float]  # metres to the left and right that hold 80 % of the targets
    course: float
    length_m: float
    residual: Numbers = field(repr=False)  # metres to the right of the line
    along: Numbers = field(repr=False)  # metres from its beginning

    @property
    def width_m(self) -> float:
        return self.sides[1] - self.sides[0]

    def position(self, x: Numbers, y: Numbers) -> tuple[Numbers, Numbers]:
        """Metres along the lane, and to the right of its middle."""
        return _position(self.line, self.course, x, y)

    def holds(self, x: Numbers, y: Numbers) -> NDArray[np.bool_]:
        along, right = self.position(x, y)
        inside = (right >= self.sides[0]) & (right <= self.sides[1])
        return inside & (along >= 0) & (along <= self.length_m)


def _turned(x: Numbers, y: Numbers, course: float) -> tuple[Numbers, Numbers]:
    sin, cos = math.sin(math.radians(course)), math.cos(math.radians(course))
    return x * sin + y * cos, x * cos - y * sin


def _position(line: Numbers, course: float, x: Numbers, y: Numbers) -> tuple[Numbers, Numbers]:
    along, right = _turned(np.asarray(x), np.asarray(y), course)
    line_along, line_right = _turned(line[:, 0], line[:, 1], course)
    return along - line_along[0], right - np.interp(along, line_along, line_right)


def _links(
    course: Numbers, first: Whole, second: Whole, dx: Numbers, dy: Numbers
) -> NDArray[np.bool_]:
    ways = np.exp(1j * np.radians(course))
    same = apart(course[first], course[second]) <= SAME_WAY
    middle = np.angle(ways[first] + ways[second])
    along = np.abs(dx * np.sin(middle) + dy * np.cos(middle))
    aside = np.abs(dx * np.cos(middle) - dy * np.sin(middle))
    return same & (along <= AHEAD_M) & (aside <= ASIDE_M)


def _seldom(most: int) -> Whole:
    """For each number of targets around, how many must head the same way to be more than chance."""
    share = 2 * SAME_WAY / 360
    needed = []
    for around in range(most + 1):
        chance, left = (1 - share) ** around, 1.0  # that none does, and that at least k do
        k = 0
        while left >= RARE and k <= around:
            left -= chance
            chance *= (around - k) / (k + 1) * share / (1 - share)
            k += 1
        needed.append(max(2, k))
    return np.array(needed)


def _streams(
    course: Numbers, first: Whole, second: Whole, dx: Numbers, dy: Numbers, needed: Whole
) -> Whole:
    """Numbers the streams, or -1 for a target in none.

    A target is in the core of a stream if more of the targets ahead of it and behind it share its
    course than chance would make. Only the cores tie a stream together. Else the streams of a
    busy place would all grow into one, and the more so the more images there are.
    """
    count = len(course)
    linked = _links(course, first, second, dx, dy)
    around = np.zeros(count, np.int64)
    for me, other_x, other_y in ((first, dx, dy), (second, dx, dy)):
        sin, cos = np.sin(np.radians(course[me])), np.cos(np.radians(course[me]))
        there = np.abs(other_x * sin + other_y * cos) <= AHEAD_M
        there &= np.abs(other_x * cos - other_y * sin) <= ASIDE_M
        around += np.bincount(me[there], minlength=count)
    alike = np.bincount(first[linked], minlength=count) + np.bincount(
        second[linked], minlength=count
    )
    # The two boxes differ a little, because a link uses the middle of both courses.
    around = np.maximum(around, alike)
    core = alike >= needed[around]
    first, second = first[linked], second[linked]
    both = core[first] & core[second]
    group = join(count, first[both], second[both])
    result = np.where(core, group, -1)
    for a, b in ((first, second), (second, first)):
        edge = core[a] & ~core[b]
        result[b[edge]] = group[a[edge]]
    return result


def _around(x: Numbers, y: Numbers) -> tuple[Whole, Whole, Numbers, Numbers, Whole]:
    first, second = _near_pairs(x, y, math.hypot(AHEAD_M, ASIDE_M))
    ends = np.concatenate([first, second])
    needed = _seldom(int(np.bincount(ends).max(initial=0)) if len(ends) else 0)
    return first, second, x[first] - x[second], y[first] - y[second], needed


def least_by_chance(x: Numbers, y: Numbers, draws: int = DRAWS) -> int:
    """The size that a stream must have, so that random headings make one in 5 % of cases."""
    pairs = _around(x, y)
    dice = np.random.default_rng(1)  # the same answer every time
    largest = []
    for _ in range(draws):
        group = _streams(dice.uniform(0, 360, len(x)), *pairs)
        largest.append(np.bincount(group[group >= 0]).max(initial=0))
    return max(LEAST_IN_LANE, int(np.percentile(largest, 95)) + 1) if largest else LEAST_IN_LANE


def lanes(x: Numbers, y: Numbers, course: Numbers, look: Whole, least: float) -> list[Lane]:
    """Long, narrow streams of targets with the same course, seen in at least two images."""
    if len(x) < least:
        return []
    group = _streams(course, *_around(x, y))
    found = []
    for number in range(group.max(initial=-1) + 1):
        members = np.nonzero(group == number)[0]
        if len(members) >= least and len(np.unique(look[members])) >= 2:
            # Few targets far ahead or behind would make the lane look longer than it is.
            along, _ = _turned(x[members], y[members], mean_course(course[members]))
            low, high = np.percentile(along, [5, 95])
            members = members[(along >= low) & (along <= high)]
            lane = _shape(x, y, course, members)
            if lane.length_m >= max(LEAST_LANE_M, SLENDER * lane.width_m):
                found.append(lane)
    return sorted(found, key=lambda lane: -len(lane.members))


def _shape(x: Numbers, y: Numbers, course: Numbers, members: Whole) -> Lane:
    main = mean_course(course[members])
    along, right = _turned(x[members], y[members], main)
    start, end = float(along.min()), float(along.max())
    stations = np.linspace(start, end, max(2, min(13, round((end - start) / 4000) + 1)))
    middle = np.array(
        [_local_line(along, right, at, max(4000, (end - start) / 4)) for at in stations]
    )
    sin, cos = math.sin(math.radians(main)), math.cos(math.radians(main))
    line = np.stack([stations * sin + middle * cos, stations * cos - middle * sin], axis=1)
    residual = right - np.interp(along, stations, middle)
    low, high = np.percentile(residual, [10, 90])
    # Never narrower than the targets themselves and the error of their places.
    sides = (min(float(low), -150.0), max(float(high), 150.0))
    return Lane(members, line, sides, main, end - start, residual, along - start)


def _local_line(at: Numbers, value: Numbers, here: float, reach: float) -> float:
    """The value at one place, from a straight line through what lies near it."""
    weight = np.exp(-((at - here) ** 2) / (2 * reach**2)) + 1e-9
    middle = np.average(at, weights=weight)
    level = np.average(value, weights=weight)
    spread = np.average((at - middle) ** 2, weights=weight)
    lean = np.average((at - middle) * (value - level), weights=weight) / max(spread, 1.0)
    return float(level + lean * (here - middle))


# ---- targets that stand ----


def places(x: Numbers, y: Numbers, look: Whole) -> list[Whole]:
    """Groups of standing targets that lie close together, seen in at least two images (DBSCAN)."""
    if len(x) < LEAST_IN_PLACE:
        return []
    first, second = _near_pairs(x, y, TOGETHER_M)
    near = np.bincount(np.concatenate([first, second]), minlength=len(x)) + 1
    core = near >= LEAST_NEAR
    both = core[first] & core[second]
    group = join(len(x), first[both], second[both])
    group = np.where(core, group, -1)
    for a, b in zip(first.tolist(), second.tolist(), strict=True):  # those at the edge
        if core[a] and group[b] < 0:
            group[b] = group[a]
        elif core[b] and group[a] < 0:
            group[a] = group[b]
    found = [np.nonzero(group == number)[0] for number in np.unique(group[group >= 0])]
    found = [m for m in found if len(m) >= LEAST_IN_PLACE and len(np.unique(look[m])) >= 2]
    return sorted(found, key=len, reverse=True)


def same_spots(x: Numbers, y: Numbers, look: Whole, reach: float, least: int) -> list[Whole]:
    """Spots where something stood in at least `least` images, each within `reach` metres."""
    first, second = _near_pairs(x, y, reach)
    near: dict[int, list[int]] = {}
    for a, b in zip(first.tolist(), second.tolist(), strict=True):
        near.setdefault(a, [a]).append(b)
        near.setdefault(b, [b]).append(a)
    taken: set[int] = set()
    found = []
    for _, group in sorted(near.items(), key=lambda item: (-len(item[1]), item[0])):
        if not taken.isdisjoint(group):
            continue
        if len({int(look[i]) for i in group}) >= least:
            taken.update(group)
            found.append(np.array(group))
    return found


def nearest(x: Numbers, y: Numbers, look: Whole) -> tuple[Numbers, Whole]:
    """For each target the distance to the nearest other one in the same image, and which it is.

    The distance is empty (nan) for a target that is alone in its image.
    """
    distance, other = np.full(len(x), np.nan), np.full(len(x), -1)
    for number in np.unique(look):
        here = np.nonzero(look == number)[0]
        if len(here) < 2:
            continue
        away = np.hypot(x[here, None] - x[here], y[here, None] - y[here])
        np.fill_diagonal(away, np.inf)
        best = away.argmin(axis=1)
        distance[here], other[here] = away[np.arange(len(here)), best], here[best]
    return distance, other
