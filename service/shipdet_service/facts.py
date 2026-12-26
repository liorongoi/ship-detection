"""What the chat assistant may look up: the app's own records and its guide, read only.

The language model never sees the database. It asks for one of the lookups below, with choices
that are checked here, and gets counts and lists that this file worked out. It therefore has
nothing to calculate, and every number in its answer can be compared with what it was given.
"""

from __future__ import annotations

import math
import statistics
from collections import Counter, defaultdict
from collections.abc import Callable
from datetime import date
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, create_model
from shipdet_contracts.api import Image, Latitude, Longitude

from .insights import InsightsMaker
from .jobs import JobProblem
from .store import Store

MOST_ROWS = 20
MOST_GROUPS = 40
MOST_PLACES = 8
EARTH_KM = 6371.0
SATELLITES = {"S1": "Sentinel-1", "S2": "Sentinel-2", "L8": "Landsat 8", "L9": "Landsat 9"}
MOTION_BY = {
    "wake": "its wake shows it",
    "no_wake": "no wake was found",
    "no_search": "could not be checked, so it counts as standing",
    "bands": "measured between the colours of the image",
    "model": "estimated from the picture",
    "ais": "from AIS",
    "operator": "set by the operator",
}
# Groups of whole images, so that the ships in an image can be told.
PER_IMAGE = ("satellite", "radar_or_optical", "day", "month", "hour_utc")
# As in the list of images: neither declined nor taken out by a filter.
COUNTED = "d.review <> 'declined' AND (d.filter_reason IS NULL OR d.review <> 'unreviewed')"
SHIPS = """
    SELECT d.*, i.name AS image_name, i.satellite, i.time_utc, p.mmsi FROM detection d
      JOIN image i ON i.id = d.image_id
      LEFT JOIN ais_match m ON m.detection_id = d.id
      LEFT JOIN ais_position p ON p.id = m.position_id
"""

State = Literal[
    "new", "queued", "running", "paused", "stopped", "failed", "needs_review", "reviewed"
]


Satellite = Literal["S1", "S2", "L8", "L9", "optical"] | None
WHICH = "S1: Sentinel-1, the only radar. S2: Sentinel-2. L8, L9: Landsat. optical: all but radar"
OPTICAL = ("S2", "L8", "L9")


