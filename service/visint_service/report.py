"""The written report of an area: one page that opens in any browser and prints well.

The page holds its pictures and needs nothing from outside, so it can leave the computer as one
file. The lanes, the places where targets lie and the crowding go beside it for a map program.
"""

from __future__ import annotations

import base64
import io
import math
import shutil
from collections.abc import Sequence
from datetime import datetime
from html import escape
from pathlib import Path

import numpy as np
import rasterio
import shapefile
from PIL import Image
from rasterio.transform import from_bounds
from visint_contracts.api import Bar, Finding, Insights, Language
from visint_worker.align import mercator
from visint_worker.land import METRES_PER_DEGREE, LandMap

from .language import page as translated
from .shapefiles import WGS84

SATELLITE = {"S1": "Sentinel-1", "S2": "Sentinel-2", "L8": "Landsat 8", "L9": "Landsat 9"}
KIND = {
    "optical-optical": "Optical to optical",
    "radar-radar": "Radar to radar",
    "optical-radar": "Optical to radar",
}
TOPICS = {
    "area": "The area as a whole",
    "crowding": "Where the targets are",
    "traffic": "Traffic lanes and directions",
    "standing": "Where targets lie still",
    "spacing": "Distances between targets",
    "time": "Days and hours",
    "targets": "The targets themselves",
}
WITHOUT_MOTION = TOPICS | {"standing": "Where many targets lie"}
ODD = {
    "against_lane": "Against the direction of a lane",
    "same_spot": "Something at the same spot in most images",
    "side_by_side": "Two targets side by side",
    "alone": "Standing alone",
}
AIS = {
    "matched": "matched", "no_match": "no AIS target here", "ambiguous": "more than one fits",
    "unreliable": "AIS not to be trusted here", "no_coverage": "no AIS near here",
}  # fmt: skip
# From pale to deep, each step darker than the one before, so that it also prints in grey.
RAMP = (
    (253, 231, 200),
    (250, 190, 130),
    (236, 130, 92),
    (196, 68, 86),
    (125, 28, 86),
    (58, 12, 62),
)
SEA, LAND = (222, 233, 238), (233, 227, 214)
MOST_ODD = 25
STYLE = """
body{font:15px/1.5 "Segoe UI",system-ui,sans-serif;color:#10213a;max-width:60rem;margin:2rem auto;padding:0 1.2rem}
h1{font-size:2rem;line-height:1.15;margin:0 0 .3rem}h2{font-size:1.3rem;margin:2.2rem 0 .5rem;break-after:avoid}
p{margin:.4rem 0}.soft,.on{color:#4c5b70}.on{font-size:.88rem;display:block}
ul{padding-inline-start:1.1rem}li{margin:.55rem 0}.maybe::before{content:"Possible: ";font-weight:600;color:#8a4b00}
table{border-collapse:collapse;width:100%;font-size:.9rem;margin:.6rem 0}th,td{text-align:start;padding:.3rem .5rem;border-bottom:1px solid #cfd7dc;vertical-align:top}
th{font-weight:600;color:#4c5b70}td.n,th.n{text-align:end;font-variant-numeric:tabular-nums}thead{display:table-header-group}tr{break-inside:avoid}
figure{margin:1rem 0;break-inside:avoid}figcaption{color:#4c5b70;font-size:.88rem}svg{direction:ltr;width:100%;height:auto;display:block}.two svg{max-width:29rem}
.two{display:grid;grid-template-columns:repeat(auto-fit,minmax(17rem,1fr));gap:1rem 1.6rem}.two figure{margin:.4rem 0}
.key{display:inline-block;width:9rem;height:.7rem;vertical-align:middle;margin:0 .4rem;border:1px solid #cfd7dc}
[dir=rtl] .maybe::before{content:"אפשרי: "}[dir=rtl] .key{transform:scaleX(-1)}
.warn{border:2px solid #a92a1c;border-radius:.4rem;padding:.6rem .9rem}
@media print{body{margin:0;max-width:none;font-size:11pt}@page{size:A4;margin:16mm}}
"""


def many(count: int, one: str) -> str:
    return f"{count:,} {one}{'' if count == 1 else 's'}"


