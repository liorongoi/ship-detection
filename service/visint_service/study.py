"""One study of an area: from the targets of all images to numbers, sentences and checks."""

from __future__ import annotations

import itertools
import math
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

import numpy as np
import pyproj
from numpy.typing import NDArray
from rasterio.features import rasterize, shapes
from rasterio.transform import from_origin
from visint_contracts.api import (
    Accuracy,
    AccuracyPair,
    Bar,
    Finding,
    Gaps,
    Insights,
    InsightsGrid,
    InsightsImage,
    InsightsLane,
    InsightsPlace,
    OddTarget,
    SelfCheck,
)
from visint_worker.align import HALF, mercator
from visint_worker.area import inside
from visint_worker.land import METRES_PER_DEGREE, LandMap
from visint_worker.radar import Radar

from . import patterns
from .areas import _around
from .jobs import JobProblem

if TYPE_CHECKING:
    from .insights import InsightsMaker, Look

Numbers = NDArray[np.float64]
Mask = NDArray[np.bool_]
MOST_CELLS = 160  # along the longer side of the map
CELLS_M = (25, 50, 100, 200, 250, 500, 1000, 2000, 5000)
SMALL_M = 20_000.0  # a port or a roadstead: its map is finer and counts targets on 1 km²
REACH_M = (150.0, 1000.0)  # the soft edge of the crowding map, in the smallest and in large areas
SPOT_M = 75.0  # the same spot in several images
SIDE_BY_SIDE_M = 200.0
ALONE_M = 3000.0
LONG_M = 50.0  # targets that all three kinds of satellite see
REFERENCES = 2  # optical images with which each radar image is compared
ENOUGH_SEEN = 0.5  # of the area, for an image to count in a comparison of days
WINDS = (
    "north", "north-north-east", "north-east", "east-north-east", "east", "east-south-east",
    "south-east", "south-south-east", "south", "south-south-west", "south-west",
    "west-south-west", "west", "west-north-west", "north-west", "north-north-west",
)  # fmt: skip
# What an unusual target is judged by.
RESTS_ON = {
    "against_lane": "traffic", "same_spot": "standing", "alone": "spacing", "side_by_side": "spacing",
}  # fmt: skip
EARTH = pyproj.Geod(ellps="WGS84")


def wind(course: float) -> str:
    return WINDS[round(course / 22.5) % 16]


def many(count: int, one: str, more: str | None = None) -> str:
    return f"{count:,} {one if count == 1 else more or one + 's'}"


def km(metres: float) -> str:
    return f"{metres:.0f} m" if metres < 1000 else f"{metres / 1000:.1f} km"


def middle(values: Numbers, least: int = 5) -> float | None:
    """The median of what is known, or nothing if too little is."""
    known = values[~np.isnan(values)]
    return float(np.median(known)) if len(known) >= least else None


def place_name(lon: float, lat: float) -> str:
    return f"{abs(lat):.3f}° {'S' if lat < 0 else 'N'}, {abs(lon):.3f}° {'W' if lon < 0 else 'E'}"


@dataclass(frozen=True)
class Targets:
    """The targets of all images in columns. Numbers that are not known are nan."""

    id: NDArray[Any]
    look: NDArray[np.int64]
    lon: Numbers
    lat: Numbers
    moving: Mask
    course: Numbers
    speed: Numbers
    length: Numbers
    kind: NDArray[Any]
    shore: Mask
    ais: NDArray[Any]
    unsure: Mask  # a moving target of a radar image whose own shift cannot be worked out
    x: Numbers
    y: Numbers

    def only(self, which: NDArray) -> Targets:
        return replace(self, **{name: value[which] for name, value in vars(self).items()})

    def __len__(self) -> int:
        return len(self.id)


