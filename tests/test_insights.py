"""Made-up seas with a known answer. The insights must find it, and nothing that is not there."""

import html
import json
import math
import re
import sys
import uuid
from datetime import datetime
from pathlib import Path

import numpy as np
import pytest
import rasterio
import shapefile
from visint_service import insights, patterns, pdf, report, study
from visint_service.insights import InsightsMaker, within
from visint_service.jobs import JobProblem
from visint_service.store import Store
from visint_worker import align
from visint_worker.area import inside
from visint_worker.radar import Radar

from .conftest import Uses

BOX = (56.0, 24.5, 57.0, 25.5)  # west, south, east, north
KM_EAST = 1 / (111.32 * math.cos(math.radians(25)))  # degrees
KM_NORTH = 1 / 110.77


def ring(west, south, east, north):
    return [[west, south], [east, south], [east, north], [west, north], [west, south]]


class Sea:
    """A library with images and targets, without the images themselves."""

    def __init__(self, folder):
        self.folder = folder
        self.store = Store(folder / "project.db")
        self.maker = InsightsMaker(
            self.store, folder / "insights", folder / "area", ("missing",), Uses()
        )
        self.dice = np.random.default_rng(7)
        self.compared = {}
        self.maker.compared = lambda pairs, middle: {
            (a.id, b.id): self.compared.get((a.id, b.id)) for a, b in pairs
        }

    def image(self, satellite, day, box=BOX, area=None, hidden=None, hour=7):
        number = uuid.uuid4().hex
        with self.store.transaction() as db:
            db.execute(
                """INSERT INTO image (id, checksum, name, satellite, product_type, time_utc,
                      orbit_direction, footprint, path, in_library, usable_area, added_utc)
                   VALUES (?, ?, ?, ?, 'x', ?, ?, ?, 'x', 0, ?, 'x')""",
                (
                    number, number, number, satellite, f"2026-11-{day:02}T{hour:02}:00:00Z",
                    "ASCENDING" if satellite == "S1" else None,
                    json.dumps({"type": "Polygon", "coordinates": [ring(*box)]}),
                    json.dumps({"share": 0.1, "outline": hidden}) if hidden else None,
                ),
            )  # fmt: skip
            db.execute(
                """INSERT INTO job (id, image_id, state, position, settings, detector,
                                    detector_version, created_utc)
                   VALUES (?, ?, 'done', 1, ?, 'x', 'x', 'x')""",
                (number, number, json.dumps({"area": area})),
            )
        return number

    def target(self, image, lon, lat, course=None, speed=None, review="accepted", length=120.0):
        moving = "standing" if course is None else "moving"
        target_id = str(uuid.uuid4())
        with self.store.transaction() as db:
            db.execute(
                """INSERT INTO detection (id, image_id, job_id, source, lon, lat, score, length_m,
                      heading_deg, speed_kn, motion, motion_by, review, zone)
                   VALUES (?, ?, ?, 'auto', ?, ?, 0.9, ?, ?, ?, ?, 'model', ?, 'x')""",
                (target_id, image, image, lon, lat, length, course, speed, moving, review),
            )
        return target_id


@pytest.fixture
def sea(tmp_path):
    return Sea(tmp_path)


def busy(sea, days=6):
    """Two opposite lanes 6 km apart, an anchorage and a few targets that sail anywhere."""
    images = [sea.image("S2" if n % 2 else "S1", n + 1) for n in range(days)]
    dice = sea.dice
    for image in images:
        for course, aside in ((135, 0), (315, 6)):
            for along in np.sort(dice.uniform(-35, 35, 5)):
                off = aside + dice.normal(0, 0.4)
                sin, cos = math.sin(math.radians(135)), math.cos(math.radians(135))
                east, north = along * sin + off * cos, along * cos - off * sin
                sea.target(
                    image, 56.5 + east * KM_EAST, 25 + north * KM_NORTH,
                    (course + dice.normal(0, 4)) % 360, 12.0,
                )  # fmt: skip
        for _ in range(8):
            east, north = dice.normal(0, 1.2, 2)
            sea.target(image, 56.2 + east * KM_EAST, 24.7 + north * KM_NORTH, length=200.0)
    return images


