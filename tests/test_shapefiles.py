import json
import os
import time
from contextlib import suppress
from pathlib import Path
from types import SimpleNamespace

import pytest
import shapefile
from visint_service import shapefiles
from visint_service.shapefiles import (
    PARTS,
    Locked,
    ShapefileWriter,
    file_name,
    free_name,
    recover,
    swap,
)
from visint_service.store import Store, safe_parts

from .test_service import IMAGE

TARGET = (
    "INSERT INTO detection (id, image_id, source, lon, lat, motion, motion_by, zone)"
    " VALUES (?, 'i', 'manual', 50, 15, 'standing', 'operator', 'sea')"
)


@pytest.fixture
def writer(tmp_path):
    store = Store(tmp_path / "project.db")
    with store.transaction() as db:
        db.execute(IMAGE, ("i", "c"))
        ShapefileWriter.mark(db, "i")
    writer = ShapefileWriter(store, tmp_path / "output")
    writer.write_due()
    return writer


def add_target(writer, name="d"):
    with writer.store.transaction() as db:
        db.execute(TARGET, (name,))
        ShapefileWriter.mark(db, "i")


def count(output: Path) -> int:
    with shapefile.Reader(str(output / "n")) as reader:
        assert len(reader.shapes()) == len(reader.records())
        return len(reader)


def test_no_targets_gives_a_valid_empty_file(writer):
    assert count(writer.output) == 0
    assert {p.name for p in writer.output.iterdir()} == {f"n{part}" for part in PARTS}


def test_a_crash_at_any_moment_leaves_the_old_or_the_new_file(writer, monkeypatch):
    real = os.replace
    for step in range(1, 13):
        for name in ("d1", "d2"):
            with writer.store.transaction() as db:
                db.execute("DELETE FROM detection")
            add_target(writer, name)
        before = count(writer.output)
        calls = 0

        def crash(source, target, limit=step):
            nonlocal calls
            calls += 1
            if calls >= limit:
                raise KeyboardInterrupt  # not an error that the code handles
            real(source, target)

        with monkeypatch.context() as patched:
            patched.setattr(shapefiles.os, "replace", crash)
            try:
                writer.write_due()
            except KeyboardInterrupt:
                pass
        recover(writer.output)
        assert count(writer.output) in (before, 1)
        assert {p.name for p in writer.output.iterdir()} == {f"n{part}" for part in PARTS}
        writer.write_due()
        assert count(writer.output) == 1
        with writer.store.transaction() as db:
            db.execute("DELETE FROM detection")
            ShapefileWriter.mark(db, "i")
        writer.write_due()


@pytest.mark.parametrize("held", PARTS)
def test_a_file_held_open_keeps_the_old_set_and_is_written_later(writer, monkeypatch, held):
    real = os.replace

    def locked(source, target):
        if Path(source).name == f"n{held}" and Path(source).parent == writer.output:
            raise PermissionError
        real(source, target)

    add_target(writer)
    with monkeypatch.context() as patched:
        patched.setattr(shapefiles.os, "replace", locked)
        writer.write_due()
        assert writer.locked == {"i": "n"}
        assert count(writer.output) == 0
    writer.write_due()
    assert writer.locked == {} and count(writer.output) == 1


@pytest.mark.skipif(os.name != "nt", reason="only Windows locks open files")
def test_a_real_open_file(writer):
    add_target(writer)
    with (writer.output / "n.dbf").open("rb"):
        writer.write_due()
        assert writer.locked
    writer.write_due()
    assert count(writer.output) == 1


def test_swap_says_locked(tmp_path, monkeypatch):
    (tmp_path / ".ready-a").mkdir()
    for part in PARTS:
        (tmp_path / f"a{part}").write_text("old")
        (tmp_path / ".ready-a" / f"a{part}").write_text("new")

    def refuse(source, target):
        if str(source).endswith("a.shp"):
            raise PermissionError
        os.rename(source, target)

    monkeypatch.setattr(shapefiles.os, "replace", refuse)
    with pytest.raises(Locked):
        swap(tmp_path, "a")
    assert [p.name for p in tmp_path.iterdir() if p.is_dir()] == []


def test_file_names():
    long = "S2A_MSIL1C_20180904T110621_N0206_R137_T30UYD_20180904T133425"
    assert file_name(long) == long
    assert file_name("../..\\evil:name?") == "evil_name"
    assert file_name("...") == "image"