def write(
    found: Insights, folder: Path, area: Path, now: datetime, language: Language = "en"
) -> tuple[Path, list[str]]:
    """Makes a new folder with the report and its layers. It appears only when it is complete."""
    name = f"Area report {now:%Y-%m-%d %H%M%S}"
    target, draft = folder / name, folder / f".{name}"
    shutil.rmtree(draft, ignore_errors=True)
    draft.mkdir(parents=True)
    try:
        (draft / "report.html").write_text(translated(page(found, area, now), language), "utf-8")
        if found.lanes:
            _lanes(found, draft / "lanes")
        if found.places:
            _places(found, draft / "standing_areas")
        _crowding(found, draft / "crowding.tif")
        draft.rename(target)
    except BaseException:
        shutil.rmtree(draft, ignore_errors=True)
        raise
    return target, sorted(file.name for file in target.iterdir())


# ---- layers for a map program ----


def _save_shapes(path: Path, kind: int, fields: Sequence[tuple], rows: Sequence[tuple]) -> None:
    with shapefile.Writer(str(path), kind, encoding="utf-8") as file:
        for field in fields:
            file.field(*field)
        for points, values in rows:
            if kind == shapefile.POLYLINE:
                file.line([points])
            else:  # an outer ring runs clockwise in a shapefile
                turn = sum(
                    (b[0] - a[0]) * (b[1] + a[1])
                    for a, b in zip(points, points[1:] + points[:1], strict=True)
                )
                file.poly([points if turn > 0 else points[::-1]])
            file.record(*[-9999 if v is None else v for v in values])
    path.with_suffix(".prj").write_text(WGS84, "ascii")
    path.with_suffix(".cpg").write_text("UTF-8", "ascii")


def _lanes(found: Insights, path: Path) -> None:
    fields = (
        ("NAME", "C", 12), ("STRENGTH", "C", 10), ("COURSE", "N", 8, 0), ("LENGTH_KM", "N", 8, 1),
        ("WIDTH_KM", "N", 8, 1), ("TARGETS", "N", 8, 0), ("IMAGES", "N", 8, 0),
        ("SPEED_KN", "N", 8, 1), ("A_DAY", "N", 8, 1), ("GAP_KM", "N", 8, 1),
    )  # fmt: skip
    rows = [
        (
            [list(p) for p in lane.line],
            (lane.name, lane.strength, lane.course_deg, lane.length_km, lane.width_km, lane.targets,
             lane.images, lane.speed_kn, lane.a_day, lane.gap_km),
        )
        for lane in found.lanes
    ]  # fmt: skip
    _save_shapes(path, shapefile.POLYLINE, fields, rows)


def _places(found: Insights, path: Path) -> None:
    outlines = {
        f["properties"]["name"]: f["geometry"]["coordinates"][0]
        for f in found.shapes["features"]
        if f["properties"]["kind"] == "place"
    }
    fields = (
        ("NAME", "C", 12), ("TARGETS", "N", 8, 0), ("IMAGES", "N", 8, 0), ("AT_ONCE", "N", 8, 1),
        ("LEAST", "N", 8, 0), ("MOST", "N", 8, 0), ("LENGTH_M", "N", 8, 0), ("GAP_M", "N", 8, 0),
        ("NEAR_SHORE", "C", 3),
    )  # fmt: skip
    rows = [
        (
            [list(p) for p in outlines[p_.name]],
            (p_.name, p_.targets, p_.images, p_.at_once, p_.least, p_.most, p_.length_m, p_.gap_m,
             "yes" if p_.near_shore else "no"),
        )
        for p_ in found.places
    ]  # fmt: skip
    _save_shapes(path, shapefile.POLYGON, fields, rows)


def _crowding(found: Insights, path: Path) -> None:
    grid = found.grid
    names = ("all", "moving", "standing", "occupied", "seen")
    left, bottom = mercator(grid.west, grid.south)
    right, top = mercator(grid.east, grid.north)
    with rasterio.open(
        path, "w", driver="GTiff", width=grid.columns, height=grid.rows, count=len(names),
        dtype="float32", crs="EPSG:3857", nodata=-9999, compress="deflate",
        transform=from_bounds(left, bottom, right, top, grid.columns, grid.rows),
    ) as file:  # fmt: skip
        for band, name in enumerate(names, 1):
            file.write(_values(found, name, -9999).astype("float32"), band)
            file.set_band_description(band, name)