class Question(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Nothing(Question):
    pass


class ShipFilter(Question):
    """Leave out every choice that the question does not mention."""

    satellite: Satellite = Field(None, description=WHICH)
    image: str | None = Field(
        None, description="Only if the question gives a product name, or a part of one"
    )
    first_day: date | None = Field(None, description="Day the image was taken, or later")
    last_day: date | None = Field(None, description="Day the image was taken, or earlier")
    motion: Literal["moving", "standing"] | None = None
    review: Literal["unreviewed", "reviewed", "accepted", "edited", "declined"] | None = Field(
        None, description="reviewed: accepted or edited, so confirmed as ships"
    )
    ais: Literal["matched", "ambiguous", "no_match", "unreliable", "no_coverage"] | None = Field(
        None, description="no_match: an AIS file covers the place, but no AIS ship is there"
    )
    ship_type: str | None = None
    sea_area: str | None = Field(None, description="For example Persian Gulf")
    mmsi: str | None = None
    drawn_by_operator: bool | None = None
    removed_by_filter: bool = Field(False, description="Only what a filter took out, as no ship")
    min_length_m: float | None = None
    max_length_m: float | None = None
    min_speed_kn: float | None = None
    max_speed_kn: float | None = None
    near_lon: Longitude | None = Field(None, description="With near_lat")
    near_lat: Latitude | None = None
    within_km: float | None = Field(None, gt=0, description="Not needed for the nearest ship")


GROUPS: dict[str, Callable[[Any], str]] = {
    "image": lambda row: row["image_name"],
    "satellite": lambda row: SATELLITES[row["satellite"]],
    "radar_or_optical": lambda row: "radar" if row["satellite"] == "S1" else "optical",
    "day": lambda row: row["time_utc"][:10],
    "month": lambda row: row["time_utc"][:7],
    "hour_utc": lambda row: f"{row['time_utc'][11:13]}:00",
    "motion": lambda row: row["motion"],
    "review": lambda row: row["review"],
    "ais": lambda row: row["ais_status"] or "not compared with AIS",
    "ship_type": lambda row: row["ship_type"] or "not known",
    "sea_area": lambda row: row["zone"],
}


class CountShips(ShipFilter):
    group_by: Literal[tuple(GROUPS)] | None = None


class ListShips(ShipFilter):
    sort_by: Literal["length", "speed", "confidence", "time", "distance"] = "time"
    largest_first: bool | None = Field(
        None, description="Without it: nearest first for distance, else largest or newest"
    )
    limit: int = Field(10, ge=1, le=MOST_ROWS)


class OneShip(Question):
    ship: str = Field(min_length=8, description="The ship's code, from list_ships")


class ListImages(Question):
    """Leave out every choice that the question does not mention."""

    satellite: Satellite = Field(None, description=WHICH)
    name: str | None = Field(
        None, description="Only if the question gives a product name, or a part of one"
    )
    state: State | None = None
    first_day: date | None = None
    last_day: date | None = None
    sort_by: Literal["time", "ships", "to_review"] = "time"
    largest_first: bool = True
    limit: int = Field(10, ge=1, le=MOST_ROWS)


class AreaInsights(Question):
    image: str | None = Field(
        None, description="Name of an image, or a part of it, to choose its area. Else the largest"
    )


class NotInData(Question):
    missing: str = Field(max_length=300, description="What the records would have to hold")


class NoSuchLookup(Exception):
    """A lookup that cannot be done. The message is written for the language model."""


class Facts:
    def __init__(
        self,
        store: Store,
        images: Callable[[], list[Image]],
        guide: Path | None = None,
        insights: InsightsMaker | None = None,
    ) -> None:
        self.store, self._images = store, images
        self._topics = read_guide(guide) if guide and guide.is_file() else {}
        self._lookups: dict[str, tuple[str, type[Question], Callable[[Any], dict]]] = {
            "overview": (
                "What the library holds in all: images, ships, reviews, AIS files.",
                Nothing,
                self._overview,
            ),
            "count_ships": (
                "Counts ships, with their lengths and speeds, in all or for each group.",
                CountShips,
                self._count,
            ),
            "list_ships": (
                "Single ships in an order, for example the longest or the fastest ones.",
                ListShips,
                self._list,
            ),
            "ship_details": (
                "All that is known of one ship, and who changed it when.",
                OneShip,
                self._ship,
            ),
            "list_images": (
                "Images with their time, state, clouds, number of ships, and why a job failed.",
                ListImages,
                self._list_images,
            ),
            "not_in_data": (
                "Use it if no other lookup can hold the answer, or if nothing was asked.",
                NotInData,
                lambda asked: {"answer": "The records do not hold this.", "missing": asked.missing},
            ),
        }
        if insights:
            self._insights = insights
            self._lookups["area_insights"] = (
                "What this app found in an area, from all its reviewed images together: where the "
                "shipping lanes are, crowded and empty places, distances between ships, busy times "
                "of day, routine. Without an image it takes the largest area and says so, so the "
                "operator need not be asked for the area.",
                AreaInsights,
                self._area,
            )
        if self._topics:
            topic = create_model(
                "Guide", __base__=Question, topic=(Literal[tuple(self._topics)], ...)
            )
            self._lookups["guide"] = (
                "The operator's guide: how to use the app, and what its words and limits mean. It "
                "holds nothing about ships, lanes or areas that were found.",
                topic,
                lambda asked: {"guide": self._topics[asked.topic]},
            )

    def described(self) -> list[dict]:
        """For the language model, in the form that llama.cpp takes."""
        return [
            {
                "type": "function",
                "function": {
                    "name": name,
                    "description": about,
                    "parameters": _plain(asked.model_json_schema()),
                },
            }
            for name, (about, asked, _) in self._lookups.items()
        ]

    def in_short(self) -> str:
        """What there is, so that a question is read in the light of it."""
        with self.store.transaction() as db:
            images, first, last = db.execute(
                """SELECT count(*), min(time_utc), max(time_utc) FROM image i
                    WHERE EXISTS (SELECT 1 FROM job WHERE image_id = i.id AND state = 'done')"""
            ).fetchone()
        if not images:
            return "No image has been searched for ships yet."
        return f"The {images} searched images are from {first[:10]} to {last[:10]}."

    def look_up(self, name: str, choices: dict) -> tuple[dict, dict]:
        """The answer, and the choices as they were understood."""
        if name not in self._lookups:
            raise NoSuchLookup(f"There is no lookup {name}.")
        _, asked, find = self._lookups[name]
        try:
            wanted = asked.model_validate(choices)
        except ValidationError as error:
            faults = "; ".join(
                f"{'.'.join(map(str, e['loc'])) or 'choices'}: {e['msg']}" for e in error.errors()
            )
            raise NoSuchLookup(f"Wrong choices. {faults}") from error
        shown = wanted.model_dump(mode="json", exclude_defaults=True)
        return find(wanted), shown

    def whole(self, codes: list[str]) -> list[tuple[str, str]]:
        """The ships and their images behind the short codes that the model sees."""
        with self.store.transaction() as db:
            rows = [
                db.execute(
                    "SELECT id, image_id FROM detection WHERE substr(id, 1, 8) = ?", (code[:8],)
                ).fetchone()
                for code in codes
            ]
        return [tuple(row) for row in rows if row]

    # ---- the lookups ----

    def _overview(self, _: Nothing) -> dict:
        images = self._images()
        with self.store.transaction() as db:
            layers = db.execute(
                "SELECT name, ships, positions, first_utc, last_utc FROM ais_layer"
            ).fetchall()
            fixed = db.execute("SELECT count(*) FROM fixed_object WHERE removed = 0").fetchone()[0]
        times = sorted(_time(image) for image in images)
        return {
            "images": len(images),
            "images_by_satellite": dict(Counter(SATELLITES[i.satellite] for i in images)),
            "images_by_state": dict(Counter(i.state for i in images)),
            "first_image_utc": times[0] if times else None,
            "last_image_utc": times[-1] if times else None,
            "ships": self._count(CountShips()),
            "removed_by_filters": sum(i.removed for i in images),
            "ais_files": [dict(row) for row in layers],
            "fixed_objects_on_the_map": fixed,
        }

    def _found(self, asked: ShipFilter) -> list[dict]:
        where, values = [], []

        def add(condition: str, *value: Any) -> None:
            where.append(condition)
            values.extend(value)

        if asked.removed_by_filter:
            add("d.filter_reason IS NOT NULL AND d.filter_reason <> 'score'")
            add("d.review = 'unreviewed'")
        elif asked.review != "declined":
            add(COUNTED)
        if asked.review == "reviewed":
            add("d.review IN ('accepted', 'edited')")
        for column, value in {
            "d.motion": asked.motion,
            "d.review": None if asked.review == "reviewed" else asked.review,
            "d.ais_status": asked.ais,
            "p.mmsi": asked.mmsi,
        }.items():
            if value is not None:
                add(f"{column} = ?", value)
        self._must_exist(asked)
        condition, chosen = _of_images(asked)
        add(condition, *chosen)
        for column, value in {
            "d.ship_type": asked.ship_type,
            "d.zone": asked.sea_area,
        }.items():
            if value:
                add(f"instr(lower({column}), lower(?)) > 0", value.strip())
        for condition, value in {
            "d.length_m >= ?": asked.min_length_m,
            "d.length_m <= ?": asked.max_length_m,
            "d.speed_kn >= ?": asked.min_speed_kn,
            "d.speed_kn <= ?": asked.max_speed_kn,
        }.items():
            if value is not None:
                add(condition, value)
        if asked.drawn_by_operator is not None:
            add("(d.source = 'manual') = ?", asked.drawn_by_operator)
        near = (asked.near_lon, asked.near_lat)
        if (near != (None, None) or asked.within_km is not None) and None in near:
            raise NoSuchLookup("Give near_lon and near_lat together, and within_km only with them.")
        with self.store.transaction() as db:
            condition = f" WHERE {' AND '.join(where)}"  # only words from this file
            rows = [dict(row) for row in db.execute(SHIPS + condition, values)]
        if None not in near:
            for row in rows:
                row["km"] = distance_km(*near, row["lon"], row["lat"])
        if asked.within_km is not None:
            rows = [row for row in rows if row["km"] <= asked.within_km]
        return rows

    def _must_exist(self, asked: ShipFilter) -> None:
        """A name that no record has would give 0, which reads like a fact about the sea."""
        for what, value, every in (
            ("image", asked.image, "SELECT DISTINCT name FROM image"),
            ("ship type", asked.ship_type, "SELECT DISTINCT ship_type FROM detection"),
            ("sea area", asked.sea_area, "SELECT DISTINCT zone FROM detection"),
        ):
            if not value:
                continue
            with self.store.transaction() as db:
                known = sorted(row[0] for row in db.execute(every) if row[0])
            if not any(value.strip().lower() in one.lower() for one in known):
                more = f", and {len(known) - 12} more" if len(known) > 12 else ""
                raise NoSuchLookup(
                    f"No {what} in the records is named {value!r}, so this says nothing about "
                    f"the ships. The names are: {', '.join(known[:12]) or 'none'}{more}."
                )

    def _count(self, asked: CountShips) -> dict:
        if asked.near_lon is not None and asked.within_km is None:
            raise NoSuchLookup("To count near a place, give within_km. The operator must name it.")
        rows = self._found(asked)
        answer = _summary(rows) | {"notes": _notes(rows, asked) + self._unseen(asked)}
        if asked.group_by:
            groups = defaultdict(list)
            for row in rows:
                groups[GROUPS[asked.group_by](row)].append(row)
            whole = asked.group_by in PER_IMAGE and not asked.sea_area and not asked.within_km
            searched = self._searched(asked) if whole else Counter()
            for name in searched:
                groups[name] += []  # searched, but without a ship
            in_time = asked.group_by in ("day", "month", "hour_utc")
            names = sorted(groups) if in_time else sorted(groups, key=lambda n: -len(groups[n]))
            answer["number_of_groups"] = len(names)
            answer["groups"] = [
                {
                    asked.group_by: name,
                    "percent_of_ships": _round(100 * len(groups[name]) / len(rows)) if rows else 0,
                }
                | (
                    {
                        "images_searched": searched[name],
                        "ships_per_image": _round(len(groups[name]) / searched[name]),
                    }
                    if searched[name]
                    else {}
                )
                | _summary(groups[name])
                for name in names[:MOST_GROUPS]
            ]
            if len(searched) > 1:
                answer["notes"].append(
                    "To tell which group is busier, compare ships_per_image, not ships. Images "
                    "differ in place and satellite, so this alone does not prove a difference."
                )
            if len(names) > MOST_GROUPS:
                answer["notes"].append(f"Only {MOST_GROUPS} groups are shown.")
        return answer

    def _unseen(self, asked: ShipFilter) -> list[str]:
        """Without an image there, 0 ships is not a fact about the sea."""
        condition, values = _of_images(asked)
        done = "EXISTS (SELECT 1 FROM job WHERE image_id = i.id AND state = 'done')"
        with self.store.transaction() as db:
            if db.execute(
                f"SELECT 1 FROM image i WHERE {condition} AND {done} LIMIT 1",  # noqa: S608
                values,
            ).fetchone():
                return []
            first, last = db.execute(
                f"SELECT min(time_utc), max(time_utc) FROM image i WHERE {done}"  # noqa: S608
            ).fetchone()
        if first is None:
            return ["No image has been searched for ships yet, so nothing is known about ships."]
        return [
            "No image that was searched for ships fits these choices, so whether ships were there "
            "is not known. Say this, and not that there were 0 ships. The searched images are "
            f"from {first[:10]} to {last[:10]}."
        ]

    def _searched(self, asked: ShipFilter) -> Counter:
        """In how many finished images of each group the ships were looked for."""
        condition, values = _of_images(asked)
        with self.store.transaction() as db:
            rows = db.execute(
                f"""SELECT i.satellite, i.time_utc FROM image i WHERE {condition}
                       AND EXISTS (SELECT 1 FROM job WHERE image_id = i.id AND state = 'done')""",  # noqa: S608
                values,
            ).fetchall()
        return Counter(GROUPS[asked.group_by](row) for row in rows)

    def _list(self, asked: ListShips) -> dict:
        rows = self._found(asked)
        column = {
            "length": "length_m",
            "speed": "speed_kn",
            "confidence": "confidence",
            "time": "time_utc",
            "distance": "km",
        }[asked.sort_by]
        if column == "km" and asked.near_lon is None:
            raise NoSuchLookup("To sort by distance, give near_lon and near_lat.")
        known = [row for row in rows if row[column] is not None]
        if asked.largest_first is None:
            asked.largest_first = column != "km"
        known.sort(key=lambda row: row[column], reverse=asked.largest_first)
        notes = _notes(rows, asked) + self._unseen(asked)
        if len(known) < len(rows):
            notes.append(f"{len(rows) - len(known)} more fit, but their {asked.sort_by} is unknown")
        return {
            "ships_that_fit": len(rows),
            "order": _order(asked),
            "shown": [_line(row) for row in known[: asked.limit]],
            "notes": notes,
        }

    def _ship(self, asked: OneShip) -> dict:
        with self.store.transaction() as db:
            rows = db.execute(
                SHIPS + " WHERE substr(d.id, 1, length(?)) = ?", (asked.ship, asked.ship)
            ).fetchall()
            if len(rows) != 1:
                raise NoSuchLookup("No single ship has this code. Take it from list_ships.")
            log = db.execute(
                """SELECT time_utc, field, old_value, new_value FROM decision
                    WHERE detection_id = ? ORDER BY id DESC LIMIT 10""",
                (rows[0]["id"],),
            ).fetchall()
        row = dict(rows[0])
        return _line(row) | {
            "width_m": _round(row["width_m"]),
            "motion_known_by": MOTION_BY[row["motion_by"]],
            "drawn_by_operator": row["source"] == "manual",
            "removed_by_filter": row["filter_reason"],
            "warnings": [f for f in row["flags"].split(";") if f],
            "note_of_the_operator": row["note"],
            "last_changes": [dict(entry) for entry in log],
        }

    def _area(self, asked: AreaInsights) -> dict:
        """The findings of the Insights screen, in its own words."""
        self._must_exist(ShipFilter(image=asked.image))
        names = {image.id: image.name for image in self._images()}
        areas = self._insights.areas()
        if asked.image:
            part = asked.image.strip().lower()
            chosen = [a for a in areas if any(part in names[i].lower() for i in a.image_ids)]
        else:
            chosen = areas
        if not chosen:
            return {"nothing": "No image of this area has been searched for ships yet."}
        try:
            found = self._insights.facts(chosen[0].image_ids)
        except JobProblem as problem:
            return {"nothing": str(problem), "to_review": _named(chosen[0].to_review, names)}
        notes = [
            "Quote these findings with what they are based on. Call a finding possible if it is.",
            "'X in the middle case' means that X is the median (in Hebrew: 'המרחק החציוני הוא X'). "
            "Never use the word average (ממוצע) for it, even if the question does.",
        ]
        if len(areas) > 1:
            notes.append(f"This is 1 of {len(areas)} separate areas in the library.")
        if found["left_out"]:
            notes.append("The images under left_out still have ships to review and do not count.")
        if found["withheld"]:
            notes.append(
                "The topics under withheld failed a check. Say so, and tell nothing about them."
            )
        return {
            key: found[key]
            for key in ("first_utc", "last_utc", "days", "ships", "moving", "standing", "withheld")
        } | {
            "images": len(found["images"]),
            "left_out": [names.get(i, i) for i in found["left_out"]],
            "findings": found["findings"],
            "lanes": [
                {key: _short(value) for key, value in lane.items()}
                for lane in found["lanes"][:MOST_PLACES]
            ],
            "places_where_ships_stand": [
                {key: _short(value) for key, value in place.items()}
                for place in found["places"][:MOST_PLACES]
            ],
            "notes": notes,
        }

    def _list_images(self, asked: ListImages) -> dict:
        self._must_exist(ShipFilter(image=asked.name))
        with self.store.transaction() as db:
            errors = {
                row["image_id"]: (row["error"] or "").partition("\n")[0][:300]
                for row in db.execute("SELECT image_id, error FROM job WHERE state = 'failed'")
            }
        found = [
            image
            for image in self._images()
            if (asked.satellite is None or image.satellite in _satellites(asked.satellite))
            and (not asked.name or asked.name.strip().lower() in image.name.lower())
            and (asked.state is None or image.state == asked.state)
            and (asked.first_day is None or image.time_utc.date() >= asked.first_day)
            and (asked.last_day is None or image.time_utc.date() <= asked.last_day)
        ]
        by_time = sorted(found, key=lambda i: i.time_utc)
        order = {"time": lambda i: i.time_utc, "ships": lambda i: i.ships}
        found.sort(key=order.get(asked.sort_by, lambda i: i.to_review), reverse=asked.largest_first)
        return {
            "images_that_fit": len(found),
            "earliest_that_fits": _brief(by_time[0]) if found else None,
            "newest_that_fits": _brief(by_time[-1]) if found else None,
            "order": _order(asked),
            "shown": [
                {
                    "image": image.name,
                    "satellite": SATELLITES[image.satellite],
                    "time_utc": _time(image),
                    "state": image.state,
                    "ships": image.ships,
                    "still_to_review": image.to_review,
                    "removed_by_filters": image.removed,
                    "hidden_by_clouds_percent": _round(100 * image.hidden.share)
                    if image.hidden
                    else None,
                    "ais_ships_not_detected": image.ais_missed if image.ais_ships else None,
                    "why_it_failed": errors.get(image.id) if image.state == "failed" else None,
                }
                for image in found[: asked.limit]
            ],
        }


def _satellites(chosen: str) -> tuple[str, ...]:
    return OPTICAL if chosen == "optical" else (chosen,)


def _brief(image: Image) -> dict:
    return {"image": image.name, "time_utc": _time(image), "ships": image.ships}


def _of_images(asked: ShipFilter) -> tuple[str, list]:
    """The choices that are about the image, as a condition with its values."""
    where, values = ["1"], []
    if asked.satellite:
        kinds = _satellites(asked.satellite)
        where.append(f"i.satellite IN ({', '.join('?' * len(kinds))})")
        values += kinds
    if asked.image:
        where.append("instr(lower(i.name), lower(?)) > 0")
        values.append(asked.image.strip())
    if asked.first_day:
        where.append("substr(i.time_utc, 1, 10) >= ?")
        values.append(asked.first_day.isoformat())
    if asked.last_day:
        where.append("substr(i.time_utc, 1, 10) <= ?")
        values.append(asked.last_day.isoformat())
    return " AND ".join(where), values


def _order(asked: ListShips | ListImages) -> str:
    """In words, because the first one in the list is easily taken for the earliest one."""
    if asked.sort_by == "time":
        return "newest first" if asked.largest_first else "earliest first"
    return f"{'largest' if asked.largest_first else 'smallest'} {asked.sort_by} first"


def _short(value: Any) -> Any:
    return round(value, 2) if isinstance(value, float) else value


def _named(numbers: dict[str, int], names: dict[str, str]) -> dict[str, int]:
    return {names.get(i, i): number for i, number in numbers.items()}


def _time(image: Image) -> str:
    return image.time_utc.strftime("%Y-%m-%d %H:%M")


def _round(value: float | None) -> float | int | None:
    if value is None:
        return None
    short = round(value, 1)
    return int(short) if short == int(short) else short


def _spread(values: list[float]) -> dict | None:
    if not values:
        return None
    return {
        "known_for_ships": len(values),
        "smallest": _round(min(values)),
        "median": _round(statistics.median(values)),
        "average": _round(statistics.fmean(values)),
        "largest": _round(max(values)),
    }


def _summary(rows: list[dict]) -> dict:
    return {
        "ships": len(rows),
        "moving": sum(row["motion"] == "moving" for row in rows),
        "standing": sum(row["motion"] == "standing" for row in rows),
        "not_reviewed_yet": sum(row["review"] == "unreviewed" for row in rows),
        "length_m": _spread([r["length_m"] for r in rows if r["length_m"] is not None]),
        "speed_kn": _spread([r["speed_kn"] for r in rows if r["speed_kn"] is not None]),
    }


def _notes(rows: list[dict], asked: ShipFilter) -> list[str]:
    """What the reader of a count must know to not misunderstand it."""
    notes = []
    images = len({row["image_id"] for row in rows})
    if images > 1:
        notes.append(f"From {images} images. A ship that is in several images counts in each.")
    if asked.within_km is not None:
        place = f"latitude {asked.near_lat}, longitude {asked.near_lon}"
        notes.append(f"Searched within {_round(asked.within_km)} km of {place}. Say so.")
    if asked.removed_by_filter:
        notes.append("A filter took these out. They are probably not ships.")
    waiting = sum(row["review"] == "unreviewed" for row in rows)
    if waiting and not asked.removed_by_filter and asked.review is None:
        notes.append(f"{waiting} of these are not reviewed yet, so some may be no ships.")
    return notes


def _line(row: dict) -> dict:
    return {
        "ship": row["id"][:8],
        "image": row["image_name"],
        "satellite": SATELLITES[row["satellite"]],
        "time_utc": row["time_utc"][:16].replace("T", " "),
        "lat": round(row["lat"], 4),
        "lon": round(row["lon"], 4),
        "length_m": _round(row["length_m"]),
        "motion": row["motion"],
        "speed_kn": _round(row["speed_kn"]),
        "heading_deg": _round(row["heading_deg"]),
        "ship_type": row["ship_type"],
        "confidence_percent": None
        if row["confidence"] is None
        else _round(100 * row["confidence"]),
        "review": row["review"],
        "ais": row["ais_status"],
        "mmsi": row["mmsi"],
        "sea_area": row["zone"],
    } | ({"km_away": _round(row["km"])} if "km" in row else {})


def distance_km(lon1: float, lat1: float, lon2: float, lat2: float) -> float:
    """Along the surface of the earth, for any distance."""
    a, b = math.radians(lat1), math.radians(lat2)
    half = math.sin((b - a) / 2) ** 2
    half += math.cos(a) * math.cos(b) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 2 * EARTH_KM * math.asin(math.sqrt(min(1, half)))


def _plain(schema: dict) -> dict:
    """Without titles, and "or nothing": a small model does better with a short description."""
    kept = {}
    for key, value in schema.items():
        if key in ("title", "default", "additionalProperties"):
            continue
        if key == "anyOf":
            [kind] = [_plain(option) for option in value if option != {"type": "null"}]
            kept |= kind
        elif key == "properties":
            kept[key] = {name: _plain(about) for name, about in value.items()}
        else:
            kept[key] = value
    return kept


class _Reader(HTMLParser):
    """Takes the words of each section of the guide, by its title."""

    def __init__(self) -> None:
        super().__init__()
        self.topics: dict[str, str] = {}
        self._words: list[str] | None = None
        self._title = ""
        self._in_title = False

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag == "section":
            self._words, self._title = [], ""
        elif tag == "h1":
            self._in_title = True
        elif self._words is not None and tag in ("p", "li", "tr", "div"):
            self._words.append("\n")
        elif self._words is not None and tag in ("td", "th"):
            self._words.append(" | ")

    def handle_endtag(self, tag: str) -> None:
        if tag == "h1":
            self._in_title = False
        elif tag == "section" and self._words is not None:
            lines = (
                " ".join(line.split()).strip("| ") for line in "".join(self._words).split("\n")
            )
            self.topics[self._title] = "\n".join(line for line in lines if line)
            self._words = None

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self._title += data.strip()
        elif self._words is not None:
            self._words.append(data)


def read_guide(path: Path) -> dict[str, str]:
    reader = _Reader()
    reader.feed(path.read_text("utf-8"))
    return reader.topics
