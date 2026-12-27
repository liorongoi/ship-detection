import json
from datetime import UTC, datetime, timedelta

import pytest
import shapefile
from visint_contracts.api import AisChoice, AisColumns, AisImport, Decisions, Motions
from visint_service.ais import Ais, Clock
from visint_service.jobs import JobProblem
from visint_service.matcher import Matcher
from visint_service.matching import Found, Report, at_moment, match, move, targets_at_image
from visint_service.shapefiles import WGS84, ShapefileWriter
from visint_service.targets import Targets
from visint_service.store import Store
from visint_worker.radar import Radar

MOMENT = datetime(2026, 12, 18, 7, 2, 24, tzinfo=UTC)
RING = [[56, 25], [57, 25], [57, 26], [56, 26], [56, 25]]
NONE = lambda lon, lat: False  # noqa: E731


@pytest.fixture
def library(tmp_path):
    """One finished image, with the parts that work on AIS."""
    store = Store(tmp_path / "project.db")
    with store.transaction() as db:
        db.execute(
            """INSERT INTO image (id, checksum, name, satellite, product_type, time_utc, footprint,
                                  path, in_library, added_utc)
               VALUES ('i', 'c', 'n', 'S2', 'MSIL1C', ?, ?, 'x', 0, 't')""",
            (
                f"{MOMENT:%Y-%m-%dT%H:%M:%SZ}",
                json.dumps({"type": "Polygon", "coordinates": [RING]}),
            ),
        )
        db.execute(
            """INSERT INTO job (id, image_id, state, position, settings, detector,
                                detector_version, created_utc)
               VALUES ('j', 'i', 'done', 1, '{}', 'd', '1', 't')"""
        )
    matcher = Matcher(store, tmp_path / "area", lambda: None)
    writer = ShapefileWriter(store, tmp_path / "output", before=matcher.match_due)
    targets = Targets(store, writer, lambda: None)
    ais = Ais(store, tmp_path, lambda: None)
    return store, matcher, targets, ais, tmp_path


def detect(store, name, lon, lat, reason=None, length=100):
    with store.transaction() as db:
        db.execute(
            """INSERT INTO detection (id, image_id, job_id, source, lon, lat, score, length_m,
                                      motion, motion_by, filter_reason, zone)
               VALUES (?, 'i', 'j', 'auto', ?, ?, 0.9, ?, 'standing', 'no_wake', ?, 'z')""",
            (name, lon, lat, length, reason),
        )


def table(path, rows, head="MMSI,BaseDateTime,LAT,LON,SOG,COG,Length"):
    path.write_text("\n".join([head, *(",".join(map(str, row)) for row in rows)]) + "\n")
    return path


def ago(minutes):
    return f"{MOMENT + timedelta(minutes=minutes):%Y-%m-%dT%H:%M:%SZ}"


def load(ais, path, **more):
    about = ais.look(path, None)
    return ais.add(AisImport(path=str(path), columns=about.columns, **more))


def track(minutes, lon, lat, speed=0.0, course=0.0, length=100.0):
    return [
        Report(n, 60 * m, *move(lon, lat, speed * 0.514444 * 60 * m, course), speed, course, length)
        for n, m in enumerate(minutes)
    ]


def test_targets_are_matched_and_the_match_tells_whether_they_move(library):
    store, matcher, targets, ais, folder = library
    detect(store, "sails", 56.5, 25.5)
    detect(store, "waits", 56.6, 25.5)
    detect(store, "wave", 56.7, 25.5, "shore_wave")
    detect(store, "dark", 56.8, 25.5)
    north = 10 * 0.514444 * 300 / 111_320  # ten knots for five minutes
    rows = [
        (470000001, ago(-5), 25.5 - north, 56.5, 10, 0, 105),
        (470000001, ago(5), 25.5 + north, 56.5, 10, 0, 105),
        (470000002, ago(-3), 25.5001, 56.6, 0.1, 80, 90),
        (470000003, ago(-1), 25.5, 56.7, 0, 511, 100),
        (470000004, ago(-1), 25.3, 56.3, 0, 511, 200),
        (470000005, ago(-1), 25.3, 56.4, 0, 511, 9),
    ]
    layer = load(ais, table(folder / "a.csv", rows))
    assert (layer.targets, layer.positions) == (5, 6)
    targets.shapefiles._before()
    sails, waits, wave, dark = (targets.one(n) for n in ("sails", "waits", "wave", "dark"))
    assert (sails.ais_status, sails.mmsi, sails.motion, sails.motion_by) == (
        "matched", "470000001", "moving", "ais",
    )  # fmt: skip
    assert sails.ais_distance_m < 15
    assert (waits.mmsi, waits.motion, waits.motion_by) == ("470000002", "standing", "ais")
    assert wave.filter_reason is None  # a target after all (FLT-7)
    assert (dark.ais_status, dark.mmsi, dark.motion_by) == ("no_match", None, "no_wake")
    states = {f["properties"]["mmsi"]: f["properties"]["state"] for f in ais.on_map()["features"]}
    assert states["470000004"] == "missed"
    assert states["470000005"] == "unused"  # too small to be seen

    targets.shapefiles.write_due()
    with shapefile.Reader(str(folder / "output" / "n")) as reader:
        saved = {r["DET_ID"]: r.as_dict() for r in reader.records()}
    assert saved["sails"]["MMSI"] == "470000001" and saved["sails"]["AIS_STAT"] == "matched"
    assert "wave" in saved

    ais.remove(layer.id)  # everything is as it was
    matcher.match_due()
    targets.shapefiles.write_due()
    assert targets.one("wave").filter_reason == "shore_wave"
    assert (targets.one("sails").motion_by, targets.one("sails").ais_status) == ("no_wake", None)
    with shapefile.Reader(str(folder / "output" / "n")) as reader:
        assert "wave" not in [r["DET_ID"] for r in reader.records()]