def _values(found: Insights, name: str, empty: float) -> np.ndarray:
    values = [empty if v is None else v for v in getattr(found.grid, name)]
    return np.array(values, float).reshape(found.grid.rows, found.grid.columns)


# ---- the page ----


def page(found: Insights, area: Path, now: datetime) -> str:
    first, last = found.first_utc, found.last_utc
    where = {
        "both": "seen by both radar and optical images",
        "repeat": "seen by at least two images",
        "single": "seen by the one image there is",
    }[found.basis]
    grid = found.grid
    lon, lat = (grid.west + grid.east) / 2, (grid.south + grid.north) / 2
    parts = [
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><title>Targets in the area</title>"
        f"<meta name='viewport' content='width=device-width'><style>{STYLE}</style></head><body>",
        "<h1>The targets in this area</h1>",
        f"<p class='soft'>Around {_place(lon, lat)}. {many(len(found.images), 'image')} on {many(found.days, 'day')} "
        f"from {first:%d %B %Y} to {last:%d %B %Y}. Written {now:%d %B %Y, %H:%M}.</p>",
    ]
    if found.withheld:
        topics = ", ".join(TOPICS[t].lower() for t in found.withheld)
        parts.append(
            f"<p class='warn'><b>A check failed.</b> These parts are left out: {topics}. See Checks below.</p>"
        )
    parts += [
        "<h2>In short</h2>",
        _list([f for f in _short(found.findings)]),
        _map(found, area, "all", f"Targets on {found.per_km2:,} km² at once, on average"),
        f"<p>This report counts only places {where}{', inside the drawn area' if found.limited else ''}: "
        f"{found.area_km2:,.0f} km² of ground. It counts only targets that were kept in the review. "
        "A sighting is one target in one image, so a target that stays for a week can be counted several times.</p>",
    ]
    for topic, title in (TOPICS if found.motion else WITHOUT_MOTION).items():
        told = [f for f in found.findings if f.topic == topic]
        extra = _extra(found, topic, area)
        if told or extra:
            parts += [f"<h2>{title}</h2>", _list(told), extra]
    parts += [_odd(found), _accuracy(found), _checks(found), _limits(found), "</body></html>"]
    return "\n".join(part for part in parts if part)


def _place(lon: float, lat: float) -> str:
    return f"{abs(lat):.2f}° {'S' if lat < 0 else 'N'}, {abs(lon):.2f}° {'W' if lon < 0 else 'E'}"


def _short(findings: Sequence[Finding]) -> list[Finding]:
    """The first clear finding of each topic."""
    picked = []
    for topic in TOPICS:
        picked += [f for f in findings if f.topic == topic and f.strength == "clear"][:1]
    return picked[:6] or list(findings[:3])


def _list(findings: Sequence[Finding]) -> str:
    if not findings:
        return ""
    items = "".join(
        f"<li{'' if f.strength == 'clear' else ' class=maybe'}>{escape(f.text)}<span class='on'>{escape(f.based_on)}.</span></li>"
        for f in findings
    )
    return f"<ul>{items}</ul>"


def _table(head: Sequence[str], rows: Sequence[Sequence[object]], numbers: str = "") -> str:
    """`numbers` holds an n for each column that is a number."""
    right = [" class=n" if k < len(numbers) and numbers[k] == "n" else "" for k in range(len(head))]
    top = "".join(f"<th{c}>{escape(h)}</th>" for c, h in zip(right, head, strict=True))
    body = "".join(
        "<tr>"
        + "".join(
            f"<td{c}>{escape('' if v is None else str(v))}</td>"
            for c, v in zip(right, row, strict=True)
        )
        + "</tr>"
        for row in rows
    )
    return f"<table><thead><tr>{top}</tr></thead><tbody>{body}</tbody></table>"


