"""Backups that somebody else made, with something in them that the app would not write."""

import json
import os
import sqlite3
import uuid
import zipfile
from contextlib import closing
from pathlib import Path

import numpy as np
import pytest
from rasterio.transform import from_origin
from visint_contracts.plugin import read_plugin
from visint_service import backup
from visint_service.app import Service
from visint_service.backup import _only_tables, own_disk
from visint_service.jobs import JobProblem
from visint_service.store import Store

from .conftest import PLUGINS, save

RING = [[50, 15], [51, 15], [51, 16], [50, 16], [50, 15]]
DISK = "D:/images/x" if os.name == "nt" else "/images/x"
SETTINGS = '{"area": null, "cutoff": 0.5, "allow_gpu": true}'
SHAPE = json.dumps({"type": "Polygon", "coordinates": [RING]})
A, B, TARGET = "a" * 32, "b" * 32, str(uuid.uuid4())
IMAGE = """INSERT INTO image (id, checksum, name, satellite, product_type, time_utc, footprint,
                              path, in_library, added_utc)
           VALUES (?, 'c', 'n', 'S2', 'MSIL1C', '2024-01-01T00:00:00Z', ?, ?, 0, 't')"""
JOB = """INSERT INTO job (id, image_id, state, position, settings, detector, detector_version,
                          created_utc)
         VALUES (?, ?, 'failed', 1, ?, 'd', '1', 't')"""
DRAWN = """INSERT INTO detection (id, image_id, source, lon, lat, motion, motion_by, zone)
           VALUES (?, ?, 'manual', 50.5, 15.5, 'standing', 'operator', 'sea')"""


@pytest.fixture
def restore(tmp_path):
    def restore(*rows, script="", files=None, allowed=lambda _: True):
        made = tmp_path / "make.db"
        made.unlink(missing_ok=True)
        with Store(made).transaction() as db:
            for sql, values in rows:
                db.execute(sql, values)
        with closing(sqlite3.connect(made, autocommit=True)) as db:
            db.execute("PRAGMA journal_mode = DELETE")
            db.executescript(script)
        path = tmp_path / "x.plusbackup"
        with zipfile.ZipFile(path, "w") as file:
            file.write(made, "project.db")
            for name, content in (files or {}).items():
                file.writestr(name, content)
        library = tmp_path / "library"
        service = Service(library, PLUGINS, tmp_path, pictures=False)
        now = service.plugins.now
        backup.prepare(library, path, now, service.library.worker, service.try_out, allowed)
        return Service(library, PLUGINS, tmp_path, pictures=False)

    return restore


def test_an_honest_one_is_restored(restore):
    service = restore((IMAGE, (A, SHAPE, DISK)), (JOB, (B, A, SETTINGS)), (DRAWN, (TARGET, A)))
    [image] = service.library.images()
    assert (image.id, image.targets) == (A, 1)
    assert service.library.path(A).as_posix() == DISK


def test_jobs_come_back_with_their_images(restore):
    group = ("INSERT INTO image_group VALUES (?, 'Week 51', 't')", (B,))
    inside = ("UPDATE image SET group_id = ?", (B,))
    service = restore(group, (IMAGE, (A, SHAPE, DISK)), inside)
    assert [(g.id, g.name) for g in service.groups.all()] == [(B, "Week 51")]
    assert service.library.images()[0].group_id == B


@pytest.mark.parametrize("number", ("/home/me/documents", "..\\..", "C:\\Users", "A" * 32, "a\n"))
def test_numbers_that_are_paths(restore, number):
    good = (IMAGE, (A, SHAPE, "x"))
    for rows in (
        [(IMAGE, (number, SHAPE, "x"))],
        [good, (JOB, (number, A, SETTINGS))],
        [good, (DRAWN, (number, A))],
    ):
        with pytest.raises(JobProblem, match="not a backup"):
            restore(*rows)


def test_endless_names_are_refused(restore):
    rows = (IMAGE, (A, SHAPE, DISK)), (DRAWN, (TARGET, A))
    logged = "INSERT INTO decision (detection_id, time_utc, {0}) VALUES ('x', 't', {1})"
    for sql in (
        "UPDATE image SET name = ?",
        "UPDATE detection SET note = ?",
        "UPDATE detection SET note = 'a' || char(0) || ?",
        "UPDATE detection SET flags = ?",
        "UPDATE detection SET filter_reason = ?",
        logged.format("field", "?"),
        logged.format("field, new_value", "'note', ?"),
    ):
        with pytest.raises(JobProblem, match="not a backup"):
            restore(*rows, (sql, ("N" * 5000,)))
    # About as long as a file name and a note can be.
    service = restore(
        *rows,
        ("UPDATE image SET name = ?", ("N" * 250,)),
        ("UPDATE detection SET note = ?", ("ש" * 1000,)),
    )
    assert service.library.images()[0].name == "N" * 250


@pytest.mark.parametrize(
    "footprint",
    ("no json", "{}", "[]", '{"type": "Polygon", "coordinates": [[[0, 0]]]}', "[" * 100_000),
)
def test_shapes_that_the_map_cannot_draw(restore, footprint):
    with pytest.raises(JobProblem, match="not a backup"):
        restore((IMAGE, (A, footprint, "x")))