def test_outlines_are_optional(writer):
    add_target(writer)
    with writer.store.transaction() as db:
        db.execute(
            """UPDATE detection
                  SET motion = 'moving', length_m = 100, width_m = 20, heading_deg = 90"""
        )
    writer.write_due()
    assert not list(writer.output.glob("n_*"))
    writer.switch_extra(True)
    writer.write_due()
    with shapefile.Reader(str(writer.output / "n_outline")) as outlines:
        west, south, east, north = outlines.shape(0).bbox
    assert 111_320 * (north - south) == pytest.approx(20, abs=0.1)
    assert 107_526 * (east - west) == pytest.approx(100, abs=0.1)  # a degree at 15 north
    writer.switch_extra(False)
    writer.write_due()
    assert not list(writer.output.glob("n_*")) and count(writer.output) == 1


def test_one_image_that_cannot_be_written_does_not_stop_the_others(writer, monkeypatch):
    with writer.store.transaction() as db:
        db.execute(IMAGE.replace("'n'", "'m'"), ("k", "e"))
        ShapefileWriter.mark(db, "k")
    add_target(writer)
    real = writer.write

    def write(image_id, name):
        if image_id == "i":
            raise ValueError("unexpected")
        real(image_id, name)

    monkeypatch.setattr(writer, "write", write)
    assert writer.write_due()
    assert (writer.output / "m.shp").exists() and count(writer.output) == 0
    monkeypatch.undo()
    assert not writer.write_due()
    assert count(writer.output) == 1


def test_writing_goes_on_after_an_unexpected_error(writer):
    calls = []

    def before():
        calls.append(1)
        if len(calls) == 1:
            raise ValueError("unexpected")

    writer._before, writer.settle_seconds, writer.trouble_seconds = before, 0, 0.05
    add_target(writer)
    writer.start()
    for _ in range(100):
        with suppress(shapefile.ShapefileException):  # its files change one after the other
            if count(writer.output) == 1:
                break
        time.sleep(0.05)
    writer.close()
    assert count(writer.output) == 1 and len(calls) >= 2


def test_names_of_devices_are_not_used():
    assert file_name("NUL") == "image_NUL" and file_name("com1.x") == "image_com1.x"
    assert file_name("Context") == "Context"
    for name in ("a/NUL.txt", "a./b", "a /b", "../b", "/b", "c:/b", "a\\b", ""):
        assert safe_parts(name) == (), name
    assert safe_parts("x.SAFE/GRANULE/a.jp2") == ("x.SAFE", "GRANULE", "a.jp2")


def test_no_image_writes_the_files_of_another():
    number = "12345678" * 4
    assert free_name("Q", number, ["Q2", "R"]) == "Q"
    assert free_name("Q_outline", number, ["Q"]) == "Q_outline 12345678"
    assert free_name("Q", number, ["q_OUTLINE"]) == "Q 12345678"
    long = "L" * 200
    other = free_name(long + "M", number, [long])
    assert file_name(other) != file_name(long)
    assert free_name("Q", number, ["Q", "Q 12345678"]) == f"Q {number}"


@pytest.mark.parametrize(("features", "kind"), (((), "CLASS"), (("wakes",), "SHIP_TYPE")))
def test_the_columns_for_ships_are_those_of_navalytics(tmp_path, features, kind):
    store = Store(tmp_path / "project.db")
    with store.transaction() as db:
        db.execute(IMAGE, ("i", "c"))
        db.execute(TARGET, ("d",))
        db.execute("UPDATE detection SET target_type = 'cargo', motion = 'moving'")
        line = json.dumps({"type": "LineString", "coordinates": [[50, 15], [51, 15]]})
        db.execute("INSERT INTO wake VALUES ('w', 'i', 'd', ?, 0.8)", (line,))
        ShapefileWriter.mark(db, "i")
    about = SimpleNamespace(features=features, shape="box")
    writer = ShapefileWriter(store, tmp_path / "output", plugin=lambda: about)
    writer.switch_extra(True)
    writer.write_due()
    with shapefile.Reader(str(tmp_path / "output" / "n")) as reader:
        [row] = [record.as_dict() for record in reader.records()]
    assert row[kind] == "cargo" and row.get("WAKE") == ("yes" if features else None)
    assert ("AREA_M2" in row) == (not features)
    assert (tmp_path / "output" / "n_wake.shp").exists() == bool(features)