def test_a_corrected_motion_is_taken_back_with_how_it_was_known(library):
    store, matcher, targets, ais, folder = library
    detect(store, "a", 56.5, 25.5)
    detect(store, "b", 56.6, 25.5)
    with store.transaction() as db:
        db.execute("UPDATE detection SET motion = 'moving', motion_by = 'wake', speed_kn = 12")

    def known(name="a"):
        target = targets.one(name)
        return target.motion, target.motion_by, target.speed_kn, target.review

    before = targets.correct(Motions(ids=["a", "b"], motion="standing"))
    assert known() == known("b") == ("standing", "operator", None, "edited")
    targets.take_back(before)
    assert known() == known("b") == ("moving", "wake", 12, "unreviewed")

    # An AIS file that came in between counts again, and one that was there stays.
    before = targets.correct(Motions(ids=["a"], motion="standing"))
    layer = load(ais, table(folder / "a.csv", [(470000001, ago(-1), 25.5, 56.5, 0.1, 0, 100)]))
    matcher.match_due()
    targets.take_back(before)
    matcher.match_due()
    assert known() == ("standing", "ais", 0.1, "unreviewed")
    before = targets.correct(Motions(ids=["a"], motion="moving"))
    targets.take_back(before)
    assert known() == ("standing", "ais", 0.1, "unreviewed")
    ais.remove(layer.id)
    matcher.match_due()
    assert known() == ("moving", "wake", 12, "unreviewed")

    # All or nothing.
    with pytest.raises(JobProblem, match="no longer exists"):
        targets.correct(Motions(ids=["a", "gone"], motion="standing"))
    assert known() == ("moving", "wake", 12, "unreviewed")


def test_what_the_operator_matched_by_hand_stays(library):
    store, matcher, targets, ais, folder = library
    detect(store, "a", 56.5, 25.5)
    detect(store, "b", 56.52, 25.5)
    rows = [
        (470000001, ago(0), 25.5, 56.5, 0, 0, 100),
        (470000002, ago(0), 25.5, 56.505, 0, 0, 100),
    ]
    load(ais, table(folder / "a.csv", rows))
    matcher.match_due()
    assert targets.one("a").mmsi == "470000001"
    assert [c.mmsi for c in matcher.candidates("a")] == ["470000001", "470000002"]
    matcher.choose("a", AisChoice(mmsi="470000002"))
    matcher.choose("b", AisChoice())  # none of them
    targets.decide(Decisions(ids=["b"], review="accepted"))
    matcher.match_due()
    a, b = targets.one("a"), targets.one("b")
    assert (a.mmsi, a.ais_by_operator, a.ais_status) == ("470000002", True, "matched")
    assert (b.mmsi, b.ais_by_operator, b.ais_status) == (None, True, "no_match")
    matcher.choose("a", AisChoice(automatic=True))
    assert targets.one("a").mmsi == "470000001"
    targets.decide(Decisions(ids=["a"], review="declined"))
    matcher.match_due()
    assert targets.one("a").mmsi is None


def test_a_file_without_times_is_shown_but_not_matched(library):
    store, matcher, targets, ais, folder = library
    detect(store, "a", 56.5, 25.5)
    path = table(folder / "a.csv", [("Target one", 25.5, 56.5)], "name,lat,lon")
    layer = load(ais, path)
    matcher.match_due()
    assert layer.first_utc is None
    assert targets.one("a").ais_status is None
    assert ais.on_map()["features"][0]["properties"]["state"] == "untimed"