@pytest.mark.parametrize(
    "settings",
    (
        "{}",
        "[]",
        SETTINGS.replace("0.5", '"//x"'),
        SETTINGS.replace("null", json.dumps([["50", "15"]] * 4)),
        SETTINGS.replace("null", json.dumps([[50, 15, 0]] * 4)),
        SETTINGS.replace("null", json.dumps([[50, 15]] * 1001)),
        SETTINGS.replace("null", '{"type": "Polygon"}'),
    ),
)
def test_settings_that_cannot_be_read(restore, settings):
    with pytest.raises(JobProblem, match="not a backup"):
        restore((IMAGE, (A, SHAPE, "x")), (JOB, (B, A, settings)))


def test_settings_cannot_lead_the_worker_elsewhere(restore, tmp_path):
    away = {key: "//else.example/s" for key in ("product", "plugin", "land", "earlier")}
    settings = json.dumps(json.loads(SETTINGS) | away)
    service = restore((IMAGE, (A, SHAPE, "/images/x")), (JOB, (B, A, settings)))
    row = {"settings": settings, "path": "/images/x", "earlier_path": None, "image_id": A}
    row["sea_level"] = 0
    for _ in range(2):  # the second time it finds an order from before
        service.jobs._write_order(row, tmp_path / "job")
        assert "else.example" not in (tmp_path / "job" / "order.json").read_text()


@pytest.mark.parametrize("path", ("//else.example/share/x.zip", "\\\\else.example\\share\\x.zip"))
def test_files_on_a_network_are_not_opened(restore, path):
    service = restore((IMAGE, (A, SHAPE, path)))
    found = service.library.path(A)
    assert "else.example" not in str(found) and not found.exists()


def test_a_server_gives_no_other_files_away(restore):
    """Whoever restores a backup could otherwise save another one that holds any file."""
    service = restore((IMAGE, (A, SHAPE, DISK)), allowed=lambda path: path != DISK)
    assert service.library.path(A).as_posix() != DISK
    file = f"images/{A}/mine.zip"
    service = restore((IMAGE, (A, SHAPE, DISK)), files={file: "x"}, allowed=lambda _: False)
    assert service.library.path(A).name == "mine.zip"


def test_a_backup_follows_no_link_out_of_an_image(tmp_path):
    product = tmp_path / "product.SAFE"
    product.mkdir()
    (product / "band.jp2").write_text("pixels")
    (tmp_path / "secret").write_text("key")
    try:
        (product / "link.jp2").symlink_to(tmp_path / "secret")
    except OSError:
        pytest.skip("Windows lets only some users make links")
    with zipfile.ZipFile(tmp_path / "x.zip", "w") as file:
        backup._pack(file, product, "images/1")
    with zipfile.ZipFile(tmp_path / "x.zip") as file:
        assert file.namelist() == ["images/1/product.SAFE/band.jp2"]


def test_a_view_that_never_ends(restore):
    endless = """
        DROP TABLE fixed_object;
        CREATE VIEW fixed_object AS WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM n)
          SELECT i AS id, 1.0 AS lon, 1.0 AS lat, 'k' AS kind, 's' AS source, 't' AS added_utc,
                 0 AS removed FROM n;"""
    with pytest.raises(JobProblem, match="not a backup"):
        restore(script=endless)


def test_orthophotos_are_written_again(restore, tmp_path):
    about = json.dumps({"id": B, "name": "harbour", "bounds": [0, 0, 1, 1]})
    picture = tmp_path / "p.tif"
    save(
        picture,
        np.full((40, 40), 90, "uint8"),
        10,
        transform=from_origin(400000, 1700000, 10, 10),
    )
    name, honest = f"orthophotos/{B}", picture.read_bytes()
    service = restore(files={f"{name}/about.json": about, f"{name}/picture.tif": honest})
    [found] = service.orthophotos.all()
    assert found.name == "harbour" and 49 < found.bounds[0] < 51, "measured, not believed"
    text = "<GDAL_WMS><Service name='TMS'/></GDAL_WMS>"
    with pytest.raises(JobProblem):
        restore(files={f"{name}/about.json": about, f"{name}/picture.tif": text})
    with pytest.raises(JobProblem):
        restore(files={f"{name}/about.json": "x", f"{name}/picture.tif": honest})


def test_two_images_with_one_shapefile(restore):
    renamed = IMAGE.replace("'c', 'n'", "'d', 'N_outline'")
    service = restore((IMAGE, (A, SHAPE, "x")), (renamed, (B, SHAPE, "y")))
    assert sorted(image.name for image in service.library.images()) == sorted(
        ["n", f"N_outline {B[:8]}"]
    )


HANGS = "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM n) SELECT "


@pytest.mark.parametrize(
    "script",
    (
        f"CREATE VIEW FIXED_OBJECT AS {HANGS} i AS id FROM n WHERE i < 0;"
        "CREATE TRIGGER FIXED_OBJECT AFTER INSERT ON image BEGIN SELECT 1; END;",
        f"CREATE VIEW other AS {HANGS} i FROM n;",
    ),
)
def test_a_view_hidden_behind_a_trigger(restore, script):
    with pytest.raises(JobProblem, match="not a backup"):
        restore(script="DROP TABLE fixed_object;" + script)