class Study:
    def __init__(self, maker: InsightsMaker, looks: list[Look], rows: list[list], left_out) -> None:
        self.maker, self.looks, self.left_out = maker, looks, left_out
        self.where, self.motion = maker.where, maker.motion
        self.kind = "standing " if self.motion else ""  # what those that lie still are called
        self.radar = [i for i, look in enumerate(looks) if look.radar]
        self.optical = [i for i, look in enumerate(looks) if not look.radar]
        self.basis = (
            "both" if self.radar and self.optical else "repeat" if len(looks) > 1 else "single"
        )
        self._lay_grid()
        self._accuracy()
        self._targets(rows)

    # ---- where it looks ----

    def shared(self, lon: Numbers, lat: Numbers) -> Mask:
        """Places that count: seen by radar and by optical images, or by two of one kind."""
        seen = [look.seen(lon, lat) for look in self.looks]
        return self._shared(seen, np.shape(lon))

    def _shared(self, seen: Sequence[Mask], shape: tuple[int, ...]) -> Mask:
        def times(which: Iterable[int]) -> NDArray[np.int64]:
            return sum((seen[i].astype(int) for i in which), np.zeros(shape, int))

        if self.basis == "both":
            return (times(self.radar) > 0) & (times(self.optical) > 0)
        return times(range(len(seen))) >= (2 if self.basis == "repeat" else 1)

    def _lay_grid(self) -> None:
        """Cells on the map's own grid, and for each image the ground that it shows."""
        boxes = [look.reach() for look in self.looks]

        def around(which: list[int]) -> tuple[float, float, float, float]:
            lows, highs = zip(*[(boxes[i][:2], boxes[i][2:]) for i in which], strict=True)
            return (*np.min(lows, axis=0), *np.max(highs, axis=0))

        if self.basis == "both":
            a, b = around(self.radar), around(self.optical)
            box = (max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3]))
        else:
            box = around(list(range(len(self.looks))))
        nothing = JobProblem("These images show no place together. Choose others, or another area.")
        if box[0] >= box[2] or box[1] >= box[3]:
            raise nothing
        lon0, lat0 = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
        self.middle = (float(lon0), float(lat0))
        self.flat = pyproj.Transformer.from_crs(
            4326, f"+proj=tmerc +lat_0={lat0} +lon_0={lon0} +ellps=WGS84 +units=m", always_xy=True
        )
        (left, bottom), (right, top) = mercator(*box[:2]), mercator(*box[2:])
        self.shrink = math.cos(math.radians(lat0))  # the map's metres to real ones
        size = max(right - left, top - bottom) * self.shrink
        self.cell = next((c for c in CELLS_M if size / c <= MOST_CELLS), CELLS_M[-1])
        # In a port of 3 km, a soft edge of 1 km would leave a single blob.
        low, high = REACH_M
        soft = min(high, max(low, round(size / SMALL_M * high / 50) * 50))
        self.reach = max(soft, 1.5 * self.cell)
        self.near = 1.5 * soft  # "a target nearby", for how often a place is occupied
        self.per_km2 = 1 if size < SMALL_M else 1000
        self.unit = f"{self.per_km2:,} km²"
        step = self.cell / self.shrink
        columns, rows = (
            max(2, math.ceil((right - left) / step)),
            max(2, math.ceil((top - bottom) / step)),
        )
        self.place = from_origin(left, top, step, step)
        across = left + (np.arange(columns) + 0.5) * step
        down = top - (np.arange(rows) + 0.5) * step
        self.across, self.down = across * self.shrink, down * self.shrink
        lons = across / HALF * 180
        lats = np.degrees(2 * np.arctan(np.exp(down / HALF * math.pi)) - math.pi / 2)
        self.lon, self.lat = np.meshgrid(lons, lats)
        cell_km2 = (self.cell / 1000 * np.cos(np.radians(self.lat)) / self.shrink) ** 2
        self.ground = self._ground() * cell_km2
        self.seen = [self._raster(look) for look in self.looks]
        self.joint = self._shared(self.seen, self.lon.shape)
        self.times = sum(s.astype(int) for s in self.seen) * self.joint
        if not (self.ground * self.joint).any():
            raise nothing

    def _raster(self, look: Look) -> Mask:
        """Cells whose middle an image shows. `Look.seen` answers the same in another way."""

        def drawn(polygons: list) -> Mask:
            shapes = [
                (
                    {
                        "type": "Polygon",
                        "coordinates": [[mercator(*p[:2]) for p in r] for r in rings],
                    },
                    1,
                )
                for rings in polygons
            ]
            return rasterize(shapes, self.lon.shape, transform=self.place, dtype="uint8") > 0

        found = drawn([[look.ring]])
        for area in look.areas:
            found &= drawn([[area]])
        if look.hidden:
            found &= ~drawn(look.hidden)
        return found

    def _ground(self) -> Numbers:
        """The share of each cell where targets can be: water, land or all of it, as `where` says.

        Without a coastline package everything counts.
        """
        self.coast_known = True
        if self.where == "anywhere":
            return np.ones(self.lon.shape)
        parts = 4
        step = self.cell / parts
        lon0, lat0 = self.middle
        wide = METRES_PER_DEGREE * math.cos(math.radians(lat0))
        reach = (
            step
            + self.cell
            + max(abs(self.lon - lon0).max() * wide, abs(self.lat - lat0).max() * METRES_PER_DEGREE)
        )
        land = LandMap(self.maker.area / "land")
        try:
            grid = land.grid(lon0, lat0, reach, step)
        except KeyError:
            self.coast_known = False
            return np.ones(self.lon.shape)
        finally:
            land.close()
        offsets = (np.arange(parts) + 0.5) / parts - 0.5
        total = np.zeros(self.lon.shape)
        for a in offsets:
            for b in offsets:
                east = (self.lon - lon0) * wide + a * self.cell
                south = (lat0 - self.lat) * METRES_PER_DEGREE + b * self.cell
                row = np.clip(np.rint((south + reach) / step).astype(int), 0, len(grid) - 1)
                column = np.clip(np.rint((east + reach) / step).astype(int), 0, len(grid) - 1)
                total += ~grid[row, column]
        water = total / parts**2
        return water if self.where == "sea" else 1 - water

    # ---- how well the images lie on each other ----

    def _accuracy(self) -> None:
        """Measures it, and finds how far to move the targets of each radar image."""
        looks = self.looks
        # The optical images that show the most of the area serve as a rule.
        shown = {
            i: float((self.ground * self.joint)[self.seen[i]].sum()) for i in range(len(looks))
        }
        rules = sorted(self.optical, key=lambda i: (-shown[i], i))[:REFERENCES]
        radars = sorted(self.radar, key=lambda i: (-shown[i], i))
        pairs = [(rules[0], i) for i in self.optical if i != rules[0]] if rules else []
        pairs += [(rule, i) for i in self.radar for rule in rules]
        pairs += [(radars[0], i) for i in radars[1:]]
        answers = self.maker.compared([(looks[a], looks[b]) for a, b in pairs], self.middle)
        records, sizes = [], {}
        measured: dict[tuple[int, int], tuple[float, float]] = {}
        for a, b in pairs:
            found = answers.get((looks[a].id, looks[b].id))
            kinds = {looks[a].radar, looks[b].radar}
            kind = (
                "optical-radar"
                if len(kinds) > 1
                else "radar-radar"
                if looks[a].radar
                else "optical-optical"
            )
            if found and found["good"]:
                measured[a, b] = found["east_m"], found["north_m"]
                sizes.setdefault(kind, []).append(math.hypot(found["east_m"], found["north_m"]))
            names = {
                n: round(found[n], 1) if found else None for n in ("east_m", "north_m", "doubt_m")
            }
            records.append(
                AccuracyPair(
                    first=looks[a].id, second=looks[b].id, kind=kind, **names,
                    squares=found["squares"] if found else 0, good=bool(found and found["good"]),
                )
            )  # fmt: skip
        self.shift: dict[int, tuple[float, float]] = {}
        apart = []
        for i in self.radar:
            seen = []
            for rule in rules:
                # Each rule has a small error of its own, which is known from its own pair.
                own = (0.0, 0.0) if rule == rules[0] else measured.get((rules[0], rule))
                if (rule, i) in measured and own:
                    east, north = measured[rule, i]
                    seen.append((east + own[0], north + own[1]))
            if len(seen) > 1:
                apart.append(math.dist(*seen))
            if seen:
                self.shift[i] = tuple(np.mean(seen, axis=0).tolist())
        self.accuracy = Accuracy(
            pairs=records,
            typical_m={kind: round(float(np.median(v)), 1) for kind, v in sizes.items()},
            corrected={
                looks[i].id: (round(-e, 1), round(-n, 1)) for i, (e, n) in self.shift.items()
            },
            not_measured=[looks[i].id for i in self.radar if i not in self.shift] if rules else [],
            disagreement_m=round(max(apart), 1) if apart else None,
        )

    # ---- the targets ----

    def _targets(self, rows: list[list]) -> None:
        columns: dict[str, list] = {
            name: [] for name in Targets.__dataclass_fields__ if name not in "xy"
        }
        for number, (look, targets) in enumerate(zip(self.looks, rows, strict=True)):
            radar = (
                Radar.of(look.ring, look.ascending)
                if look.radar and look.ascending is not None
                else None
            )
            for target in targets:
                lon, lat, unsure = target["lon"], target["lat"], False
                moving = self.motion and target["motion"] == "moving"
                if look.radar:
                    east, north = (-v for v in self.shift.get(number, (0.0, 0.0)))
                    known = target["speed_kn"] is not None and target["heading_deg"] is not None
                    if moving and radar and known:
                        # A radar draws a moving target too far along the track of the satellite.
                        ahead = radar.shift(lon, lat, target["speed_kn"], target["heading_deg"])
                        east -= ahead * math.sin(math.radians(radar.track))
                        north -= ahead * math.cos(math.radians(radar.track))
                    unsure = moving and not (radar and known)
                    lat += north / METRES_PER_DEGREE
                    lon += east / (METRES_PER_DEGREE * math.cos(math.radians(lat)))
                for name, value in {
                    "id": target["id"], "look": number, "lon": lon, "lat": lat, "moving": moving,
                    "course": target["heading_deg"], "speed": target["speed_kn"],
                    "length": target["length_m"], "kind": target["target_type"] or "",
                    "shore": "near_shore" in target["flags"].split(";"),
                    "ais": target["ais_status"] or "", "unsure": unsure,
                }.items():  # fmt: skip
                    columns[name].append(value)
        kinds = {"id": object, "kind": object, "ais": object, "look": int, "moving": bool,
                 "shore": bool, "unsure": bool}  # fmt: skip
        arrays = {n: np.array([math.nan if v is None else v for v in values], kinds.get(n, float))
                  for n, values in columns.items()}  # fmt: skip
        x, y = (
            self.flat.transform(arrays["lon"], arrays["lat"])
            if columns["id"]
            else (np.zeros(0),) * 2
        )
        every = Targets(**arrays, x=np.asarray(x), y=np.asarray(y))
        counts = self.shared(every.lon, every.lat)
        for number, look in enumerate(self.looks):
            mine = every.look == number
            counts[mine] &= look.seen(every.lon[mine], every.lat[mine])
        self.every, self.targets = every, every.only(counts)
        # A course is needed for all that follows. A drawn target may have none.
        self.moving = self.targets.only(self.targets.moving & ~np.isnan(self.targets.course))
        self.standing = self.targets.only(~self.targets.moving)

    # ---- maps ----

    def _maps(self) -> None:
        exposure = self.ground * self.times

        def where(targets: Targets) -> tuple[Numbers, Numbers]:
            at = [mercator(lon, lat) for lon, lat in zip(targets.lon, targets.lat, strict=True)]
            return tuple(np.array(at).reshape(-1, 2).T * self.shrink)

        shown = self.joint & (self.ground > 0.05 * self.ground.max())

        def crowd(targets: Targets) -> Numbers:
            found = patterns.crowding(*where(targets), self.across, self.down, exposure, self.reach)
            return np.where(shown, found * self.per_km2, np.nan)

        self.crowd = {
            "all": crowd(self.targets),
            "moving": crowd(self.targets.only(self.targets.moving)),
            "standing": crowd(self.standing),
        }
        x, y = where(self.targets)
        near = np.zeros(self.lon.shape)
        for number, seen in enumerate(self.seen):
            here = self.targets.look == number
            some = np.zeros(self.lon.shape, bool)
            for target_x, target_y in zip(x[here], y[here], strict=True):
                some |= np.hypot(self.across - target_x, self.down[:, None] - target_y) <= self.near
            near += some & seen
        with np.errstate(invalid="ignore", divide="ignore"):
            self.crowd["occupied"] = np.where(shown, near / self.times, np.nan)
        self.crowd["seen"] = np.where(shown, self.times, np.nan)

    def _grid(self) -> InsightsGrid:
        digits = {"all": 2, "moving": 2, "standing": 2, "occupied": 2, "seen": 0}

        def flat(name: str) -> list[float | None]:
            values = np.round(self.crowd[name], digits[name]).ravel().tolist()
            return [None if v != v else v for v in values]  # nan is the only number unlike itself

        rows, columns = self.lon.shape
        west, north = self._degrees(self.place @ (0, 0))
        east, south = self._degrees(self.place @ (columns, rows))
        return InsightsGrid(
            west=west, south=south, east=east, north=north, columns=columns, rows=rows,
            cell_m=self.cell, **{name: flat(name) for name in digits},
        )  # fmt: skip

    @staticmethod
    def _degrees(at: tuple[float, float]) -> tuple[float, float]:
        lat = math.degrees(2 * math.atan(math.exp(at[1] / HALF * math.pi)) - math.pi / 2)
        return at[0] / HALF * 180, lat

    def _lonlat(self, line: Numbers) -> list[tuple[float, float]]:
        lon, lat = self.flat.transform(line[:, 0], line[:, 1], direction="INVERSE")
        return [(round(a, 5), round(b, 5)) for a, b in zip(lon.tolist(), lat.tolist(), strict=True)]

    # ---- the images one by one ----

    def _images(self) -> list[InsightsImage]:
        whole = float((self.ground * self.joint).sum())
        found = []
        for number, look in enumerate(self.looks):
            mine = self.targets.only(self.targets.look == number)
            seen = float((self.ground * self.joint)[self.seen[number]].sum())
            hours = (look.time.hour + look.time.minute / 60 + self.middle[0] / 15) % 24
            minutes = round(hours * 60) % 1440
            found.append(
                InsightsImage(
                    id=look.id,
                    time_utc=look.time,
                    clock=f"{minutes // 60:02}:{minutes % 60:02}",
                    satellite=look.satellite,
                    seen_km2=round(seen, 1),
                    seen_share=round(seen / whole, 3),
                    targets=len(mine),
                    moving=int(mine.moving.sum()),
                    standing=int((~mine.moving).sum()),
                    density=round(len(mine) / seen * self.per_km2, 1)
                    if seen / whole >= 0.1
                    else None,
                )
            )
        return found

    # ---- lanes ----

    def _lanes(self) -> None:
        m = self.moving
        self.least = patterns.least_by_chance(m.x, m.y) if len(m) >= 2 else patterns.LEAST_IN_LANE
        self.found = patterns.lanes(m.x, m.y, m.course, m.look, self.least)
        # A lane is clear only if it does not hang on a single image.
        firm = [True] * len(self.found)
        days = np.unique(m.look)
        for number in days:
            left = np.nonzero(m.look != number)[0]
            least = max(4, self.least * (len(days) - 1) / len(days))
            again = patterns.lanes(m.x[left], m.y[left], m.course[left], m.look[left], least)
            groups = [set(left[lane.members].tolist()) for lane in again]
            for i, lane in enumerate(self.found):
                own = {n for n in lane.members.tolist() if m.look[n] != number}
                firm[i] &= any(len(own & group) >= 0.5 * len(own) for group in groups)
        self.lanes = [
            self._lane(i, lane, firm[i] and len(np.unique(m.look[lane.members])) >= 3)
            for i, lane in enumerate(self.found)
        ]

    def _lane(self, number: int, lane: patterns.Lane, firm: bool) -> InsightsLane:
        m = self.moving.only(lane.members)
        shown = self._shown(lane)
        speed = middle(m.speed)
        day = low = high = None
        if firm and speed and len(m) >= 8:  # what is only possible gives no numbers for a day
            # Targets on each kilometre at one moment, times the kilometres that pass in a day.
            passing = speed * 1.852 * 24 / (float(shown.sum()) * lane.length_m / 1000)
            low, high = (round(v * passing, 1) for v in patterns.poisson_range(len(m)))
            day = round(len(m) * passing, 1)
        gaps = []
        for look in np.unique(m.look):
            gaps += np.diff(np.sort(lane.along[m.look == look])).tolist()
        return InsightsLane(
            name=f"Lane {chr(65 + number % 26)}{number // 26 or ''}",
            strength="clear" if firm else "possible",
            course_deg=round(lane.course, 0) % 360,
            towards=wind(lane.course),
            length_km=round(lane.length_m / 1000, 1),
            width_km=round(lane.width_m / 1000, 1),
            targets=len(m),
            images=len(np.unique(m.look)),
            images_seen=int((shown >= 0.5).sum()),
            speed_kn=None if speed is None else round(speed, 1),
            speeds_known=int((~np.isnan(m.speed)).sum()),
            length_m=None if (long := middle(m.length)) is None else round(long),
            a_day=day,
            a_day_low=low,
            a_day_high=high,
            gap_km=round(float(np.median(gaps)) / 1000, 1) if len(gaps) >= 3 else None,
            gaps=len(gaps),
            line=self._lonlat(lane.line),
        )

    # ---- places where targets stand ----

    def _places(self) -> None:
        s = self.standing
        # One target at a time at one spot is told as a spot, not as a place where targets gather.
        self.groups = [
            members
            for members in patterns.places(s.x, s.y, s.look)
            if np.bincount(s.look[members]).max() >= 2
        ]
        gap, _ = patterns.nearest(s.x, s.y, s.look)
        self.places, self.outlines = [], []
        for number, members in enumerate(self.groups):
            here = s.only(members)
            corners = [
                (x + 400 * math.cos(a), y + 400 * math.sin(a))
                for x, y in zip(here.x, here.y, strict=True)
                for a in np.linspace(0, 2 * math.pi, 9)[:-1]
            ]
            outline = np.array(_around(corners))
            self.outlines.append(self._lonlat(np.concatenate([outline, outline[:1]])))
            lon, lat = float(np.median(here.lon)), float(np.median(here.lat))
            shown = [
                i for i, look in enumerate(self.looks)
                if look.seen(here.lon, here.lat).mean() >= 0.5
            ]  # fmt: skip
            counts = [int((here.look == i).sum()) for i in shown] or [0]
            near = gap[members]
            self.places.append(
                InsightsPlace(
                    name=f"Place {number + 1}",
                    lon=round(lon, 5),
                    lat=round(lat, 5),
                    near_shore=bool(here.shore.mean() > 0.5),
                    targets=len(here),
                    images=len(np.unique(here.look)),
                    images_seen=len(shown),
                    at_once=round(float(np.mean(counts)), 1),
                    least=min(counts),
                    most=max(counts),
                    length_m=None if (long := middle(here.length)) is None else round(long),
                    gap_m=None if (g := middle(near)) is None else round(g),
                )
            )

    # ---- distances ----

    @staticmethod
    def _gaps(targets: Targets) -> tuple[Gaps | None, Numbers, NDArray[np.int64]]:
        away, other = patterns.nearest(targets.x, targets.y, targets.look)
        known = away[~np.isnan(away)]
        if len(known) < 5:
            return None, away, other
        edges = [0, 500, 1000, 2000, 3000, 5000, 10_000, math.inf]
        names = ["below 0.5", "0.5 to 1", "1 to 2", "2 to 3", "3 to 5", "5 to 10", "above 10"]
        counts = np.histogram(known, edges)[0]
        low, half, high = np.percentile(known, [10, 50, 90])
        gaps = Gaps(
            count=len(known), smallest=round(float(known.min())), low=round(low), middle=round(half),
            high=round(high),
            bars=[Bar(name=f"{n} km", value=int(c)) for n, c in zip(names, counts, strict=True)],
        )  # fmt: skip
        return gaps, away, other

    # ---- targets that do not fit ----

    def _odd(self) -> list[OddTarget]:
        found: list[OddTarget] = []

        def add(targets: Targets, i: int, why: str, about: str) -> None:
            found.append(
                OddTarget(
                    target_id=targets.id[i], image_id=self.looks[targets.look[i]].id,
                    lon=round(float(targets.lon[i]), 5), lat=round(float(targets.lat[i]), 5),
                    why=why, about=about,
                )
            )  # fmt: skip

        m, s = self.moving, self.standing
        fits = np.zeros(len(m), bool)
        for lane in self.found:
            fits[lane.members] = True
            # Two lanes can overlap. A target that goes the way of one is not against the other.
            fits |= lane.holds(m.x, m.y) & (patterns.apart(m.course, lane.course) <= 45)
        for lane, record in zip(self.found, self.lanes, strict=True):
            against = lane.holds(m.x, m.y) & (patterns.apart(m.course, lane.course) >= 135) & ~fits
            for i in np.nonzero(against)[0]:
                add(
                    m,
                    i,
                    "against_lane",
                    f"heads {m.course[i]:.0f}° in {record.name}, where targets head {record.course_deg:.0f}°",
                )
        self.spots = []
        for spot in patterns.same_spots(s.x, s.y, s.look, SPOT_M, 3):
            here = s.only(spot)
            shown = sum(bool(look.seen(here.lon[:1], here.lat[:1])[0]) for look in self.looks)
            times = len(np.unique(here.look))
            if times >= 0.6 * shown:
                self.spots.append((here, times, shown))
                add(
                    s,
                    spot[0],
                    "same_spot",
                    f"something stands within {SPOT_M:.0f} m of this spot in {times} of {shown} images",
                )
        for i in range(len(s)):
            away = np.hypot(s.x - s.x[i], s.y - s.y[i])
            away[i] = math.inf
            if not s.shore[i] and away.min(initial=math.inf) > ALONE_M:
                add(
                    s,
                    i,
                    "alone",
                    f"lies with no other {self.kind}target within {ALONE_M / 1000:.0f} km in any image",
                )
        every = self.targets.only(~self.targets.shore)
        away, other = patterns.nearest(every.x, every.y, every.look)
        for i in np.nonzero(away <= SIDE_BY_SIDE_M)[0]:
            if other[other[i]] != i or i < other[i]:
                add(every, i, "side_by_side", f"{away[i]:.0f} m from the middle of another target")
        return found

    # ---- everything twice ----

    def _checks(self) -> tuple[list[SelfCheck], set[str]]:
        """Works the main numbers out again in another way, and names the topics and lanes that failed."""
        checks, failed = [], set()

        def check(
            what: str, first: float, second: float, most: float, topics: str, unit: str = ""
        ) -> None:
            """`most` is how far they may differ, as a share of the larger one."""
            passed = abs(first - second) <= most * max(abs(first), abs(second), 1e-9)
            texts = [
                "other for single targets"
                if math.isnan(v)
                else f"{v:,.0f}{unit}"
                if abs(v) >= 100 or v == int(v)
                else f"{v:,.2f}{unit}"
                for v in (first, second)
            ]
            checks.append(SelfCheck(what=what, first=texts[0], second=texts[1], passed=passed))
            if not passed:
                failed.update(topics.split(", "))

        everything = "area, crowding, traffic, standing, spacing, time, targets"
        targets = self.targets
        # Which targets count: again one by one, with the point test of the detector.
        again = 0
        for look, lon, lat in zip(
            self.every.look.tolist(), self.every.lon.tolist(), self.every.lat.tolist(), strict=True
        ):
            seen = [_slowly_seen(one, lon, lat) for one in self.looks]
            kinds = {one.radar for one, yes in zip(self.looks, seen, strict=True) if yes}
            shared = {"both": len(kinds) == 2, "repeat": sum(seen) >= 2, "single": any(seen)}
            again += seen[look] and shared[self.basis]
        check(
            "Targets inside the area, counted by columns and one by one",
            len(targets),
            again,
            0,
            everything,
        )

        # How large the area is: again from random places.
        dice = np.random.default_rng(2)
        rows, columns = self.lon.shape
        west, north = self._degrees(self.place @ (0, 0))
        east, south = self._degrees(self.place @ (columns, rows))
        sines = np.sin(np.radians([south, north]))
        lon = dice.uniform(west, east, 10_000)
        lat = np.degrees(np.arcsin(dice.uniform(*sines, len(lon))))  # evenly over the globe
        hit = self.shared(lon, lat)
        if self.coast_known and self.where != "anywhere":
            hit[hit] = self._on_land(lon[hit], lat[hit]) == (self.where == "land")
        # Random places hit an area only about right, and the less so the smaller it is.
        luck = math.sqrt((1 - hit.mean()) / max(1, hit.sum()))
        whole = (6371.0088**2) * math.radians(east - west) * float(sines[1] - sines[0])
        ground = float((self.ground * self.joint).sum())
        check(
            "Size of the area, from the grid and from 10,000 random places",
            ground,
            whole * hit.mean(),
            0.03 + 4 * luck,
            "area, crowding, time",
            " km²",
        )

        # Distances: again along the curved earth, target by target.
        for targets_here, name in ((self.moving, "moving "), (self.standing, self.kind)):
            gaps, away, _ = self._gaps(targets_here)
            if gaps is None:
                continue
            slow = []
            for i in range(len(targets_here)):
                others = [
                    j for j in np.nonzero(targets_here.look == targets_here.look[i])[0] if j != i
                ]
                if others:
                    here = (
                        np.full(len(others), targets_here.lon[i]),
                        np.full(len(others), targets_here.lat[i]),
                    )
                    slow.append(
                        min(EARTH.inv(*here, targets_here.lon[others], targets_here.lat[others])[2])
                    )
            worst = np.abs(np.array(slow) - away[~np.isnan(away)])
            same = float(np.median(slow)) if worst.max() <= 0.01 * max(slow) + 5 else math.nan
            check(f"Median distance between {name}targets, on a flat map and on the curved earth",
                  gaps.middle, same, 0.01, "spacing", " m")  # fmt: skip

        # The heat map must give back the number of targets that went into it.
        expected = np.nansum(self.crowd["all"] / self.per_km2 * self.ground * self.times)
        if len(targets) >= 10:
            check(
                "Targets in the crowding map, added up, and targets counted",
                float(expected),
                len(targets),
                0.15,
                "crowding",
            )

        # Lanes: again from the positions in degrees, for the targets that made them.
        for lane, record in zip(self.found, self.lanes, strict=True):
            m = self.moving.only(lane.members)
            near = [
                _from_line(record.line, lon, lat) for lon, lat in zip(m.lon, m.lat, strict=True)
            ]
            limit = max(-lane.sides[0], lane.sides[1]) + 60
            share = float(np.mean(np.array(near) <= limit))
            towards = float((patterns.apart(m.course, _bearing(record.line)) <= 45).mean())
            passed = share >= 0.7 and towards >= 0.8  # the width holds four in five
            checks.append(
                SelfCheck(
                    what=f"{record.name}: its targets lie along the line and head along it",
                    first=f"{share:.0%} lie along it", second=f"{towards:.0%} head along it", passed=passed,
                )
            )  # fmt: skip
            if not passed:
                failed.add(record.name)
            if record.a_day:
                # Again image by image, with the time each target needs for the whole lane.
                hours = lane.length_m / 1852 / m.speed[~np.isnan(m.speed)]
                shown = self._shown(lane)
                at_once = [(m.look == i).sum() / part for i, part in enumerate(shown) if part > 0.5]
                check(
                    f"{record.name}: targets a day, from all targets together and image by image",
                    record.a_day,
                    float(np.mean(at_once) * np.mean(24 / hours)),
                    0.3,
                    record.name,
                )
            if record.gap_km:
                # Again on the curved earth, as steps away from a place far behind the lane.
                back = _bearing(record.line) + 180
                far = EARTH.fwd(*record.line[0], back, 200_000)[:2]
                away = EARTH.inv(*(np.full(len(m), v) for v in far), m.lon, m.lat)[2]
                steps = [np.diff(np.sort(away[m.look == i])) for i in np.unique(m.look)]
                check(
                    f"{record.name}: distance to the next target, along the lane and on the curved earth",
                    record.gap_km * 1000,
                    float(np.median(np.concatenate(steps))),
                    0.15,
                    record.name,
                    " m",
                )

        # Places where targets lie: again with the point test, inside the outline on the map.
        if self.places:
            within = sum(
                inside(lon, lat, outline)
                for members, outline in zip(self.groups, self.outlines, strict=True)
                for here in [self.standing.only(members)]
                for lon, lat in zip(here.lon.tolist(), here.lat.tolist(), strict=True)
            )
            check(
                "Targets in the places where many lie, by group and by outline",
                sum(place.targets for place in self.places),
                within,
                0,
                "standing",
            )
        return checks, failed

    def _shown(self, lane: patterns.Lane) -> Numbers:
        """The share of a lane that each image shows."""
        steps = np.linspace(0, lane.length_m, 50)
        ends, _ = lane.position(lane.line[:, 0], lane.line[:, 1])
        points = np.stack([np.interp(steps, ends, lane.line[:, k]) for k in (0, 1)], axis=1)
        lon, lat = self.flat.transform(points[:, 0], points[:, 1], direction="INVERSE")
        return np.array([look.seen(lon, lat).mean() for look in self.looks])

    def _on_land(self, lon: Numbers, lat: Numbers) -> Mask:
        """One place at a time, each at the full sharpness of the coastline package."""
        found = np.zeros(len(lon), bool)
        land = LandMap(self.maker.area / "land")
        try:
            for i, (a, b) in enumerate(zip(lon.tolist(), lat.tolist(), strict=True)):
                parts = land.window(a, b, a, b)
                found[i] = all(part.all() for part in parts)
        finally:
            land.close()
        return found

    # ---- in words ----

    def _findings(self, images: list[InsightsImage]) -> list[Finding]:
        found: list[Finding] = []

        def tell(topic: str, text: str, based_on: str, clear: bool = True) -> None:
            found.append(
                Finding(
                    topic=topic,
                    text=text,
                    based_on=based_on,
                    strength="clear" if clear else "possible",
                )
            )

        targets, looks = self.targets, self.looks
        ground = float((self.ground * self.joint).sum())
        looked = float((self.ground * self.times).sum())
        all_images = many(len(looks), "image")
        if not len(targets):
            tell("area", "No reviewed target lies in this area.", all_images)
            return found

        rate = len(targets) / looked * self.per_km2
        low, high = (v / looked * self.per_km2 for v in patterns.poisson_range(len(targets)))
        tell(
            "area",
            f"On average {_number(len(targets) / looked * ground)} targets are visible at once on the {ground:,.0f} km² of the area, "
            f"or {_number(rate)} on every {self.unit}.",
            f"{many(len(targets), 'sighting')} in {all_images}; by chance alone it could be {_range(low, high)} on every {self.unit}",
            len(looks) >= 3,
        )
        if self.motion:
            moving, share = int(targets.moving.sum()), targets.moving.mean()
            tell(
                "area",
                f"{share:.0%} of the targets were moving and {1 - share:.0%} were standing.",
                f"{moving:,} moving and {len(targets) - moving:,} standing sightings. A moving target without a visible sign of it counts as standing",
                len(targets) >= 20,
            )
        self._tell_crowding(tell)
        if self.motion:
            self._tell_traffic(tell)
        self._tell_standing(tell)
        self._tell_spacing(tell)
        self._tell_time(tell, images)
        self._tell_targets(tell)
        return found

    def _tell_crowding(self, tell: Any) -> None:
        crowd = self.crowd["all"]
        if len(self.targets) < 10 or np.isnan(crowd).all():
            return
        row, column = np.unravel_index(int(np.nanargmax(crowd)), crowd.shape)
        lon, lat = float(self.lon[row, column]), float(self.lat[row, column])
        x, y = self.flat.transform(lon, lat)
        near = self.targets.only(np.hypot(self.targets.x - x, self.targets.y - y) <= 2 * self.near)
        shown = [look for look in self.looks if look.seen(np.array([lon]), np.array([lat]))[0]]
        tell(
            "crowding",
            f"The most crowded place is around {place_name(lon, lat)}, with on average "
            f"{len(near) / max(1, len(shown)):.1f} targets within {km(2 * self.near)}.",
            f"{many(len(near), 'sighting')} in the {many(len(shown), 'image')} that show it",
            len(np.unique(near.look)) >= 3,
        )
        ground = (self.ground * self.joint).ravel()
        order = np.argsort(-np.nan_to_num(crowd.ravel()))
        held = np.cumsum((np.nan_to_num(crowd) * self.ground * self.joint).ravel()[order])
        half = int(np.searchsorted(held, held[-1] / 2))
        part = np.cumsum(ground[order])[half] / ground.sum()
        tell(
            "crowding",
            f"Half of all targets are on {part:.0%} of the area.",
            f"The crowding map, made from {many(len(self.targets), 'sighting')} with a soft edge of {km(self.reach)}",
            len(self.targets) >= 30,
        )

    def _tell_traffic(self, tell: Any) -> None:
        m = self.moving
        for lane in self.lanes:
            text = (
                f"{lane.name}: targets head {lane.towards} ({lane.course_deg:.0f}°) in a lane {lane.length_km:.0f} km long "
                f"inside this area. Four in five of them keep within a width of {lane.width_km:.1f} km."
            )
            if lane.speed_kn:
                text += f" Their median speed is about {lane.speed_kn:.0f} knots."
            if lane.a_day:
                text += (
                    f" That makes about {lane.a_day:.0f} targets a day "
                    f"({lane.a_day_low:.0f} to {lane.a_day_high:.0f} by chance alone)."
                )
            tell(
                "traffic", text,
                f"{many(lane.targets, 'target')} in {lane.images} of {many(lane.images_seen, 'image')} that show it"
                + (f"; speed from {many(lane.speeds_known, 'estimate')}" if lane.speed_kn else ""),
                lane.strength == "clear",
            )  # fmt: skip
        for i, one in enumerate(self.lanes):
            for j, other in enumerate(self.lanes[:i]):
                if float(patterns.apart(one.course_deg, other.course_deg)) < 150:
                    continue
                along, right = self.found[j].position(*self.found[i].line.T)
                beside = (along >= 0) & (along <= self.found[j].length_m)
                if beside.sum() >= 2 and (apart := abs(float(np.median(right[beside])))) <= 15_000:
                    tell(
                        "traffic",
                        f"{other.name} and {one.name} run side by side in opposite directions, "
                        f"with {km(apart)} between their middle lines.",
                        f"{many(one.targets + other.targets, 'target')}",
                        one.strength == other.strength == "clear",
                    )
        if not self.lanes and len(m):
            tell(
                "traffic",
                "No traffic lane can be recognised in these images.",
                f"{many(len(m), 'moving target')} with a known course. A lane needs at least {self.least} "
                "in one stream, in two images, which is more than chance would make here",
            )
        if len(m) >= 10:
            double = np.exp(2j * np.radians(m.course)).mean()
            if math.exp(-len(m) * abs(double) ** 2) < 0.01:
                axis = math.degrees(np.angle(double)) / 2 % 180
                on_it = float(
                    (
                        np.minimum(
                            patterns.apart(m.course, axis), patterns.apart(m.course, axis + 180)
                        )
                        <= 22.5
                    ).mean()
                )
                tell(
                    "traffic",
                    f"{on_it:.0%} of the moving targets head towards the {wind(axis)} or the {wind(axis + 180)}.",
                    f"{many(len(m), 'course')}. If targets moved every way, it would be 25%",
                )

    def _tell_standing(self, tell: Any) -> None:
        inside_places = sum(place.targets for place in self.places)
        for place in self.places[:6]:
            kind = ", close to shore" if place.near_shore else ""
            what = "where targets lie still" if self.motion else "where many targets lie together"
            long = f" Their median length is {place.length_m:.0f} m." if place.length_m else ""
            gap = f" Neighbours lie {km(place.gap_m)} apart." if place.gap_m else ""
            tell(
                "standing",
                f"{place.name}, around {place_name(place.lon, place.lat)}, is {what}{kind}. "
                f"It holds {_number(place.at_once)} at a time on average, {_range(place.least, place.most)} in one image.{long}{gap}",
                f"{many(place.targets, 'sighting')} in {place.images} of {many(place.images_seen, 'image')} that show it",
                place.images >= 3,
            )
        if self.places and len(self.standing) >= 20:
            tell(
                "standing",
                f"{inside_places / len(self.standing):.0%} of all {self.kind}targets lie in "
                f"{'this place' if len(self.places) == 1 else f'these {len(self.places)} places'}.",
                many(len(self.standing), f"{self.kind}sighting"),
            )
        if self.spots:
            shore = sum(bool(here.shore.any()) for here, _, _ in self.spots)
            tell(
                "standing",
                f"{many(len(self.spots), 'spot')} had something standing within {SPOT_M:.0f} m in most images. "
                "That can be a structure that is no target. Look at them before you rely on the numbers there.",
                f"{shore} of them less than 1 km from shore"
                if self.where == "sea"
                else many(len(self.standing), f"{self.kind}sighting"),
                False,
            )

    def _tell_spacing(self, tell: Any) -> None:
        if gaps := self.moving_gaps:
            unsure = int(self.moving.unsure.sum())
            tell(
                "spacing",
                f"From one moving target to the nearest other moving target it is {km(gaps.middle)} in the middle case. "
                f"One in ten is nearer than {km(gaps.low)}, and the smallest distance was {km(gaps.smallest)}.",
                f"{many(gaps.count, 'target')}, each compared with the targets of the same image inside the area"
                + (
                    f". {unsure} radar targets may be drawn up to some hundred metres off"
                    if unsure
                    else ""
                ),
                gaps.count >= 20,
            )
        for lane in self.lanes:
            if lane.gap_km and lane.speed_kn:
                minutes = lane.gap_km / (lane.speed_kn * 1.852) * 60
                tell(
                    "spacing",
                    f"In {lane.name} the next target ahead is {lane.gap_km:.1f} km away in the middle case, "
                    f"about {minutes:.0f} minutes at the usual speed there.",
                    f"{many(lane.gaps, 'pair')} of targets in the same image",
                    lane.strength == "clear" and lane.gaps >= 10,
                )
        if gaps := self.standing_gaps:
            tell(
                "spacing",
                f"{f'{self.kind}targets'.capitalize()} lie {km(gaps.middle)} from their nearest {self.kind}neighbour in the middle case. "
                f"One in ten is nearer than {km(gaps.low)}.",
                many(gaps.count, f"{self.kind}sighting"),
                gaps.count >= 20,
            )

    def _tell_time(self, tell: Any, images: list[InsightsImage]) -> None:
        kinds = {"radar": self.radar, "optical": self.optical}
        long = {}
        for name, which in kinds.items():
            fair = [i for i in which if images[i].seen_share >= ENOUGH_SEEN]
            if not fair:
                continue
            clocks = sorted({images[i].clock for i in fair})
            seen = np.array([images[i].seen_km2 for i in fair])
            counts = np.array([images[i].targets for i in fair], float)
            big = [int((self.targets.length[self.targets.look == i] >= LONG_M).sum()) for i in fair]
            long[name] = (sum(big), float(seen.sum()))
            rates = counts / seen * self.per_km2
            chance = patterns.chance_of_spread(counts, seen)
            if len(fair) >= 2:
                text = f"The {name} images, taken near {_hours(clocks)} by the sun, show {_range(rates.min(), rates.max())} targets on {self.unit}."
                if chance is not None:
                    text += (
                        " The number changes from day to day by more than chance would make."
                        if chance < 0.05
                        else " The changes from day to day are no larger than chance makes."
                    )
                tell(
                    "time",
                    text,
                    f"{many(len(fair), 'image')} that show at least half of the area",
                    chance is not None,
                )
        if len(long) == 2 and all(count >= 10 for count, _ in long.values()):
            rates = {name: count / seen * self.per_km2 for name, (count, seen) in long.items()}
            (a, seen_a), (b, seen_b) = long["radar"], long["optical"]
            share = seen_a / (seen_a + seen_b)
            z = (a - (a + b) * share) / math.sqrt((a + b) * share * (1 - share))
            differs = abs(z) > 1.96
            tell(
                "time",
                f"Of targets of at least {LONG_M:.0f} m, radar images show {_number(rates['radar'])} on {self.unit} and optical images "
                f"{_number(rates['optical'])}. "
                + (
                    "This may come from the hour or from what each kind of satellite sees. These images cannot tell which."
                    if differs
                    else "Chance alone explains this difference."
                ),
                f"{a} and {b} sightings with a known length",
                False,
            )
        clocks = sorted({image.clock for image in images})
        tell(
            "time",
            f"Nothing is known about other hours: every image was taken near {_hours(clocks)} by the sun. "
            "The satellites pass at the same hours each time.",
            many(len(images), "image"),
        )

    def _tell_targets(self, tell: Any) -> None:
        length = self.targets.length[~np.isnan(self.targets.length)]
        if len(length) >= 10:
            low, half, high = np.percentile(length, [25, 50, 75])
            tell(
                "targets",
                f"The median target is {half:.0f} m long, and half of them are {_range(low, high)} m.",
                f"{many(len(length), 'length')}, estimated from the images",
            )
        speed = self.moving.speed[~np.isnan(self.moving.speed)]
        if len(speed) >= 10:
            low, half, high = np.percentile(speed, [25, 50, 75])
            tell(
                "targets",
                f"The median speed of moving targets is {half:.0f} knots, and half of them make {_range(low, high)}.",
                f"{many(len(speed), 'estimate')}, not checked against AIS" if not (self.targets.ais == "matched").any()
                else many(len(speed), "estimate"),
            )  # fmt: skip
        known = self.targets.ais[self.targets.ais != ""]
        clear = np.isin(known, ("matched", "no_match"))
        if clear.sum() >= 10:
            dark = float((known[clear] == "no_match").mean())
            tell(
                "targets",
                f"{dark:.0%} of the targets have no AIS target near them, although your AIS data covers the place.",
                many(int(clear.sum()), "sighting"),
            )

    # ---- all of it ----

    def result(self) -> Insights:
        self._maps()
        self._lanes()
        self._places()
        self.moving_gaps, away, other = self._gaps(self.moving)
        self.standing_gaps, *_ = self._gaps(self.standing)
        odd = self._odd()
        images = self._images()
        checks, failed = self._checks()
        # A lane that failed goes alone. If none is left, nothing can be said about lanes.
        kept = [i for i, lane in enumerate(self.lanes) if lane.name not in failed]
        if len(kept) < len(self.lanes) and not kept:
            failed.add("traffic")
        self.found = [self.found[i] for i in kept]
        lost = {lane.name for lane in self.lanes} - {self.lanes[i].name for i in kept}
        self.lanes = [self.lanes[i] for i in kept]
        failed -= lost
        odd = [target for target in odd if not any(name in target.about for name in lost)]
        findings = [f for f in self._findings(images) if f.topic not in failed]
        if "crowding" in failed:
            for name in ("all", "moving", "standing", "occupied"):
                self.crowd[name][:] = np.nan
        days = {image.time_utc.date() for image in images}
        targets = self.targets
        return Insights(
            basis=self.basis,
            motion=self.motion,
            limited=any(look.areas for look in self.looks),
            coast_known=self.coast_known,
            left_out=self.left_out,
            first_utc=images[0].time_utc,
            last_utc=images[-1].time_utc,
            days=len(days),
            per_km2=self.per_km2,
            near_m=self.near,
            area_km2=round(float((self.ground * self.joint).sum()), 1),
            images=images,
            targets=len(targets),
            moving=int(targets.moving.sum()),
            standing=len(self.standing),
            not_corrected=int(targets.unsure.sum()),
            findings=findings,
            withheld=sorted(failed),
            checks=checks,
            accuracy=self.accuracy,
            lanes=self.lanes if "traffic" not in failed else [],
            places=self.places if "standing" not in failed else [],
            moving_gaps=self.moving_gaps if "spacing" not in failed else None,
            standing_gaps=self.standing_gaps if "spacing" not in failed else None,
            courses=_bars(np.rint(self.moving.course / 22.5) % 16, WINDS),
            speeds=_ranges(self.moving.speed, (0, 5, 10, 15, 20), "knots"),
            lengths=_ranges(targets.length, (0, 50, 100, 200, 300), "m"),
            types=[
                Bar(name=self.maker.classes.get(n, n), value=c)
                for n, c in Counter(k for k in targets.kind if k).most_common()
            ],
            ais=[
                Bar(name=n, value=c) for n, c in Counter(k for k in targets.ais if k).most_common()
            ],
            odd=[target for target in odd if RESTS_ON[target.why] not in failed],
            grid=self._grid(),
            shapes=self._shapes(away, other, failed),
        )

    def _shapes(self, away: Numbers, other: NDArray[np.int64], failed: set[str]) -> dict[str, Any]:
        """All that the map draws, without what rests on a failed check."""
        hidden = {
            kind
            for kind, topic in (("lane", "traffic"), ("lane-line", "traffic"), ("place", "standing"),
                                ("gap", "spacing"))
            if topic in failed
        }  # fmt: skip

        def shape(kind: str, form: str, at: Any, **about: Any) -> dict:
            return {
                "type": "Feature",
                "properties": {"kind": kind, **about},
                "geometry": {"type": form, "coordinates": at},
            }

        found = [shape("area", "Polygon", [ring]) for ring in self._edge()]
        for lane, record in zip(self.found, self.lanes, strict=True):
            sin, cos = math.sin(math.radians(lane.course)), math.cos(math.radians(lane.course))
            right = np.array([cos, -sin])
            sides = [lane.line + right * side for side in lane.sides]
            ring = np.concatenate([sides[0], sides[1][::-1], sides[0][:1]])
            about = {"name": record.name, "strength": record.strength}
            found.append(shape("lane", "Polygon", [self._lonlat(ring)], **about))
            found.append(shape("lane-line", "LineString", record.line, **about))
        for record, outline in zip(self.places, self.outlines, strict=True):
            found.append(shape("place", "Polygon", [outline], name=record.name))
        targets = self.targets
        for i in range(len(targets)):
            course = None if math.isnan(targets.course[i]) else round(float(targets.course[i]))
            found.append(
                shape("target", "Point", [round(float(targets.lon[i]), 5), round(float(targets.lat[i]), 5)],
                      id=targets.id[i], image=self.looks[targets.look[i]].id, moving=bool(targets.moving[i]),
                      course=course)
            )  # fmt: skip
        m = self.moving
        for i in range(len(m)):
            j = other[i]
            if j >= 0 and (other[j] != i or i < j):
                ends = [[round(float(m.lon[k]), 5), round(float(m.lat[k]), 5)] for k in (i, j)]
                found.append(shape("gap", "LineString", ends, metres=round(float(away[i]))))
        return {
            "type": "FeatureCollection",
            "features": [f for f in found if f["properties"]["kind"] not in hidden],
        }

    def _edge(self) -> list[list]:
        """The outline of what counts, along the edges of the cells."""
        polygons = [
            polygon["coordinates"]
            for polygon, value in shapes(self.joint.astype("uint8"), transform=self.place)
            if value
        ]
        return [
            [[round(v, 5) for v in self._degrees(corner)] for corner in ring]
            for polygon in polygons
            for ring in polygon
        ]


