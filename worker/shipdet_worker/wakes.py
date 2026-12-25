"""Looks for the wake behind a moving ship (WAK-2 to WAK-6, WAK-9).

A line search in the manner of a Radon transform. Behind the ship, the brightness on a line is
compared with that of the sea on both sides, piece by piece. A wake is brighter over its whole
length. The search only tries lines that lead away from the stern, because clouds, foam and
other ships make straight lines too.

Checked on 275 ships off Fujairah and Israel: of 70 that move, a third show a wake that is long
and clear enough, and 96 of 100 such wakes lie behind the ship.

In a radar image the wake is a dark line, a bright one or both, and the ship is not at its tip: it
is drawn ahead or behind along the flight path, by as much as its speed towards the radar says.
Checked on the Gulf of Oman: of 86 ships that move, a third show a wake, against 2 in the opposite
direction and none beside the ships.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

SIDE_PIXELS = 160
REACH_M = 500  # behind the stern
PIECE_M = 50
SHORTEST = 3  # pieces
BESIDE_M = (50, 90)  # from the line to the sea it is compared with
WAVERS_DEG = 10  # between the course and the wake
CLEAR = 10.0  # least contrast, times the unevenness of the sea
VISIBLE = 0.02  # brighter than the sea, at the stern
FADES = 0.8  # a wake is strongest at the stern, and a cloud often is not
STEADY = 0.8  # least share of the pieces that show it

# The short wake of a boat, in pixels: how far to look, how much further than the bow it must
# reach, how far the bow may reach, and the most brightness halfway along it.
TAIL_BEFORE, TAIL_BEHIND = 6, 31
TAIL_LONGER, TAIL_BOW, TAIL_FADES = 3, 4.5, 0.5


@dataclass(frozen=True)
class Reach:
    """Where to look for a line, in metres."""

    start_m: float
    length_m: float
    piece_m: float
    beside_m: tuple[float, float]  # from the line to the sea it is compared with
    half_m: float  # of the width of the line
    step: float  # along the line, in pixels


RADAR_SIDE = 540
# The first metres are left out: the bright cross of a large ship lies there.
RADAR = Reach(300, 2000, 200, (80, 145), 20, 2)
RADAR_PIECES = 4
RADAR_DARK, RADAR_BRIGHT = 1.5, 2.0
RADAR_CLEAR = 2.0  # and at least so many times the unevenness of the sea
CROSS_DEG = 4
RADAR_SLACK_M, RADAR_STEP_M = 60, 40
# The speed that the distance to the wake gives. Below so many metres a knot it says nothing.
LEAST_PER_KNOT, FASTEST_KN, CHECK_STEP_M = 20, 30, 25
SPEEDS_APART_KN, SPEEDS_APART = 4, 0.3  # or a share of the speed: more is a contradiction
CHECK_CLEAR = 1.25  # for a wake at any distance, which chance shows more often
CHECK_SHARE = 0.9  # of the clearest wake, for one that agrees with the speed


@dataclass(frozen=True)
class Wake:
    """From the stern to where it is lost, in pixels: column, row, column, row."""

    line: tuple[float, float, float, float]
    confidence: float


def find_wake(
    pixels: NDArray, column: float, row: float, pixel_m: float, length_m: float, heading: float
) -> Wake | None:
    """`pixels` is one picture of the ship and the sea around it. Land must be not a number."""
    level = np.nanmedian(pixels)
    uneven = 1.4826 * np.nanmedian(abs(pixels - level))
    pixels = np.minimum(pixels, level + 12 * uneven)  # so that a ship on the line does not win
    stern = 0.6 * length_m + 30
    turns = np.arange(0, 360.0)
    reach = Reach(stern, REACH_M, PIECE_M, BESIDE_M, pixel_m / 2, 0.5)
    contrast = _contrast(pixels, column, row, pixel_m, turns, reach)
    visible = contrast / max(level, 1)
    usual = np.nanmedian(contrast)
    contrast = contrast / (1.4826 * np.nanmedian(abs(contrast - usual)) + 1e-6)
    best, answer = CLEAR, None
    for off in range(-WAVERS_DEG, WAVERS_DEG + 1):
        turn = round(heading + 180 + off) % 360
        for count in range(SHORTEST, contrast.shape[1] + 1):
            pieces = contrast[turn, :count]
            if np.isnan(pieces).any():
                break
            value = pieces.mean() * np.sqrt(count)
            if value > best and (pieces > 1).mean() >= STEADY:
                best, answer = value, (turn, count)
    if answer is None:
        return None
    turn, count = answer
    if contrast[turn, 0] < FADES * contrast[turn, :count].mean() or visible[turn, 0] < VISIBLE:
        return None
    way = np.sin(np.radians(turn)) / pixel_m, -np.cos(np.radians(turn)) / pixel_m
    end = stern + count * PIECE_M
    line = tuple(float(v) for r in (stern, end) for v in (column + r * way[0], row + r * way[1]))
    return Wake(line, round(float(1 - np.exp(-best / CLEAR)), 2))


def find_tail(pixels: NDArray, column: float, row: float, heading: float) -> Wake | None:
    """The short wake of a small boat, which fades within a few pixels of it.

    `find_wake` needs 150 m of wake behind the stern. This one follows the brightness from the
    brightest pixel in both directions. A boat that sails has a tail that grows faint; a hull ends
    as sharply at the stern as at the bow.
    """
    x, y = int(column), int(row)
    near = pixels[max(0, y - 3) : y + 4, max(0, x - 3) : x + 4]
    if near.shape != (7, 7) or np.isnan(near).any():
        return None
    down, right = np.unravel_index(near.argmax(), near.shape)
    x, y = x - 3 + int(right), y - 3 + int(down)
    level = np.nanmedian(pixels)
    uneven = 1.4826 * np.nanmedian(abs(pixels - level))
    along = np.arange(-TAIL_BEFORE, TAIL_BEHIND, 0.5)
    middle = int(2 * TAIL_BEFORE)
    beside = np.array([-7, -6, -5, -4, -2, -1, -0.5, 0, 0.5, 1, 2, 4, 5, 6, 7])
    best, answer = TAIL_LONGER, None
    for off in range(-WAVERS_DEG - 4, WAVERS_DEG + 5, 2):
        turn = np.radians(heading + 180 + off)
        way = float(np.sin(turn)), float(-np.cos(turn))
        seen = _between(
            pixels,
            y + along * way[1] + beside[:, None] * way[0],
            x + along * way[0] - beside[:, None] * way[1],
        )
        if np.isnan(seen[:, middle]).any():
            continue
        sea = np.median(np.concatenate([seen[:4], seen[-4:]]), axis=0)
        contrast = seen[6:9].mean(axis=0) - sea
        widest = seen[4:11].max(axis=0) - sea  # the line may leave a long hull at its side
        peak = contrast[middle]
        ends = ~(contrast > max(4 * uneven, VISIBLE * level, 0.04 * peak))
        if ends[middle]:
            continue
        behind = int(np.argmax(ends[middle:])) or len(along) - middle
        before = int(np.argmax(ends[middle::-1])) or middle + 1
        fades = widest[middle + (behind - 1) // 2] <= TAIL_FADES * widest[middle]
        if fades and before <= 2 * TAIL_BOW + 1 and (behind - before) / 2 >= best:
            best, answer = (behind - before) / 2 + 0.01, (way, (behind - 1) / 2)
    if answer is None:
        return None
    way, end = answer
    line = tuple(float(v) for r in (1, end) for v in (x + 0.5 + r * way[0], y + 0.5 + r * way[1]))
    return Wake(line, round(float(1 - np.exp(-best / TAIL_LONGER)), 2))


def find_radar_wake(
    pixels: NDArray,
    column: float,
    row: float,
    pixel_m: float,
    heading: float,
    gap: tuple[float, float],
    track: float,
    both: bool = False,
) -> Wake | None:
    """`gap` is how far, in metres to the east and north, the wake begins from the ship.
    `track` is the direction of flight. A large ship has a bright cross along and across it.

    Land must be not a number. With `both`, a dark and a bright line must be there (WAK-9).
    """
    sea = _smooth(pixels)
    size = float(np.hypot(*gap))
    slack = RADAR_SLACK_M + 0.3 * size
    towards = (gap[0] / size, gap[1] / size) if size else (0.0, 1.0)
    found: dict[int, _Line] = {}
    for shift in np.arange(-slack, slack + 1, RADAR_STEP_M):
        x = column + (gap[0] + shift * towards[0]) / pixel_m
        y = row - (gap[1] + shift * towards[1]) / pixel_m
        for line in _radar_lines(sea, x, y, pixel_m, heading, track):
            if line.clear > max(1.0, found[line.sign].clear if line.sign in found else 0):
                found[line.sign] = line
    if not found or (both and len(found) < 2):
        return None
    return max(found.values(), key=lambda line: line.clear).wake(pixel_m)


def contradicts(
    pixels: NDArray,
    column: float,
    row: float,
    pixel_m: float,
    heading: float,
    speed: float,
    per_knot: float,
    track: float,
) -> Wake | None:
    """The wake that shows another speed than `speed`, if there is a clear one.

    A radar draws the ship `per_knot` metres along the track beside its wake for each knot. Here
    the wake is looked for at every distance, whatever the speed is said to be, because a search
    at the expected place alone would tend to agree.
    """
    if abs(per_knot) < LEAST_PER_KNOT:  # the ship sails along the track, and is hardly shifted
        return None
    sea = _smooth(pixels)
    way = np.sin(np.radians(track)) / pixel_m, -np.cos(np.radians(track)) / pixel_m
    apart = max(SPEEDS_APART_KN, SPEEDS_APART * speed)
    best, near = None, 0.0
    for shift in np.arange(0, FASTEST_KN * abs(per_knot), CHECK_STEP_M):
        along = np.copysign(shift, per_knot)
        x, y = column + along * way[0], row + along * way[1]
        for line in _radar_lines(sea, x, y, pixel_m, heading, track):
            if best is None or line.clear > best.clear:
                best = line
            if abs(shift / abs(per_knot) - speed) <= apart:
                near = max(near, line.clear)
    if best is None or best.clear < CHECK_CLEAR or near >= max(1.0, CHECK_SHARE * best.clear):
        return None
    return best.wake(pixel_m)


@dataclass(frozen=True)
class _Line:
    """The clearest dark or bright line that leads backwards from one place."""

    clear: float  # 1 is just enough
    sign: int
    x: float
    y: float
    turn: float
    pieces: NDArray

    def wake(self, pixel_m: float) -> Wake:
        count = RADAR_PIECES
        while (
            count < len(self.pieces) and self.pieces[count] > self.pieces[:RADAR_PIECES].mean() / 2
        ):
            count += 1
        turn = np.radians(self.turn)
        way = np.sin(turn) / pixel_m, -np.cos(turn) / pixel_m
        end = RADAR.start_m + count * RADAR.piece_m
        line = tuple(float(v) for r in (0, end) for v in (self.x + r * way[0], self.y + r * way[1]))
        return Wake(line, round(float(1 - np.exp(-1.2 * self.clear)), 2))


def _radar_lines(
    sea: NDArray, x: float, y: float, pixel_m: float, heading: float, track: float
) -> Iterator[_Line]:
    # Close together behind the ship. The others only tell how uneven the sea is.
    turns = np.arange(0, 360, 2.0)
    aft = abs((turns - heading) % 360 - 180) <= WAVERS_DEG
    turns, aft = turns[aft | (turns % 8 == 0)], aft[aft | (turns % 8 == 0)]
    cross = abs((turns - track + 45) % 90 - 45) <= CROSS_DEG
    contrast = _contrast(sea, x, y, pixel_m, turns, RADAR)
    value = contrast[:, :RADAR_PIECES].mean(axis=1) * np.sqrt(RADAR_PIECES)
    if np.isnan(value).mean() > 0.5:
        return
    uneven = 1.4826 * np.nanmedian(abs(value - np.nanmedian(value)))
    for sign, least in ((-1, RADAR_DARK), (1, RADAR_BRIGHT)):
        seen = np.where(aft & ~(cross & (sign > 0)), sign * value, np.nan)
        clear = seen / max(least, RADAR_CLEAR * uneven)
        if not np.isnan(clear).all():
            turn = int(np.nanargmax(clear))
            yield _Line(float(clear[turn]), sign, x, y, float(turns[turn]), sign * contrast[turn])


def _smooth(pixels: NDArray) -> NDArray:
    """Radar brightness on an even scale, with less grain, and no ship that outshines the sea."""
    with np.errstate(divide="ignore"):
        levels = np.where(pixels > 0, np.log(pixels), np.nan)
    usual = np.nanmedian(levels)
    levels = (levels - usual) / (1.4826 * np.nanmedian(abs(levels - usual)) + 1e-6)
    wide = np.pad(np.clip(levels, -3, 2), 1, mode="edge")
    rows, columns = pixels.shape
    return sum(wide[y : y + rows, x : x + columns] for y in range(3) for x in range(3)) / 9


def _contrast(
    pixels: NDArray, column: float, row: float, pixel_m: float, turns: NDArray, reach: Reach
) -> NDArray:
    """How much brighter each piece of each line is than the sea on both sides."""
    along = np.arange(reach.start_m, reach.start_m + reach.length_m, reach.step * pixel_m)
    side = np.arange(*reach.beside_m, pixel_m)
    middle = np.arange(-1, 2) * reach.half_m
    beside = np.concatenate([-side, middle, side])
    sin, cos = np.sin(np.radians(turns)), np.cos(np.radians(turns))
    east = np.multiply.outer(sin, along)[..., None] + np.multiply.outer(cos, beside)[:, None]
    north = np.multiply.outer(cos, along)[..., None] - np.multiply.outer(sin, beside)[:, None]
    seen = _between(pixels, row - 0.5 - north / pixel_m, column - 0.5 + east / pixel_m)
    count = int(reach.length_m // reach.piece_m)
    steps = len(along) // count
    seen = seen[:, : count * steps].reshape(len(turns), count, steps, -1)
    left, right = seen[..., : len(side)], seen[..., -len(side) :]
    sea = (np.median(left, axis=(2, 3)) + np.median(right, axis=(2, 3))) / 2
    return seen[..., len(side) : -len(side)].mean(axis=(2, 3)) - sea


def _between(pixels: NDArray, rows: NDArray, columns: NDArray) -> NDArray:
    """The brightness between four pixels. Not a number outside the picture."""
    inside = (rows >= 0) & (columns >= 0)
    inside &= (rows < pixels.shape[0] - 1) & (columns < pixels.shape[1] - 1)
    rows, columns = np.where(inside, rows, 0), np.where(inside, columns, 0)
    y, x = rows.astype(int), columns.astype(int)
    down, right = rows - y, columns - x
    upper = pixels[y, x] * (1 - right) + pixels[y, x + 1] * right
    lower = pixels[y + 1, x] * (1 - right) + pixels[y + 1, x + 1] * right
    return np.where(inside, upper * (1 - down) + lower * down, np.nan)