def _extra(found: Insights, topic: str, area: Path) -> str:
    if topic in found.withheld:
        return ""
    if topic == "crowding":
        return _map(
            found, area, "occupied", f"Share of images with a target within {_near(found.near_m)}"
        )
    if topic == "traffic":
        table = _table(
            ["Lane", "Towards", "Length km", "Width km", "Targets", "Images", "Knots", "Targets a day", ""],
            [
                [
                    lane.name, f"{lane.towards}, {lane.course_deg:.0f}°", lane.length_km, lane.width_km,
                    lane.targets, f"{lane.images} of {lane.images_seen}", lane.speed_kn,
                    f"{lane.a_day:.0f} ({lane.a_day_low:.0f} to {lane.a_day_high:.0f})" if lane.a_day else "",
                    lane.strength,
                ]
                for lane in found.lanes
            ],
            " .nnnnnn",
        )  # fmt: skip
        figure = _rose(found.courses) if sum(b.value for b in found.courses) >= 5 else ""
        charts = f"<div class='two'>{figure}{_bars('Speed of moving targets', found.speeds)}</div>"
        return (table if found.lanes else "") + (
            charts if figure or any(b.value for b in found.speeds) else ""
        )
    if topic == "standing" and found.places:
        return _table(
            ["", "Place", "Targets at a time", "Least and most", "Median length", "To the next target", "Images"],
            [
                [
                    p.name, _place(p.lon, p.lat) + (", near shore" if p.near_shore else ""), p.at_once,
                    f"{p.least} to {p.most}" if p.least < p.most else p.most, p.length_m and f"{p.length_m:.0f} m",
                    p.gap_m and f"{p.gap_m:.0f} m", f"{p.images} of {p.images_seen}",
                ]
                for p in found.places
            ],
            "  nnnnn",
        )  # fmt: skip
    if topic == "spacing":
        charts = [
            _bars(title, gaps.bars)
            for title, gaps in (
                ("From each moving target to the next moving target", found.moving_gaps),
                (
                    "From each standing target to the next standing target"
                    if found.motion
                    else "From each target to the next target",
                    found.standing_gaps,
                ),
            )
            if gaps
        ]
        return f"<div class='two'>{''.join(charts)}</div>" if charts else ""
    if topic == "time":
        return _table(
            [
                "Taken, UTC", "By the sun", "Satellite", "Area seen", "Targets",
                *(["Moving", "Standing"] if found.motion else []), f"On {found.per_km2:,} km²",
            ],
            [
                [
                    f"{i.time_utc:%Y-%m-%d %H:%M}", i.clock, SATELLITE[i.satellite], f"{i.seen_share:.0%}",
                    i.targets, *([i.moving, i.standing] if found.motion else []),
                    "too little seen" if i.density is None else f"{i.density:.1f}",
                ]
                for i in found.images
            ],
            "   nnnnn",
        )  # fmt: skip
    if topic == "targets":
        types = [
            Bar(name=b.name if b.name != "sar" else "search and rescue", value=b.value)
            for b in found.types
        ]
        ais = [Bar(name=AIS.get(b.name, b.name), value=b.value) for b in found.ais]
        charts = [
            _bars("Length", found.lengths),
            _bars("Class", types),
            _bars("Compared with AIS", ais),
        ]
        return f"<div class='two'>{''.join(charts)}</div>"
    return ""


def _odd(found: Insights) -> str:
    if not found.odd:
        return ""
    times = {i.id: i for i in found.images}
    order = sorted(found.odd, key=lambda o: list(ODD).index(o.why))
    rows = [
        [
            ODD[o.why], o.about, f"{o.lat:.4f}, {o.lon:.4f}",
            f"{SATELLITE[times[o.image_id].satellite]}, {times[o.image_id].time_utc:%Y-%m-%d %H:%M}",
        ]
        for o in order[:MOST_ODD]
    ]  # fmt: skip
    more = len(found.odd) - len(rows)
    return (
        "<h2>Targets that do not fit the pattern</h2><p>These follow from the places and courses alone. They are a list to look at, not a judgement.</p>"
        + _table(["What", "Why", "Latitude, longitude", "Image"], rows)
        + (f"<p class='soft'>{more} more are on the Insights screen.</p>" if more > 0 else "")
    )


def _radar_shift(found: Insights) -> str:
    text = "A radar also draws a moving target beside its true place, by up to some hundred metres. This was taken back wherever speed and heading are known"
    if found.not_corrected:
        return f"{text}, which leaves {many(found.not_corrected, 'moving target')} uncorrected.</p>"
    return f"{text}.</p>"


