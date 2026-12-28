"""Turns what the chat assistant looked up into tables and charts beside its answer.

They come straight from the lookups of facts.py. The language model neither writes nor changes
them, so they are right even where its words are not exact.
"""

from __future__ import annotations

from typing import Any

from visint_contracts.api import ChatTable

MOST_TABLES = 3
GROUPED_BY = {
    "image": "Image",
    "satellite": "Satellite",
    "radar_or_optical": "Kind of image",
    "day": "Day",
    "month": "Month",
    "hour_utc": "Hour, UTC",
    "motion": "Motion",
    "review": "Review",
    "ais": "AIS",
    "target_type": "Type",
    "region": "Region",
}
SORTED_BY = {"length": "Length, m", "speed": "Speed, kn", "distance": "Away, km"}
IN_WORDS = ("radar_or_optical", "motion", "review", "ais", "target_type")  # not names or times


def tables_of(looked_up: list[dict]) -> list[ChatTable]:
    """The newest first, because the last lookup is the one that led to the answer."""
    found: list[ChatTable] = []
    for one in reversed(looked_up):
        make = MAKERS.get(one["lookup"])
        table = make(one["choices"] or {}, one["result"]) if make else None
        if table and "error" not in one["result"] and table not in found:
            found.append(table)
    return found[:MOST_TABLES]


def _counted(choices: dict, answer: dict) -> ChatTable | None:
    by = choices.get("group_by")
    if not by:
        return _spread(answer)
    groups = answer.get("groups", [])
    if len(groups) < 2:
        return None
    both = by != "motion" and answer.get("moving") and answer.get("standing")
    columns: dict[str, list] = {
        GROUPED_BY[by]: [_words(g[by]) if by in IN_WORDS else g[by] for g in groups],
        "Targets": [g["targets"] for g in groups],
    }
    if both:
        columns["Moving"] = [g["moving"] for g in groups]
        columns["Standing"] = [g["standing"] for g in groups]
    if any(g.get("images_searched", 1) > 1 for g in groups):
        columns["Targets per image"] = [g.get("targets_per_image") for g in groups]
    if answer["length_m"]:
        columns["Median length, m"] = [(g["length_m"] or {}).get("median") for g in groups]
    if answer.get("speed_kn"):
        columns["Median speed, kn"] = [(g["speed_kn"] or {}).get("median") for g in groups]
    if by != "review" and answer["not_reviewed_yet"]:
        columns["To review"] = [g["not_reviewed_yet"] for g in groups]
    what = {"moving": "Moving targets", "standing": "Standing targets"}.get(choices.get("motion"))
    return _table(
        f"{what or 'Targets'} by {GROUPED_BY[by][0].lower() + GROUPED_BY[by][1:]}"
        if by != "ais"
        else f"{what or 'Targets'} by AIS",
        columns,
        ["Moving", "Standing"] if both else ["Targets"],
        _part(len(groups), answer["number_of_groups"]),
    )


def _spread(answer: dict) -> ChatTable | None:
    """One count has nothing to compare, but its lengths and speeds have a spread."""
    rows = {"Length, m": answer.get("length_m"), "Speed, kn": answer.get("speed_kn")}
    known = {name: spread for name, spread in rows.items() if spread}
    if answer.get("targets", 0) < 2 or not known:
        return None
    columns = {"Measure": list(known)} | {
        title: [spread[key] for spread in known.values()]
        for title, key in {
            "Smallest": "smallest",
            "Median": "median",
            "Average": "average",
            "Largest": "largest",
            "Known for targets": "known_for_targets",
        }.items()
    }
    what = "Lengths and speeds" if len(known) > 1 or "speed_kn" in answer else "Lengths"
    return _table(f"{what} of {answer['targets']} targets", columns, [])


def _targets(choices: dict, answer: dict) -> ChatTable | None:
    targets = answer.get("shown", [])
    if len(targets) < 2:
        return None
    columns: dict[str, list] = {
        "Target": [f"Target {n}" for n in range(1, len(targets) + 1)],
        "Length, m": [s["length_m"] for s in targets],
    }
    if "motion" in targets[0]:
        columns["Speed, kn"] = [s["speed_kn"] for s in targets]
        columns["Motion"] = [_words(s["motion"]) for s in targets]
    columns |= {
        "Type": [_words(s["target_type"]) if s["target_type"] else None for s in targets],
        "Image": [s["image"] for s in targets],
    }
    if "km_away" in targets[0]:
        columns["Away, km"] = [s["km_away"] for s in targets]
    chart = SORTED_BY.get(choices.get("sort_by", ""))
    return _table(
        f"Targets, {answer['order']}",
        columns,
        [chart] if chart else [],
        _part(len(targets), answer["targets_that_fit"]),
    )


def _images(_: dict, answer: dict) -> ChatTable | None:
    images = answer.get("shown", [])
    if len(images) < 2:
        return None
    return _table(
        f"Images, {answer['order'].replace('to_review', 'to review')}",
        {
            "Image": [i["image"] for i in images],
            "Targets": [i["targets"] for i in images],
            "To review": [i["still_to_review"] for i in images],
            "Removed by filters": [i["removed_by_filters"] for i in images],
            "Under clouds, %": [i["hidden_by_clouds_percent"] for i in images],
        },
        ["Targets"],
        _part(len(images), answer["images_that_fit"]),
    )


def _library(_: dict, answer: dict) -> ChatTable | None:
    kinds = answer.get("images_by_satellite", {})
    if len(kinds) < 2:
        return None
    columns = {"Satellite": list(kinds), "Images": list(kinds.values())}
    return _table("Images by satellite", columns, ["Images"])


MAKERS = {
    "count_targets": _counted,
    "list_targets": _targets,
    "list_images": _images,
    "overview": _library,
}


def _table(title: str, columns: dict[str, list], chart: list[str], note: str = "") -> ChatTable:
    names = list(columns)
    drawn = [names.index(name) for name in chart if any(columns[name])]
    rows = [list(row) for row in zip(*columns.values(), strict=True)]
    return ChatTable(title=title, columns=names, rows=rows, chart=drawn, note=note)


def _part(shown: int, of: int) -> str:
    return f"{shown} of {of} are shown" if shown < of else ""


def _words(value: Any) -> str:
    words = str(value).replace("_", " ")
    return words[:1].upper() + words[1:]