def test_finds_the_lanes_and_the_anchorage(sea):
    busy(sea)
    found = sea.maker.make()
    assert found.basis == "both" and found.targets == 6 * 18 and not found.withheld
    assert all(check.passed for check in found.checks)
    assert sorted(round(lane.course_deg / 45) for lane in found.lanes) == [3, 7]
    for lane in found.lanes:
        assert lane.strength == "clear" and lane.images == 6
        assert lane.length_km > 40 and lane.width_km < 2
        # 5 targets on 70 km at 12 knots: 5 / 70 * 12 * 1.852 * 24
        assert lane.a_day_low < 38 < lane.a_day_high
    [place] = found.places
    assert math.hypot((place.lon - 56.2) / KM_EAST, (place.lat - 24.7) / KM_NORTH) < 1
    assert place.at_once == 8 and place.least == place.most == 8
    assert any("side by side in opposite" in finding.text for finding in found.findings)


def test_chance_makes_no_pattern(sea):
    """Targets anywhere, with any course: in forty such seas hardly a lane may appear."""
    dice = np.random.default_rng(3)
    lanes = 0
    for _ in range(40):
        x, y = dice.uniform(-40_000, 40_000, (2, 80))
        course, look = dice.uniform(0, 360, 80), dice.integers(0, 6, 80)
        least = patterns.least_by_chance(x, y, 60)
        lanes += bool(patterns.lanes(x, y, course, look, least))
    assert lanes <= 5


@pytest.mark.parametrize("days", [6, 24])
def test_a_lane_through_a_busy_place_stays_found_with_more_images(days):
    dice = np.random.default_rng(3)
    rows = []
    for day in range(days):
        for east, north, course in dice.uniform((-27, -17, 0), (27, 17, 360), (36, 3)):
            rows.append((east, north, course, day))
        for course in (70, 250):
            for along, aside, turn in zip(
                dice.uniform(-6, 6, 4), dice.normal(0, 0.6, 4), dice.normal(0, 10, 4), strict=True
            ):
                sin, cos = math.sin(math.radians(70)), math.cos(math.radians(70))
                east, north = along * sin + aside * cos - 20, along * cos - aside * sin
                rows.append((east, north, (course + turn) % 360, day))
    x, y, course, look = np.array(rows).T
    x, y, look = x * 1000, y * 1000, look.astype(int)
    found = patterns.lanes(x, y, course, look, patterns.least_by_chance(x, y))
    assert sorted(round(lane.course / 20) for lane in found) in ([3, 12], [4, 12], [3, 13], [4, 13])
    # The same places with courses drawn by lot hold no lane.
    course = dice.uniform(0, 360, len(x))
    assert not patterns.lanes(x, y, course, look, patterns.least_by_chance(x, y))


def test_counts_only_where_both_kinds_looked_and_inside_the_area(sea):
    radar = sea.image("S1", 1, (56.0, 24.5, 56.6, 25.5))
    optical = sea.image("S2", 2, (56.3, 24.5, 57.0, 25.5))
    kept = [sea.target(radar, 56.4, 25), sea.target(optical, 56.5, 25)]
    sea.target(radar, 56.1, 25)  # no optical image there
    sea.target(optical, 56.9, 25)
    sea.target(optical, 56.5, 24.6)  # outside the drawn area
    sea.target(optical, 56.45, 25.1, review="declined")
    area = {"type": "Polygon", "coordinates": [ring(56.0, 24.8, 57.0, 25.5)]}
    found = sea.maker.make([radar, optical], area)
    shown = [
        f["properties"]["id"]
        for f in found.shapes["features"]
        if f["properties"]["kind"] == "target"
    ]
    assert sorted(shown) == sorted(kept) and found.targets == 2
    assert found.area_km2 == pytest.approx(0.3 / KM_EAST * 0.7 / KM_NORTH, rel=0.03)


def test_the_area_of_the_job_limits_it_too(sea):
    area = ring(56.4, 24.8, 56.6, 25.2)
    images = [sea.image("S1", 1, area=area), sea.image("S2", 2)]
    for image in images:
        sea.target(image, 56.5, 25)
        sea.target(image, 56.7, 25)
    found = sea.maker.make()
    # The optical image searched more, but only the radar image's part is seen by both.
    assert found.targets == 2 and found.limited