def _accuracy(found: Insights) -> str:
    a = found.accuracy
    if not a.pairs:
        return ""
    names = {i.id: f"{SATELLITE[i.satellite]}, {i.time_utc:%Y-%m-%d %H:%M}" for i in found.images}
    told = [
        f"{KIND[kind]}: {a.typical_m[kind]:.0f} m apart in the middle case"
        for kind in KIND
        if kind in a.typical_m
    ]
    text = (
        "<p>The coast was compared in each pair of images, in many small pieces, to see how far one image lies from the other. "
        + ". ".join(told)
        + (". " if told else "")
    )
    if a.corrected:
        text += f"The targets of {many(len(a.corrected), 'radar image')} were moved by what was measured, so that they fit the optical images. "
    if a.not_measured:
        text += f"For {many(len(a.not_measured), 'radar image')} it could not be measured, so their targets stay where the image shows them. "
    if a.disagreement_m is not None:
        text += f"Two optical images were asked about each radar image, and their answers differ by at most {a.disagreement_m:.0f} m. "
    if not found.motion:
        text += "</p>"
    else:
        text += _radar_shift(found)
    rows = [
        [
            KIND[p.kind], names[p.first], names[p.second],
            "not measured" if p.east_m is None else f"{abs(p.east_m):.0f} m {'E' if p.east_m >= 0 else 'W'}, {abs(p.north_m):.0f} m {'N' if p.north_m >= 0 else 'S'}",
            "" if p.doubt_m is None else f"{p.doubt_m:.0f} m", p.squares, "yes" if p.good else "no",
        ]
        for p in a.pairs
    ]  # fmt: skip
    head = [
        "Pair",
        "First image",
        "Second image",
        "Second lies",
        "Within",
        "Pieces of coast",
        "Used",
    ]
    return f"<h2>How well the images lie on each other</h2>{text}{_table(head, rows, '    nn')}"


def _checks(found: Insights) -> str:
    rows = [[c.what, c.first, c.second, "agree" if c.passed else "DIFFER"] for c in found.checks]
    return (
        "<h2>Checks</h2><p>Each of these was worked out twice, in two different ways. Where the two differ, everything that rests on the number is left out.</p>"
        + _table(["What", "First way", "Second way", ""], rows)
    )


def _limits(found: Insights) -> str:
    points = [
        "Each image shows one moment. What happens between the images, and at other hours of the day, is not known.",
        "Small targets are often missed. Numbers of targets are numbers of visible targets.",
        "Lengths, speeds and types are estimates from the images."
        if found.motion
        else "Lengths and classes are estimates from the images.",
        "The distance to the next target ignores targets just outside the area, so it can be too large at the edge.",
    ]
    if found.motion:
        points += [
            "A moving target with no sign of movement in the image counts as standing, so there are probably more moving targets than counted.",
            "Targets a day in a lane is an estimate from the targets in the lane and their speed. It assumes that the days with an image are like the others. The range in brackets covers chance only, not errors of the speed.",
        ]
    if found.left_out:
        points.insert(
            0,
            f"{many(len(found.left_out), 'image')} of this area still had targets to review and {'is' if len(found.left_out) == 1 else 'are'} not in this report.",
        )
    if not found.coast_known:
        points.insert(
            0,
            "The coastline package does not cover this area. Land and water count alike, so the numbers of targets on each square kilometre are too low.",
        )
    if found.basis != "both":
        points.insert(
            0,
            "Only one kind of satellite looked here, so nothing could be compared between radar and optical images.",
        )
    return (
        "<h2>What this cannot tell</h2><ul>"
        + "".join(f"<li>{escape(p)}</li>" for p in points)
        + "</ul>"
    )


# ---- pictures ----


def colour(share: np.ndarray) -> np.ndarray:
    """From 0 to 1 along the ramp."""
    at = np.clip(share, 0, 1) * (len(RAMP) - 1)
    return np.stack([np.interp(at, range(len(RAMP)), [c[k] for c in RAMP]) for k in range(3)], -1)


def _png(pixels: np.ndarray) -> str:
    result = io.BytesIO()
    Image.fromarray(pixels.astype(np.uint8), "RGBA" if pixels.shape[2] == 4 else "RGB").save(
        result, "PNG"
    )
    return "data:image/png;base64," + base64.b64encode(result.getvalue()).decode()