def _number(value: float) -> str:
    """Small numbers keep one digit behind the point, or they would hide what they say."""
    text = f"{value:,.1f}" if value < 10 else f"{value:,.0f}"
    return text.removesuffix(".0")


def _range(low: float, high: float) -> str:
    one, other = _number(low), _number(high)
    return one if one == other else f"{one} to {other}"


def _hours(clocks: list[str]) -> str:
    """The clock times, with those that lie within an hour and a half told as one."""
    groups: list[list[int]] = []
    for text in clocks:
        minutes = int(text[:2]) * 60 + int(text[3:])
        if groups and minutes - groups[-1][0] <= 90:
            groups[-1].append(minutes)
        else:
            groups.append([minutes])
    means = [round(sum(group) / len(group)) for group in groups]
    texts = [f"{m // 60:02}:{m % 60:02}" for m in means]
    return texts[0] if len(texts) == 1 else f"{', '.join(texts[:-1])} or {texts[-1]}"


def _bars(numbers: Numbers, names: Sequence[str]) -> list[Bar]:
    return [Bar(name=name, value=int((numbers == i).sum())) for i, name in enumerate(names)]


def _ranges(values: Numbers, edges: Sequence[int], unit: str) -> list[Bar]:
    known = values[~np.isnan(values)]
    counts = np.histogram(known, [*edges, math.inf])[0].tolist()
    names = [f"{a} to {b} {unit}" for a, b in itertools.pairwise(edges)]
    return [
        Bar(name=name, value=count)
        for name, count in zip([*names, f"above {edges[-1]} {unit}"], counts, strict=True)
    ]


# ---- the slow way, for the checks ----


def _slowly_seen(look: Look, lon: float, lat: float) -> bool:
    if not all(inside(lon, lat, [p[:2] for p in ring]) for ring in (look.ring, *look.areas)):
        return False
    # In a hole of a cloud the ground can be seen, so an even number of rings means clear.
    return not any(
        sum(inside(lon, lat, [p[:2] for p in ring]) for ring in c) % 2 for c in look.hidden
    )


def _from_line(line: list[tuple[float, float]], lon: float, lat: float) -> float:
    """Metres from a line to a place, by trying many points on the line."""
    best = math.inf
    for (x1, y1), (x2, y2) in itertools.pairwise(line):
        parts = np.linspace(0, 1, 60)
        points = x1 + parts * (x2 - x1), y1 + parts * (y2 - y1)
        away = EARTH.inv(np.full(60, lon), np.full(60, lat), *points)[2]
        best = min(best, float(away.min()))
    return best


def _bearing(line: list[tuple[float, float]]) -> float:
    return EARTH.inv(*line[0], *line[-1])[0] % 360