def test_clouds_are_no_empty_sea(sea):
    """The optical image sees half. Where it looked it has as many targets as the radar image."""
    cloud = {"type": "MultiPolygon", "coordinates": [[ring(56.5, 24.4, 57.1, 25.6)]]}
    images = [sea.image("S1", 1), sea.image("S2", 2), sea.image("S2", 3, hidden=cloud)]
    for image, lons in zip(images, [(56.2, 56.8)] * 2 + [(56.2,)], strict=True):
        for lon in lons:
            for n in range(6):
                sea.target(image, lon, 24.7 + n / 10)
    rates = [image.density for image in sea.maker.make().images]
    assert max(rates) == pytest.approx(min(rates), rel=0.03)


def test_a_port_is_measured_finer(sea):
    """Two rows of moored targets 1 km apart are two places on the map of a port, not one."""
    images = [sea.image("S1", 1), sea.image("S2", 2)]
    lon, lat = 56.5, 25.0
    for image in images:
        for east in (-0.5, 0.5):
            for north in np.linspace(-0.2, 0.2, 5):
                sea.target(image, lon + east * KM_EAST, lat + north * KM_NORTH)
    side = 1.5
    edges = ring(
        lon - side * KM_EAST, lat - side * KM_NORTH, lon + side * KM_EAST, lat + side * KM_NORTH
    )
    port = sea.maker.make(images, {"type": "Polygon", "coordinates": [edges]})
    assert port.per_km2 == 1 and port.near_m < 300
    assert port.images[0].density == pytest.approx(10 / 9, abs=0.1)
    crowd = np.array(port.grid.all, float).reshape(port.grid.rows, port.grid.columns)
    middle = crowd[port.grid.rows // 2]
    assert middle[port.grid.columns // 2] < middle.max() / 4
    assert any("on every 1 km²" in finding.text for finding in port.findings)

    wide = sea.maker.make(images)
    assert wide.per_km2 == 1000 and wide.near_m == 1500


def test_waits_for_the_review(sea):
    images = [sea.image("S1", 1), sea.image("S2", 2)]
    for image in images:
        sea.target(image, 56.5, 25)
    waiting = sea.target(images[1], 56.6, 25, review="unreviewed")
    [group] = sea.maker.areas()
    assert group.to_review == {images[1]: 1} and (group.radar, group.optical) == (1, 1)
    found = sea.maker.make()
    assert found.left_out == [images[1]] and found.basis == "single" and found.targets == 1
    with sea.store.transaction() as db:
        db.execute("UPDATE detection SET review = 'declined' WHERE id = ?", (waiting,))
    assert sea.maker.make().targets == 2  # the earlier answer is not used again
    with sea.store.transaction() as db:
        db.execute("UPDATE detection SET review = 'unreviewed'")
    with pytest.raises(JobProblem, match="Review"):
        sea.maker.make()


def test_images_of_other_places_are_another_group(sea):
    near = [sea.image("S1", 1), sea.image("S2", 2)]
    far = sea.image("S2", 3, (34, 31, 35, 32))
    assert [set(g.image_ids) for g in sea.maker.areas()] == [set(near), {far}]
    with pytest.raises(JobProblem, match="no place together"):
        sea.maker.make([near[0], far])


def test_each_job_has_its_own_areas(sea):
    near = [sea.image("S2", 1), sea.image("S1", 2), sea.image("S2", 3)]
    assert [a.within for a in sea.maker.areas_by_group()] == ["all"]
    with sea.store.transaction() as db:
        db.execute("INSERT INTO image_group VALUES ('old', 'Old', '1'), ('new', 'New', '2')")
        db.execute("UPDATE image SET group_id = 'old' WHERE id = ?", (near[0],))
        db.execute("UPDATE image SET group_id = 'new' WHERE id = ?", (near[1],))
    found = [(a.within, a.group_id, a.image_ids) for a in sea.maker.areas_by_group()]
    assert found == [
        ("group", "new", [near[1]]),
        ("group", "old", [near[0]]),
        ("none", None, [near[2]]),
        ("all", None, near),
    ]
    with sea.store.transaction() as db:
        db.execute("UPDATE image SET group_id = 'new'")
    assert [(a.within, a.group_id) for a in sea.maker.areas_by_group()] == [("group", "new")]


def test_radar_targets_go_back_to_their_place(sea):
    """Undoes the shift of a moving target and the measured shift of the whole image."""
    radar, optical = sea.image("S1", 1), sea.image("S2", 2)
    sea.compared[optical, radar] = {
        "east_m": 100.0, "north_m": -50.0, "doubt_m": 8.0, "squares": 30, "good": True,
    }  # fmt: skip
    view = Radar.of(ring(*BOX), True)
    ahead = view.shift(56.5, 25.0, 14.0, 90.0)
    assert abs(ahead) > 200
    east = 100 + ahead * math.sin(math.radians(view.track))
    north = -50 + ahead * math.cos(math.radians(view.track))
    sea.target(radar, 56.5 + east / 1000 * KM_EAST, 25 + north / 1000 * KM_NORTH, 90.0, 14.0)
    sea.target(optical, 56.5, 25.0, 90.0, 14.0)
    sea.target(radar, 56.8, 25.0, 90.0)  # no speed, so its shift is not known
    found = sea.maker.make()
    at = [
        f["geometry"]["coordinates"] for f in found.shapes["features"]
        if f["properties"]["kind"] == "target"
    ]  # fmt: skip
    for lon, lat in (at[0], at[2]):
        assert math.hypot((lon - 56.5) / KM_EAST, (lat - 25) / KM_NORTH) < 0.012  # km
    assert found.not_corrected == 1
    assert found.accuracy.corrected == {radar: (-100.0, 50.0)}


def test_a_wrong_number_is_held_back(sea, monkeypatch):
    busy(sea)
    right = patterns.nearest

    def wrong(x, y, look):
        away, other = right(x, y, look)
        return away * 1.1, other

    monkeypatch.setattr(patterns, "nearest", wrong)
    found = sea.maker.make()
    assert found.withheld == ["spacing"] and found.moving_gaps is None
    assert not any(finding.topic == "spacing" for finding in found.findings)
    assert found.lanes


def test_a_failed_check_hides_what_rests_on_it(sea, monkeypatch):
    busy(sea)
    monkeypatch.setattr(study, "_bearing", lambda line: 0.0)
    found = sea.maker.make()
    assert "traffic" in found.withheld and not found.lanes
    assert not any("Lane" in finding.text for finding in found.findings)
    kinds = {shape["properties"]["kind"] for shape in found.shapes["features"]}
    assert "lane-line" not in kinds and "target" in kinds
    assert "These parts are left out: " in report.page(found, sea.maker.area, datetime.now())


def test_only_the_lane_that_failed_is_left_out(sea, monkeypatch):
    busy(sea)
    right = study._bearing
    south_east = lambda line: 0.0 if line[0][0] < line[-1][0] else right(line)  # noqa: E731
    monkeypatch.setattr(study, "_bearing", south_east)
    found = sea.maker.make()
    assert [round(lane.course_deg / 45) for lane in found.lanes] == [7]
    assert not found.withheld and not all(check.passed for check in found.checks)
    [kept] = [s for s in found.shapes["features"] if s["properties"]["kind"] == "lane"]
    assert kept["properties"]["name"] == found.lanes[0].name


def test_the_report_holds_the_findings_and_layers(sea):
    images = busy(sea)
    made = sea.maker.report(images)
    folder = Path(made.folder)
    assert {"report.html", "lanes.shp", "standing_areas.shp", "crowding.tif"} <= set(made.files)
    text = (folder / "report.html").read_text("utf-8")
    found = sea.maker.make(images)
    for finding in found.findings:
        assert html.escape(finding.text) in text
    # One file that needs nothing from outside and can be read by itself.
    assert "http" not in text and "<script" not in text and "nan" not in text.lower().split()
    with shapefile.Reader(str(folder / "lanes")) as lanes:
        assert [r["TARGETS"] for r in lanes.records()] == [lane.targets for lane in found.lanes]
    with rasterio.open(folder / "crowding.tif") as file:
        assert file.descriptions == ("all", "moving", "standing", "occupied", "seen")
        assert file.read(5).max() == len(images)
    with pytest.raises(JobProblem):
        sea.maker.open_report("../store")


def test_something_at_the_same_spot_is_named(sea):
    images = [sea.image("S2" if n % 2 else "S1", n + 1) for n in range(5)]
    for image in images:
        sea.target(image, 56.5 + sea.dice.uniform(-20, 20) / 1000 * KM_EAST, 25.0)
    found = sea.maker.make()
    assert [odd.why for odd in found.odd].count("same_spot") == 1


def test_one_thing_at_one_spot_is_no_place_where_targets_gather(sea):
    for image in busy(sea):
        sea.target(image, 56.8, 25.3)
    found = sea.maker.make()
    assert len(found.places) == 1 and "same_spot" in {target.why for target in found.odd}


def test_a_target_in_one_of_two_crossing_ways_is_not_against_the_other(sea):
    for image in [sea.image("S2" if n % 2 else "S1", n + 1) for n in range(6)]:
        for along in np.linspace(-20, 20, 6) + sea.dice.uniform(-2, 2, 6):
            for course in (90, 270):  # both on the same line
                aside = sea.dice.normal(0, 0.4)
                sea.target(image, 56.5 + along * KM_EAST, 25 + aside * KM_NORTH, course, 12.0)
    found = sea.maker.make()
    assert len(found.lanes) == 2
    assert not [target for target in found.odd if target.why == "against_lane"]


def test_facts_are_small_and_plain(sea):
    busy(sea)
    facts = sea.maker.facts()
    assert json.loads(json.dumps(facts)) == facts
    assert "grid" not in facts and "line" not in facts["lanes"][0]
    assert len(json.dumps(facts)) < 40_000


def test_many_points_agree_with_one_by_one():
    dice = np.random.default_rng(5)
    shape = [(0, 0), (4, 1), (3, 5), (2, 2), (0, 4), (0, 0)]
    x, y = dice.uniform(-1, 5, (2, 500))
    assert within(x, y, shape).tolist() == [inside(a, b, shape) for a, b in zip(x, y, strict=True)]


def test_poisson_range_and_spread():
    # From tables: 95 % exact limits for 10 are 4.80 and 18.39.
    low, high = patterns.poisson_range(10)
    assert low == pytest.approx(4.80, abs=0.03) and high == pytest.approx(18.39, abs=0.03)
    # Chi-square 6.0 with 2 degrees of freedom has p = 0.0498.
    assert patterns.chance_of_spread(
        np.array([100 - 10 * 3**0.5, 100, 100 + 10 * 3**0.5]), np.ones(3)
    ) == pytest.approx(0.0498, abs=0.003)


def test_hours_that_lie_close_are_one():
    assert study._hours(["06:00", "06:30", "18:10"]) == "06:15 or 18:10"


# ---- how well images lie on each other ----


def coast(dice, east=0.0, south=0.0, radar=False, squares=20):
    """The sums for pieces of a wavy coast, the second image moved by so many pixels."""
    surfaces = []
    big = align.SIDE + 2 * align.REACH
    for number in range(squares):
        turn = number * 2.4
        waves = np.random.default_rng(number).uniform(0, 6, 3)

        def land(shift_x, shift_y, turn=turn, waves=waves):
            y, x = np.mgrid[:big, :big].astype(float) - big / 2
            x, y = x - shift_x, y - shift_y
            along, out = (
                x * math.cos(turn) + y * math.sin(turn),
                y * math.cos(turn) - x * math.sin(turn),
            )
            line = sum(12 * np.sin(along / w + p) for w, p in zip((40, 23, 15), waves, strict=True))
            return (out > line).astype(np.float32)

        first = 40 + 100 * land(0, 0) + dice.normal(0, 4, (big, big))
        second = 20 + 60 * land(east, south)
        second = (
            second * dice.gamma(4, 0.25, (big, big))
            if radar
            else second + dice.normal(0, 4, (big, big))
        )
        middle = slice(align.REACH, -align.REACH)
        shore = align._blur(land(0, 0), align.SHORE)[middle, middle]
        shore = ((shore > 0.02) & (shore < 0.98)).astype(np.float32)
        first = first[middle, middle].astype(np.float32)
        surfaces.append(
            align._agreement(align._edges(first), align._edges(second.astype(np.float32)), shore)
        )
    return np.stack(surfaces)


@pytest.mark.parametrize("radar", [False, True])
def test_measures_a_shift_between_images(radar):
    found = align.judge(coast(np.random.default_rng(1), 7.0, -11.0, radar))
    assert found.good
    assert (found.east_m, found.north_m) == (pytest.approx(70, abs=8), pytest.approx(110, abs=8))


def test_images_without_a_common_coast_are_not_believed():
    dice = np.random.default_rng(2)
    size = 2 * align.REACH + 1
    noise = np.stack([align._blur(dice.normal(size=(size, size)), 6) for _ in range(20)])
    assert not align.judge(noise).good


def test_pictures_that_come_later_are_used(sea):
    images = busy(sea)
    first = sea.maker.make(images)
    assert sea.maker.make(images) is first and not first.accuracy.corrected
    for pair in first.accuracy.pairs:
        sea.compared[pair.first, pair.second] = {
            "east_m": 50.0, "north_m": 0.0, "doubt_m": 5.0, "squares": 30, "good": True,
        }  # fmt: skip
    for image, view in zip(images, ["vv", "true"] * 3, strict=True):
        place = sea.folder / "cache" / image
        place.mkdir(parents=True)
        (place / f"{view}.tif").touch()
    assert len(sea.maker.make(images).accuracy.corrected) == 3


def test_images_of_one_place_are_not_all_compared(sea, monkeypatch):
    compared = []
    real = insights._share_ground
    monkeypatch.setattr(insights, "_share_ground", lambda a, b: compared.append(1) or real(a, b))
    for n in range(40):
        sea.image("S1", n % 28 + 1)
    sea.image("S2", 1, box=(60, 24, 61, 25))
    bridge = [sea.image("S2", d, box=b) for d, b in ((2, (70, 0, 71, 1)), (3, (71.5, 0, 72.5, 1)))]
    bridge.append(sea.image("S2", 4, box=(70.5, 0, 72, 1)))  # ties the two together
    assert [len(a.image_ids) for a in sea.maker.areas()] == [40, 3, 1]
    assert set(sea.maker.areas()[1].image_ids) == set(bridge)
    assert len(compared) < 200


@pytest.mark.skipif(not pdf.browsers(), reason="needs Edge or Chrome")
@pytest.mark.parametrize("language", ["en", "he"])
def test_the_report_is_saved_as_a_pdf(sea, tmp_path, caplog, language):
    name = Path(sea.maker.report(busy(sea), None, language).folder).name
    target = tmp_path / "דוח 1.pdf"
    sea.maker.save_pdf(name, target)
    if sys.platform == "win32":
        assert not caplog.records  # the first browser made it, and that is Edge
    made = target.read_bytes()
    assert made.startswith(b"%PDF-") and len(made) > 50_000
    # A4 upright, and more than one page.
    sizes = re.findall(rb"/MediaBox \[0 0 ([\d.]+) ([\d.]+)\]", made)
    assert len(sizes) > 1
    assert {(round(float(w)), round(float(h))) for w, h in sizes} <= {(595, 842), (596, 842)}


def test_the_operator_is_told_why_there_is_no_pdf(sea, tmp_path, monkeypatch):
    name = Path(sea.maker.report(busy(sea)).folder).name
    monkeypatch.setattr(pdf, "browsers", lambda: [tmp_path / "gone.exe"])
    with pytest.raises(JobProblem, match="Ctrl"):
        sea.maker.save_pdf(name, tmp_path / "a.pdf")
    assert not (tmp_path / "a.pdf").exists()
    monkeypatch.setattr(pdf, "make", lambda page: b"%PDF-")
    with pytest.raises(JobProblem, match="open in another program"):
        sea.maker.save_pdf(name, tmp_path / "no folder" / "a.pdf")
    with pytest.raises(JobProblem, match="not there"):
        sea.maker.save_pdf("../insights", tmp_path / "a.pdf")