def _ground(found: Insights, area: Path, width: int, height: int) -> np.ndarray:
    """Land and sea, as far as the coastline is known."""
    grid = found.grid
    lon, lat = (grid.west + grid.east) / 2, (grid.south + grid.north) / 2
    wide = METRES_PER_DEGREE * math.cos(math.radians(lat))
    reach = (
        max((grid.east - grid.west) * wide, (grid.north - grid.south) * METRES_PER_DEGREE)
        / 2
        * 1.02
    )
    step = 2 * reach / 1200
    pixels = np.full((height, width, 3), SEA, float)
    land = LandMap(area / "land")
    try:
        known = land.grid(lon, lat, reach, step)
    except KeyError:
        return pixels
    finally:
        land.close()
    top, bottom = mercator(0, grid.north)[1], mercator(0, grid.south)[1]
    ys = top + (np.arange(height) + 0.5) / height * (bottom - top)
    lats = np.degrees(2 * np.arctan(np.exp(ys / 20037508.342789244 * math.pi)) - math.pi / 2)
    lons = grid.west + (np.arange(width) + 0.5) / width * (grid.east - grid.west)
    rows = np.clip(((lat - lats) * METRES_PER_DEGREE + reach) / step, 0, len(known) - 1).astype(int)
    columns = np.clip(((lons - lon) * wide + reach) / step, 0, len(known) - 1).astype(int)
    pixels[known[np.ix_(rows, columns)]] = LAND
    return pixels


def _near(metres: float) -> str:
    return f"{metres:.0f} m" if metres < 1000 else f"{metres / 1000:g} km"


