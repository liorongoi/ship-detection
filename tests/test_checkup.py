import sys
import time
import zipfile
from importlib.metadata import version

import pytest
from visint_service.checkup import REPORT, Checkup, _without_names
from visint_service.store import Store

from .test_service import IMAGE

WRITES = """
import sys
sys.argv[1:4] = []
open(sys.argv[2], "w").write("Navalytics Plus self-test, version {version}\\nRESULT: {result}\\n")
"""


@pytest.fixture
def make(tmp_path):
    def with_result(result, script=WRITES):
        store = Store(tmp_path / "project.db")
        program = script.replace("{version}", version("navalytics-plus")).replace(
            "{result}", result
        )
        # Called as: python -c PROGRAM selftest --models FOLDER --report FILE
        worker = (sys.executable, "-c", program)
        return Checkup(store, tmp_path, tmp_path, lambda: None, worker)

    return with_result


def ended(checkup):
    for _ in range(200):
        if checkup.state != "running":
            return checkup.state
        time.sleep(0.05)
    raise AssertionError("still running")


def test_a_new_installation_is_tested_once(make, tmp_path):
    checkup = make("everything passed")
    checkup.start()
    assert checkup.state == "none"  # nothing to test with
    (tmp_path / "sample-a.npz").touch()
    checkup.start()
    assert ended(checkup) == "passed"
    failing = make("something failed, see above")
    failing.start()
    assert failing.state == "passed"  # not run again
    failing.run()
    assert ended(failing) == "failed"


def test_a_test_that_crashes_has_failed(make):
    checkup = make("", "raise SystemExit(3)")
    checkup.run()
    assert ended(checkup) == "failed"


def test_a_test_of_an_earlier_version_does_not_count(make, tmp_path):
    (tmp_path / REPORT).write_text("version 0.0.1\nRESULT: everything passed\n")
    assert make("").state == "none"


def test_the_support_file_names_no_image(make, tmp_path):
    checkup = make("")
    with checkup.store.transaction() as db:
        db.execute(IMAGE, ("i", "c"))
        db.execute("UPDATE image SET name = 'SECRET_PLACE'")
        db.execute("INSERT INTO image_group VALUES ('g', 'G', '2026-01-01T00:00:00Z')")
        db.execute(
            """INSERT INTO workflow VALUES ('g', '{"folder": "D:/CLIENT FOLDER"}', 'active', NULL,
                                            '', NULL, '')"""
        )
        db.execute(
            """INSERT INTO workflow_item (group_id, key, name, state, changed_utc)
               VALUES ('g', 'x', 'HIDDEN BAY.zip', 'found', '')"""
        )
        db.execute(
            """INSERT INTO job (id, image_id, state, position, settings, detector,
                                detector_version, created_utc, error)
               VALUES ('j', 'i', 'failed', 1, '{}', 'skylight-s1', '1', '2026-01-01T00:00:00Z',
                       'SECRET_PLACE: No memory left in s1a-iw-grd-20241220t1451.tiff')"""
        )
    (tmp_path / "app.log").write_text(
        "2026-12-24 a fault in /a/S1A_IW_20241220T1451.SAFE\nHIDDEN BAY.zip\nin D:/CLIENT FOLDER"
    )
    checkup.save(tmp_path / "log.zip")
    with zipfile.ZipFile(tmp_path / "log.zip") as file:
        log = file.read("app.log").decode()
        assert log.startswith("2026-12-24 a fault in (path)\n")
        assert "HIDDEN" not in log and "CLIENT" not in log
        jobs = file.read("jobs.csv").decode()
    assert (
        "failed" in jobs
        and "No memory left" in jobs
        and "SECRET" not in jobs
        and "20241220" not in jobs
    )


def test_the_card_that_was_found_is_told(make, tmp_path):
    checkup = make("")
    assert checkup.card == ""
    (tmp_path / REPORT).write_text("NVIDIA graphics card      Using the graphics card RTX.\nmore\n")
    assert checkup.card == "Using the graphics card RTX."


def test_a_very_long_line_is_cut():
    begin = time.monotonic()
    assert len(_without_names("a1" * 500_000 + "\nnext")) < 5000
    assert len(_without_names('"/a' * 300_000)) < 5000
    assert time.monotonic() - begin < 5


def test_no_place_of_a_file_is_told():
    told = _without_names(
        "/home/dana/my images/harbour north.zip is damaged\n"
        "ValueError: 'C:\\\\Users\\\\Dana Levi\\\\x y.tif' is bad\n"
        '  File "C:\\Users\\Dana Levi\\python\\service\\jobs.py", line 5, in go\n'
        "image of Night Harbour at 5/6 of \\\\server\\share\\a b\n",
        ["Night Harbour"],
    )
    assert told.split("\n") == [
        "(path)",
        "ValueError: (path) is bad",
        '  File "service\\jobs.py", line 5, in go',
        "image of (image) at 5/6 of (path)",
        "",
    ]