def test_columns_of_other_suppliers(library):
    *_, ais, folder = library
    head = "# Timestamp;Type of mobile;MMSI;Latitude;Longitude;SOG;COG"
    path = table(folder / "dk.csv", [], head)
    with path.open("a") as file:
        file.write("18/12/2026 07:02:24;Class A;470000001;25,5;56,5;102.3;360\n")
        file.write("18/12/2026 07:02:24;Class A;470000001;91.0;181.0;;\n")  # no place known
    about = ais.look(path, None)
    assert about.columns == AisColumns(
        mmsi="MMSI", lon="Longitude", lat="Latitude", time="Timestamp", speed="SOG", course="COG"
    )
    assert not about.zone_known and not about.order_unsure
    assert about.first == {
        "Target": "470000001",
        "Place": "25.5000, 56.5000",
        "Time": "18 Dec 2026, 07:02",
    }
    request = AisImport(path=str(path), columns=about.columns)
    with pytest.raises(JobProblem, match="time zone"):
        ais.add(request)
    layer = ais.add(request.model_copy(update={"minutes_from_utc": 240}))
    assert layer.positions == 1
    assert layer.first_utc == datetime(2026, 12, 18, 3, 2, 24, tzinfo=UTC)

    # A correction is offered again for the next file with the same columns (AIS-2).
    head = "vessel,when utc,north,east"
    path = table(folder / "odd.csv", [(470000001, "2026-12-18 07:00", 25.5, 56.5)], head)
    assert ais.look(path, None).columns == AisColumns()
    columns = AisColumns(mmsi="vessel", time="when utc", lat="north", lon="east")
    ais.add(AisImport(path=str(path), columns=columns))
    assert ais.look(path, None).columns == columns
    assert ais.look(path, None).zone_known


def test_shapes_as_ais(library):
    *_, ais, folder = library
    with shapefile.Writer(str(folder / "s"), shapeType=shapefile.POINT) as writer:
        writer.field("MMSI", "C", 9)
        writer.field("TIMESTAMP", "C", 25)
        writer.point(56.5, 25.5)
        writer.record("470000001", ago(0))
    (folder / "s.prj").write_text(WGS84)
    point = {"type": "Point", "coordinates": [56.5, 25.5]}
    content = {
        "type": "Feature",
        "geometry": point,
        "properties": {"mmsi": 470000001, "ts": 1797577344},
    }
    (folder / "g.geojson").write_text(
        json.dumps({"type": "FeatureCollection", "features": [content]})
    )
    for name in ("s.shp", "g.geojson"):
        layer = load(ais, folder / name)
        assert (layer.targets, layer.first_utc) == (1, MOMENT), name


@pytest.mark.parametrize("content", [b"", b"\x00\x01\x02", b"no table here", b"a,b\n1,2\n", b"{}"])
def test_files_that_are_not_ais_are_refused(library, content):
    *_, ais, folder = library
    for ending in ("csv", "geojson", "gpkg", "shp"):
        path = folder / f"bad.{ending}"
        path.write_bytes(content)
        path.with_suffix(".dbf").write_bytes(content)
        with pytest.raises(JobProblem):
            load(ais, path)
    assert ais.layers() == []


@pytest.mark.parametrize(
    ("text", "day_first", "expected"),
    [
        ("2026-12-18T07:02:24Z", True, MOMENT),
        ("2026-12-18 11:02:24+04:00", True, MOMENT),
        ("18/12/2026 07:02:24", False, MOMENT),
        ("12/18/2026 07:02:24", True, MOMENT),
        ("2026-12-18 07:02:24 UTC", True, MOMENT),
        ("20261218070224", True, MOMENT),
        ("1797577344", True, MOMENT),
        ("1797577344000", True, MOMENT),
        ("03/04/2026 07:00", True, datetime(2026, 4, 3, 7, tzinfo=UTC)),
        ("03/04/2026 07:00", False, datetime(2026, 3, 4, 7, tzinfo=UTC)),
        ("yesterday", True, None),
    ],
)
def test_times(text, day_first, expected):
    assert Clock(day_first).read(text) == expected


def test_false_positions_are_not_believed():
    quiet = {f"47000001{n}": track(range(-30, 31, 5), 56.1 + n / 50, 25.5) for n in range(4)}
    jumping = track(range(-30, 31, 2), 56.5, 25.5)
    away = [
        r if n % 3 else Report(r.number, r.seconds, 51.0, 35.0, 0, 0, 100)
        for n, r in enumerate(jumping)
    ]
    circling, place = [], (56.5, 25.6)
    for n in range(60):
        place = move(*place, 150, n * 20)
        circling.append(Report(n, 30 * (n - 30), *place, None, None, None))
    stacked = {f"47000003{n}": track([-1, 1], 56.9, 25.9) for n in range(6)}
    reports = quiet | stacked | {"470000020": away, "470000021": circling}
    reports["002470001"] = track([0], 56.5, 25.5)  # a shore station
    targets, failures = targets_at_image(reports, None, NONE)
    why = {s.mmsi: s.rejected for s in targets}
    assert why["470000020"] is None  # most of its reports are true
    assert why["470000021"] == "circled"
    assert why["470000030"] == "stacked"
    assert why["470000010"] is None
    assert "002470001" not in why
    near, far = Found("near", 56.52, 25.58, 100, None), Found("far", 56.11, 25.4, 100, None)
    answer = match([near, far], targets, failures)
    assert answer.status == {"near": "unreliable", "far": "no_match"}