def test_a_view_that_says_VIEW(restore):
    hidden = f"""CREATE VIEW other AS {HANGS} i FROM n; PRAGMA writable_schema = ON;
        UPDATE sqlite_schema SET type = 'VIEW' WHERE name = 'other';"""
    with pytest.raises(JobProblem, match="not a backup"):
        restore(script=hidden)


def test_a_trigger_with_the_name_of_a_table_is_dropped(tmp_path):
    path = tmp_path / "x.db"
    Store(path)
    with closing(sqlite3.connect(path, autocommit=True)) as db:
        db.execute("PRAGMA journal_mode = DELETE")
        db.executescript(
            "CREATE TRIGGER aaa AFTER UPDATE ON job BEGIN SELECT 1; END;CREATE TABLE aaa (x);"
        )
    _only_tables(path)
    with closing(sqlite3.connect(path)) as db:
        assert not db.execute("SELECT 1 FROM sqlite_schema WHERE type = 'trigger'").fetchone()


def test_only_paths_on_a_disk_are_taken_over():
    good = r"D:\\images\\a.zip" if os.name == "nt" else "/images/a.zip"
    assert own_disk(good)
    for path in ("//server/x", r"\\\\server\\x", r"\\??\\UNC\\server\\x", r"/\\server\\x", "x", ""):
        assert not own_disk(path), path


@pytest.fixture
def navalytics(tmp_path):
    """A backup as Navalytics 0.12.0 makes it, with one ship that has a wake."""
    made = tmp_path / "old.db"
    with closing(sqlite3.connect(made, autocommit=True)) as db:
        db.executescript(Path(__file__).with_name("navalytics-0.12.0.sql").read_text("utf-8"))
        db.execute("PRAGMA user_version = 6")
        db.execute(IMAGE, (A, SHAPE, DISK))
        db.execute(DRAWN, (TARGET, A))
        db.execute(
            "UPDATE detection SET ship_type = 'cargo', motion_by = 'wake', motion = 'moving'"
        )
        line = json.dumps({"type": "LineString", "coordinates": [[50.5, 15.5], [50.6, 15.5]]})
        db.execute(
            "INSERT INTO wake VALUES (?, ?, ?, ?, 0.8)", (str(uuid.uuid4()), A, TARGET, line)
        )
    path = tmp_path / "old.shipbackup"
    with zipfile.ZipFile(path, "w") as file:
        file.write(made, "project.db")
    return path


SHIPS = Path(__file__).parents[1] / "plugins"


def test_the_library_of_navalytics_goes_on_here(navalytics, tmp_path):
    library = tmp_path / "library"
    service = Service(library, SHIPS, tmp_path, pictures=False)
    backup.prepare(
        library, navalytics, service.plugins.now, service.library.worker, service.try_out
    )
    service = Service(library, SHIPS, tmp_path, pictures=False)
    assert service.plugins.now.name == "ships"
    [ship] = [one["properties"] for one in service.targets.on_map(None)["features"]]
    assert (ship["id"], ship["kind"], ship["motion"]) == (TARGET, "cargo", "moving")
    assert len(service.targets.wakes()["features"]) == 1


def test_a_backup_goes_only_to_its_own_algorithm(navalytics, restore, tmp_path):
    service = Service(tmp_path / "other", PLUGINS, tmp_path, pictures=False)
    with pytest.raises(JobProblem, match="choose the algorithm Ships"):
        backup.prepare(service.folder, navalytics, service.plugins.now)
    other = read_plugin(PLUGINS / "bright-test")
    with pytest.raises(JobProblem, match="belongs to the algorithm bright-test"):
        restore(("INSERT INTO plugin VALUES (?, ?)", (other.name, other.model_dump_json())))


def test_no_registration_begins_by_itself_after_a_restore(restore):
    asked = """INSERT INTO registration (image_id, state, reference, options, run, result, east_m,
                                         asked_utc)
               VALUES (?, ?, 'Map', ?, ?, ?, 12, 't')"""
    options, run = '{"reference": "sentinel2"}', json.dumps({"image_ids": [A]})
    result = '{"before_m": 40, "check_m": 9, "places": 8, "pictures": 3}'
    image = (IMAGE, (A, SHAPE, DISK))
    found = restore(image, (asked, (A, "running", options, run, result))).library.images()[0]
    assert found.registration.state == "failed" and found.registration.applied
    service = restore(image, (asked, (A, "done", options, run, result)))
    found = service.library.images()[0].registration
    assert (found.check_m, found.places, found.pictures) == (9, 8, 0)
    with service.jobs.store.transaction() as db:
        assert db.execute("SELECT run FROM registration").fetchone()["run"] is None
    for bad in ((options, "[1]"), ('{"reference": 5}', result), (options, '{"check_m": "x"}')):
        with pytest.raises(JobProblem):
            restore(image, (asked, (A, "done", bad[0], run, bad[1])))
