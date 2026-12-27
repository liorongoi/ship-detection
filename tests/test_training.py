"""The export of reviewed targets, through the real worker program."""

import csv
import uuid

import pytest
import rasterio
from visint_service import training
from visint_service.jobs import JobProblem
from visint_service.store import Store
from visint_worker.products import recognise
from visint_worker.scenes import open_scene

NUMBERS = {name: str(uuid.uuid4()) for name in ("yes", "no", "later", "lost")}
INSERT_IMAGE = """INSERT INTO image (id, checksum, name, satellite, product_type, time_utc,
                                      footprint, path, in_library, added_utc)
                  VALUES (?, ?, 'n', 'S2', 'MSIL1C', '2024-01-01T00:00:00Z', '{}', ?, 0, 't')"""
INSERT_TARGET = """INSERT INTO detection (id, image_id, source, lon, lat, motion, motion_by, review,
                                        zone)
                 VALUES (?, ?, 'manual', ?, ?, 'standing', 'no_search', ?, 'z')"""


def test_reviewed_targets_are_saved_with_their_pixels(large_image, tmp_path):
    with open_scene(recognise(large_image)) as scene:
        lon, lat = scene.lonlat(470.5, 900.5)
    store = Store(tmp_path / "project.db")
    with pytest.raises(JobProblem, match="no reviewed targets"):
        training.export(store, tmp_path)
    with store.transaction() as db:
        db.execute(INSERT_IMAGE, ("i", "c", str(large_image)))
        db.execute(INSERT_IMAGE, ("gone", "d", str(tmp_path / "gone")))
        for name, image, review in (
            ("yes", "i", "accepted"),
            ("no", "i", "declined"),
            ("later", "i", "unreviewed"),
            ("lost", "gone", "accepted"),
        ):
            db.execute(INSERT_TARGET, (NUMBERS[name], image, lon, lat, review))
    folder, saved, left_out = training.export(store, tmp_path)
    assert (saved, left_out) == (2, 1)
    with (folder / "targets.csv").open(newline="") as file:
        rows = {row["id"]: row for row in csv.DictReader(file)}
    assert {name: row["label"] for name, row in rows.items()} == {
        NUMBERS["yes"]: "target",
        NUMBERS["no"]: "not a target",
    }
    with rasterio.open(folder / rows[NUMBERS["yes"]]["file"]) as crop:
        assert crop.shape == (128, 128) and crop.descriptions[6] == "B08"
        at = int(float(rows[NUMBERS["yes"]]["row"])), int(float(rows[NUMBERS["yes"]]["column"]))
        assert crop.read(1)[at] == 10000 and crop.read(1)[0, 0] == 500
        assert crop.xy(*at) == pytest.approx((404705, 1690995), abs=1)
