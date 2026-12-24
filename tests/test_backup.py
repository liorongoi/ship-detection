"""Backups that somebody else made, with something in them that the app would not write."""

import json
import sqlite3
import uuid
import zipfile
from contextlib import closing

import numpy as np
import pytest
from rasterio.transform import from_origin
from shipdet_service import backup
from shipdet_service.app import Service
from shipdet_service.jobs import JobProblem
from shipdet_service.store import Store

from .conftest import save

RING = [[50, 15], [51, 15], [51, 16], [50, 16], [50, 15]]
SHAPE = json.dumps({"type": "Polygon", "coordinates": [RING]})
A, B, SHIP = "a" * 32, "b" * 32, str(uuid.uuid4())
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
    def restore(*rows, script="", files=None):
        made = tmp_path / "make.db"
        made.unlink(missing_ok=True)
        with Store(made).transaction() as db:
            for sql, values in rows:
                db.execute(sql, values)
        with closing(sqlite3.connect(made, autocommit=True)) as db:
            db.execute("PRAGMA journal_mode = DELETE")
            db.executescript(script)
        path = tmp_path / "x.shipbackup"
        with zipfile.ZipFile(path, "w") as file:
            file.write(made, "project.db")
            for name, content in (files or {}).items():
                file.writestr(name, content)
        library = tmp_path / "library"
        service = Service(library, tmp_path, tmp_path, pictures=False)
        backup.prepare(library, path, service.library.worker, service.try_out)
        return Service(library, tmp_path, tmp_path, pictures=False)

    return restore


def test_an_honest_one_is_restored(restore):
    service = restore(
        (IMAGE, (A, SHAPE, "/images/x")), (JOB, (B, A, '{"area": null}')), (DRAWN, (SHIP, A))
    )
    [image] = service.library.images()
    assert (image.id, image.ships) == (A, 1)
    assert service.library.path(A).as_posix() == "/images/x"


@pytest.mark.parametrize("number", ("/home/me/documents", "..\\..", "C:\\Users", "A" * 32, "a\n"))
def test_numbers_that_are_paths(restore, number):
    good = (IMAGE, (A, SHAPE, "x"))
    for rows in (
        [(IMAGE, (number, SHAPE, "x"))],
        [good, (JOB, (number, A, '{"area": null}'))],
        [good, (DRAWN, (number, A))],
    ):
        with pytest.raises(JobProblem, match="not a backup"):
            restore(*rows)


@pytest.mark.parametrize(
    "footprint",
    ("no json", "{}", "[]", '{"type": "Polygon", "coordinates": [[[0, 0]]]}', "[" * 100_000),
)
def test_shapes_that_the_map_cannot_draw(restore, footprint):
    with pytest.raises(JobProblem, match="not a backup"):
        restore((IMAGE, (A, footprint, "x")))


def test_settings_that_cannot_be_read(restore):
    with pytest.raises(JobProblem, match="not a backup"):
        restore((IMAGE, (A, SHAPE, "x")), (JOB, (B, A, "{}")))


@pytest.mark.parametrize("path", ("//else.example/share/x.zip", "\\\\else.example\\share\\x.zip"))
def test_files_on_a_network_are_not_opened(restore, path):
    service = restore((IMAGE, (A, SHAPE, path)))
    found = service.library.path(A)
    assert "else.example" not in str(found) and not found.exists()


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
    other = IMAGE.replace("'c', 'n'", "'d', 'N'")
    with pytest.raises(JobProblem, match="not a backup"):
        restore((IMAGE, (A, SHAPE, "x")), (other, (B, SHAPE, "y")))