def _map(found: Insights, area: Path, layer: str, title: str) -> str:
    grid = found.grid
    width = 1000
    height = max(200, min(1400, round(width * grid.rows / grid.columns)))
    values = _values(found, layer, math.nan)
    if np.isnan(values).all():
        most = 1.0
    else:
        most = 1.0 if layer == "occupied" else float(np.nanpercentile(values, 99.5)) or 1.0
    rows = np.arange(height) * grid.rows // height
    columns = np.arange(width) * grid.columns // width
    share = (values / most)[np.ix_(rows, columns)]
    ground = _ground(found, area, width, height)
    show = ~np.isnan(share) & (share > 0.02) & (ground == SEA).all(axis=2)
    pixels = np.where(show[..., None], colour(np.nan_to_num(share)), ground)
    left, bottom = mercator(grid.west, grid.south)
    right, top = mercator(grid.east, grid.north)

    def at(point: Sequence[float]) -> str:
        x, y = mercator(point[0], point[1])
        return (
            f"{(x - left) / (right - left) * width:.1f},{(top - y) / (top - bottom) * height:.1f}"
        )

    def path(points: Sequence[Sequence[float]]) -> str:
        return " ".join(at(p) for p in points)

    marks, labels = [], 0
    for feature in found.shapes["features"]:
        about, where = feature["properties"], feature["geometry"]["coordinates"]
        if about["kind"] == "area":
            marks.append(
                f"<polygon points='{path(where[0])}' fill='none' stroke='#10213a' stroke-width='2'/>"
            )
        elif about["kind"] == "target" and layer == "all":
            x, y = at(where).split(",")
            if about["moving"] and about["course"] is not None:
                marks.append(
                    f"<path d='M0,-7L4,6L0,3L-4,6Z' transform='translate({x} {y}) rotate({about['course']})' fill='#0b6463' stroke='#fff'/>"
                )
            else:
                marks.append(
                    f"<circle cx='{x}' cy='{y}' r='2.6' fill='#10213a' stroke='#fff' stroke-width='.8'/>"
                )
        elif about["kind"] == "place" and found.places:
            x, y = at(max(where[0], key=lambda p: p[1])).split(",")
            marks.append(
                f"<polygon points='{path(where[0])}' fill='none' stroke='#7a4a00' stroke-width='2.5'/>"
            )
            marks.append(_label(float(x), float(y) - 6, about["name"]))
        elif about["kind"] == "lane-line" and found.lanes:
            dash = "" if about["strength"] == "clear" else " stroke-dasharray='10 7'"
            marks.append(
                f"<polyline points='{path(where)}' fill='none' stroke='#fff' stroke-width='7'/>"
            )
            marks.append(
                f"<polyline points='{path(where)}' fill='none' stroke='#0b6463' stroke-width='4'{dash} marker-end='url(#tip)'/>"
            )
            x, y = at(where[len(where) // 2]).split(",")
            lower = 28 if labels % 2 else -10  # two lanes often run side by side
            labels += 1
            marks.append(_label(float(x) + 10, float(y) + lower, about["name"]))
    scale = next(
        k
        for k in (100, 50, 20, 10, 5, 2, 1, 0.5, 0.2, 0.1, 0.05)
        if k * 1000 / grid.cell_m / grid.columns * width < 260
    )
    bar = scale * 1000 / grid.cell_m / grid.columns * width
    ramp = ",".join(f"rgb{c}" for c in RAMP)
    top_text = "all images" if layer == "occupied" else f"{most:.1f} or more"
    note = ""
    if layer == "all" and found.motion:
        note = " Arrows are moving targets and dots are standing targets. Green lines are lanes and brown outlines are places where targets lie still."
    elif layer == "all":
        note = " Dots are targets. Brown outlines are places where many targets lie."
    return (
        f"<figure><svg viewBox='0 0 {width} {height}' role='img' aria-label='{escape(title)}'>"
        "<defs><marker id='tip' viewBox='0 0 10 10' refX='6' refY='5' markerWidth='4.5' markerHeight='4.5' orient='auto'><path d='M0,0L10,5L0,10Z' fill='#0b6463'/></marker></defs>"
        f"<image href='{_png(pixels)}' width='{width}' height='{height}'/>{''.join(marks)}"
        f"<rect x='14' y='{height - 44}' width='{bar + 20:.0f}' height='32' fill='#fff' opacity='.85'/>"
        f"<path d='M24,{height - 26}v6h{bar:.0f}v-6' fill='none' stroke='#10213a' stroke-width='2'/><text x='24' y='{height - 30}' font-size='13'>{scale:g} km</text>"
        f"</svg><figcaption>{escape(title)}: 0<span class='key' style='background:linear-gradient(90deg,{ramp})'></span>{top_text}.{note}</figcaption></figure>"
    )


def _label(x: float, y: float, text: str) -> str:
    return f"<text x='{x:.0f}' y='{max(16, y):.0f}' font-size='17' font-weight='600' fill='#10213a' stroke='#fff' stroke-width='4' paint-order='stroke'>{escape(text)}</text>"


def _bars(title: str, bars: Sequence[Bar]) -> str:
    total = sum(b.value for b in bars)
    if not total:
        return ""
    most = max(b.value for b in bars)
    lines = []
    for n, b in enumerate(bars):
        y = n * 26
        long = b.value / most * 190
        lines.append(
            f"<text x='138' y='{y + 17}' text-anchor='end' font-size='13'>{escape(b.name)}</text>"
            f"<rect x='146' y='{y + 4}' width='{long:.1f}' height='17' rx='2' fill='#0b6463'/>"
            f"<text x='{152 + long:.1f}' y='{y + 17}' font-size='13'>{b.value:,.0f}</text>"
        )
    return f"<figure><figcaption><b>{escape(title)}</b>, {many(round(total), 'sighting')}</figcaption><svg viewBox='0 0 380 {len(bars) * 26}'>{''.join(lines)}</svg></figure>"


def _rose(bars: Sequence[Bar]) -> str:
    most = max(b.value for b in bars) or 1
    parts = [f"<circle r='{r}' fill='none' stroke='#cfd7dc'/>" for r in (45, 90)]
    for n, b in enumerate(bars):
        if b.value:
            far = 90 * math.sqrt(b.value / most)  # so that the surface shows the number
            ends = [math.radians(n * 22.5 + side) for side in (-10, 10)]
            (x1, y1), (x2, y2) = ((far * math.sin(a), -far * math.cos(a)) for a in ends)
            parts.append(
                f"<path d='M0,0L{x1:.1f},{y1:.1f}A{far:.1f},{far:.1f} 0 0 1 {x2:.1f},{y2:.1f}Z' fill='#0b6463'/>"
            )
    for text, x, y in (("N", 0, -96), ("E", 102, 5), ("S", 0, 108), ("W", -102, 5)):
        parts.append(f"<text x='{x}' y='{y}' text-anchor='middle' font-size='13'>{text}</text>")
    total = many(round(sum(b.value for b in bars)), "target")
    return f"<figure><figcaption><b>Where moving targets head</b>, {total}</figcaption><svg viewBox='-190 -115 380 230'>{''.join(parts)}</svg></figure>"