def test_targets_close_together_are_matched_as_a_whole_or_called_doubtful():
    targets, _ = targets_at_image(
        {
            "470000001": track([0], 56.5, 25.5),
            "470000002": track([0], *move(56.5, 25.5, 400, 90)),
            "470000003": track([0], 56.7, 25.5),
            "470000004": track([0], *move(56.7, 25.5, 20, 90)),
        },
        None,
        NONE,
    )
    found = [
        Found("a", *move(56.5, 25.5, 60, 90), 100, None),
        Found("b", *move(56.5, 25.5, 430, 90), 100, None),
        Found("c", *move(56.7, 25.5, 8, 90), 100, None),
        Found("d", 56.7, 25.0, 100, None),
        Found("e", 50.0, 25.0, 100, None),
    ]
    answer = match(found, targets, [])
    assert {k: v[0].mmsi for k, v in answer.match.items()} == {"a": "470000001", "b": "470000002"}
    assert answer.status["c"] == "ambiguous"
    assert (answer.status["d"], answer.status["e"]) == ("no_coverage", "no_coverage")


def test_the_last_report_is_carried_on_for_a_short_time_only():
    target = at_moment("470000001", track([-10], 56.5, 25.5, 12, 90))
    assert target.lon == pytest.approx(56.5, abs=1e-4)
    assert at_moment("470000001", track([-20], 56.5, 25.5, 12, 90)) is None
    assert at_moment("470000001", track([-50], 56.5, 25.5, 0, 90)).error_m > 100


def test_radar_draws_a_target_that_comes_nearer_ahead_of_its_place():
    radar = Radar.of(RING, ascending=True)
    assert 345 < radar.track < 350
    # The radar flies north and looks east, so a target that sails west comes nearer.
    west = radar.shift(56.5, 25.5, 12, 270)
    assert 350 < west < 600
    assert radar.shift(56.5, 25.5, 12, 90) == pytest.approx(-west)
    assert abs(radar.shift(56.5, 25.5, 12, radar.track)) < 1
    down = Radar.of(RING, ascending=False)
    assert 190 < down.track < 195
    assert down.shift(56.5, 25.5, 12, 90) > 350
    assert radar.seconds(56.5, 25.0) < 3 and radar.seconds(56.5, 26.0) > 22


def test_an_earlier_library_gets_the_tables_for_ais(tmp_path):
    import sqlite3

    path = tmp_path / "library.db"
    Store(path)

    def shape():
        with sqlite3.connect(path) as db:
            tables = [
                r[0] for r in db.execute("SELECT name FROM sqlite_schema WHERE type = 'table'")
            ]
            return {
                t: {tuple(r[1:4]) for r in db.execute(f"PRAGMA table_info({t})")} for t in tables
            }

    wanted = shape()
    with sqlite3.connect(path) as db:
        db.executescript(
            """DROP TABLE ais_target; DROP TABLE ais_match; DROP TABLE ais_layer;
               ALTER TABLE detection DROP COLUMN before_ais;
               ALTER TABLE image DROP COLUMN match_due;
               ALTER TABLE ais_position ADD COLUMN rejected_as TEXT;
               CREATE TABLE ais_layer (id TEXT PRIMARY KEY, name TEXT NOT NULL,
                   source_path TEXT NOT NULL, column_mapping TEXT NOT NULL, first_utc TEXT,
                   last_utc TEXT) STRICT;
               CREATE TABLE ais_match (detection_id TEXT PRIMARY KEY) STRICT;
               DROP INDEX image_in_group; ALTER TABLE image DROP COLUMN group_id;
               DROP TABLE image_group; PRAGMA user_version = 3;"""
        )
    Store(path)
    assert shape() == wanted


@pytest.mark.parametrize("before", ("", "mmsi,lat,lon\n"))
def test_a_line_that_does_not_end_is_refused(library, before):
    *_, ais, folder = library
    path = folder / "a.csv"
    path.write_text(before + "1," * 2_000_000)
    with pytest.raises(JobProblem, match="cannot be read"):
        load(ais, path)
