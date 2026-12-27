import json
import math
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import httpx
import numpy as np
import pytest
from fastapi.testclient import TestClient
from visint_service.app import Service, create_app
from visint_service.store import Store, StoreError

from .conftest import save

HOST = "http://127.0.0.1:8123"


@pytest.fixture
def client(tmp_path):
    app = create_app(Service(tmp_path / "library", tmp_path, tmp_path), "secret", 8123)
    return TestClient(app, base_url=HOST, headers={"x-visint-session": "secret"})


def test_import_reports_each_file(client, sentinel2, landsat, tmp_path):
    damaged = tmp_path / "damaged.zip"
    damaged.write_bytes(b"PK")
    paths = [str(sentinel2), str(damaged), str(landsat), str(sentinel2), str(tmp_path / "gone")]
    answers = client.post("/api/images", json={"paths": paths}).json()
    assert [bool(a["image"]) for a in answers] == [True, False, True, True, False]
    assert answers[3]["already_added"]
    assert "not found" in answers[4]["problem"]
    images = client.get("/api/images").json()
    assert [i["satellite"] for i in images] == ["S2", "L9"]


def test_a_folder_with_several_products_adds_them_all(client, sentinel2, landsat, sentinel1):
    (sentinel2.parent / "notes").mkdir()
    answers = client.post("/api/images", json={"paths": [str(sentinel2.parent)]}).json()
    assert sorted(a["image"]["satellite"] for a in answers) == ["L9", "S1", "S2"]


def test_status(client):
    answer = client.get("/api/status").json()
    assert answer["air_gapped"] is True and answer["free_disk_gb"] > 0


@pytest.mark.parametrize(
    "headers",
    [
        {"x-visint-session": "wrong"},
        {"x-visint-session": ""},
        {"origin": "https://elsewhere.example"},
        {"host": "elsewhere.example:8123"},
        {"sec-fetch-site": "cross-site"},
    ],
)
def test_other_pages_are_refused(client, headers):
    assert client.get("/api/images", headers=headers).status_code == 403


def test_only_the_header_signs_in(client):
    page = TestClient(client.app, base_url=HOST)
    page.cookies.set("visint_session", "secret")  # browsers send cookies to other servers too
    assert page.get("/api/status").status_code == 403
    answer = page.get("/api/status", headers={"x-visint-session": "secret"})
    assert answer.status_code == 200 and "set-cookie" not in answer.headers
    assert "default-src 'self'" in answer.headers["content-security-policy"]


def test_dropped_files_become_a_product_in_the_library(client, sentinel2, tmp_path):
    batch = client.post("/api/drops").json()
    for file in sentinel2.rglob("*"):
        if file.is_file():
            name = file.relative_to(sentinel2.parent).as_posix()
            answer = client.put(f"/api/drops/{batch}/{name}", content=file.read_bytes())
            assert answer.status_code == 204
    [answer] = client.post(f"/api/drops/{batch}").json()
    assert answer["image"]["in_library"] and answer["path"] == sentinel2.name
    image = answer["image"]["id"]
    kept = tmp_path / "library" / "images"
    assert [p.name for p in kept.iterdir()] == [image]
    assert client.delete(f"/api/images/{image}").status_code == 204
    assert list(kept.iterdir()) == [] and client.get("/api/images").json() == []


@pytest.mark.parametrize("name", ["%2e%2e/%2e%2e/x", "a/%2e%2e/%2e%2e/%2e%2e/x", "C:%5Cx", "a%3Ab"])
def test_dropped_files_stay_in_their_folder(client, name):
    batch = client.post("/api/drops").json()
    answer = client.put(f"/api/drops/{batch}/{name}", content=b"x")
    assert answer.status_code in (404, 405, 409)
    assert client.put(f"/api/drops/zz/{name}", content=b"x").status_code in (404, 405, 409)


def test_copying_into_the_library_leaves_the_original(client, landsat):
    [answer] = client.post(
        "/api/images", json={"paths": [str(landsat)], "copy_to_library": True}
    ).json()
    assert answer["image"]["in_library"] and landsat.is_dir()


def test_what_the_page_needs_at_the_start(client):
    now = client.get("/api/now").json()
    assert now["jobs"] == [] and now["locked_shapefiles"] == []
    assert client.get("/api/targets").json()["features"] == []
    assert client.post("/api/jobs", json={"image_ids": ["none"]}).status_code == 409
    assert client.get("/api/images/abc/tiles/true/1/0/0").status_code == 204
    assert client.get("/api/images/abc/tiles/other/1/0/0").status_code == 404
    assert client.get("/api/images/abc/tiles/true/1/0/0?stretch=1-2@90").status_code == 204
    assert client.get("/api/images/abc/tiles/true/1/0/0?stretch=../x").status_code == 422
    seen = "west=1&south=1&east=2&north=2"
    assert client.get(f"/api/images/abc/levels/true?{seen}").json() is None
    assert (
        client.get("/api/images/abc/levels/true?west=nan&south=1&east=2&north=2").status_code == 422
    )


def test_published_api_description_is_current(client):
    saved = Path(__file__).parent.parent / "docs" / "openapi.json"
    assert json.loads(saved.read_text("utf-8")) == client.app.openapi(), (
        "Run: python tools/write_openapi.py"
    )


IMAGE = (
    "INSERT INTO image (id, checksum, name, satellite, product_type, time_utc, orbit_direction,"
    " footprint, path, in_library, usable_area, shapefile_due, added_utc)"
    " VALUES (?, ?, 'n', 'S2', 'MSIL1C', '2024-01-01T00:00:00Z',"
    " NULL, '{}', 'p', 0, NULL, 0, 't')"
)
TARGET = (
    "INSERT INTO detection (id, image_id, source, lon, lat, motion, motion_by, zone)"
    " VALUES ('d', 'i', 'manual', 50, 15, 'standing', 'operator', 'sea')"
)


def test_database_rules(tmp_path):
    store = Store(tmp_path / "library.db")
    with store.transaction() as db:
        db.execute(IMAGE, ("i", "c"))
        db.execute(TARGET)
        db.execute("INSERT INTO decision VALUES (NULL, 'd', 't', 'review', 'a', 'b')")
        db.execute("UPDATE detection SET lon = 51")
    near = "SELECT number FROM detection_place WHERE min_lon >= 50.9 AND max_lon <= 51.1"
    with store.transaction() as db:
        assert len(db.execute(near).fetchall()) == 1
    for change in ("DELETE FROM decision", "UPDATE decision SET new_value = 'c'"):
        with pytest.raises(sqlite3.IntegrityError, match="cannot be changed"):
            with store.transaction() as db:
                db.execute(change)
    with pytest.raises(sqlite3.IntegrityError), store.transaction() as db:
        db.execute(IMAGE, ("i2", "c"))
    # Deleting the image removes its targets, and keeps the decisions.
    with store.transaction() as db:
        db.execute("DELETE FROM image")
        assert not db.execute(near).fetchall()
        assert db.execute("SELECT count(*) FROM decision").fetchone()[0] == 1


def test_failed_change_is_undone_and_file_reopens(tmp_path):
    path = tmp_path / "library.db"
    with pytest.raises(RuntimeError), Store(path).transaction() as db:
        db.execute(IMAGE, ("i", "c"))
        raise RuntimeError
    with Store(path).transaction() as db:
        assert db.execute("SELECT count(*) FROM image").fetchone()[0] == 0


def test_newer_library_is_left_alone(tmp_path):
    path = tmp_path / "library.db"
    with sqlite3.connect(path) as db:
        db.execute("PRAGMA user_version = 99")
    with pytest.raises(StoreError, match="newer version"):
        Store(path)


def test_a_library_of_an_earlier_version_is_brought_up_to_date(tmp_path):
    path = tmp_path / "library.db"
    Store(path)
    with sqlite3.connect(path) as db:  # as it was
        db.executescript(
            """ALTER TABLE job DROP COLUMN cutoff; ALTER TABLE detection DROP COLUMN note;
               ALTER TABLE detection ADD COLUMN crop_path TEXT; PRAGMA user_version = 1;
               DROP TABLE ais_target; ALTER TABLE image DROP COLUMN match_due;
               ALTER TABLE detection DROP COLUMN before_ais;
               ALTER TABLE ais_layer DROP COLUMN targets; ALTER TABLE ais_layer DROP COLUMN positions;
               ALTER TABLE ais_position ADD COLUMN rejected_as TEXT;
               DROP INDEX image_in_group; ALTER TABLE image DROP COLUMN group_id;
               DROP TABLE image_group;
               INSERT INTO image VALUES ('i', 'c', 'n', 'S2', 'p', 't', NULL, '{}', 'x', 0, NULL,
                                         0, 't');
               INSERT INTO job (id, image_id, state, position, settings, detector,
                                detector_version, created_utc)
               VALUES ('j', 'i', 'done', 1, '{"cutoff": 0.8}', 'd', '1', 't');"""
        )
    with Store(path).transaction() as db:
        assert db.execute("SELECT cutoff FROM job").fetchone()[0] == 0.8
        assert "note" in {r["name"] for r in db.execute("PRAGMA table_info(detection)")}
        assert db.execute("SELECT group_id FROM image").fetchone()[0] is None
        db.execute("INSERT INTO image_group VALUES ('g', 'Week 51', 't')")
        db.execute("UPDATE image SET group_id = 'g'")
        db.execute("DELETE FROM image_group")  # the image stays
        assert db.execute("SELECT group_id FROM image").fetchone()[0] is None


def test_the_app_starts_once_and_closes_cleanly(tmp_path):
    command = [sys.executable, "-m", "visint_service.main", "--no-browser"]
    command += ["--folder", str(tmp_path / "library")]
    first = subprocess.Popen(command, stdout=subprocess.PIPE, text=True)
    try:
        address = first.stdout.readline().strip()
        base, _, key = address.partition("/#key=")
        with httpx.Client(base_url=base, trust_env=False) as page:
            assert page.get("/api/status").status_code == 403
            page.headers["x-visint-session"] = key
            assert page.get("/api/status").status_code == 200
            # A second start hands over the running app and ends.
            again = subprocess.run(command, capture_output=True, text=True, timeout=30, check=True)
            assert again.stdout.strip() == address
            with page.stream("GET", "/api/events") as events:
                assert next(events.iter_lines()).startswith("data: ")
                assert page.post("/api/close").status_code == 204
        assert first.wait(timeout=20) == 0
    finally:
        first.kill()
        first.stdout.close()
    assert not (tmp_path / "library" / "session.json").exists()


@pytest.mark.parametrize("deep", [False, True])
def test_an_orthophoto_lies_under_the_map(client, tmp_path, deep):
    pixels = np.random.default_rng(1).integers(0, 200, (600, 500), "uint16")
    save(tmp_path / "my photo.tif", pixels * (50 if deep else 1), 10)
    path = str(tmp_path / "my photo.tif")
    assert client.post("/api/orthophotos", json={"path": path}).status_code == 204
    [photo] = client.get("/api/orthophotos").json()
    west, south, east, north = photo["bounds"]
    assert photo["name"] == "my photo" and 0.03 < east - west < 0.06 and 0.04 < north - south < 0.07
    x = int(((west + east) / 2 + 180) / 360 * 2**12)
    middle = math.radians((south + north) / 2)
    y = int((1 - math.asinh(math.tan(middle)) / math.pi) / 2 * 2**12)
    tile = client.get(f"/api/orthophotos/{photo['id']}/tiles/12/{x}/{y}")
    assert tile.status_code == 200 and tile.content[8:12] == b"WEBP"
    assert client.get(f"/api/orthophotos/{photo['id']}/tiles/12/1/1").status_code == 204
    assert client.delete(f"/api/orthophotos/{photo['id']}").status_code == 204
    assert client.get("/api/orthophotos").json() == []


def test_an_unusable_orthophoto_is_refused(client, tmp_path):
    save(tmp_path / "nowhere.tif", np.ones((9, 9), "uint16"), 10, crs=None)
    (tmp_path / "words.tif").write_text("no picture")
    # This format could make the app open any other file or address.
    (tmp_path / "trick.tif").write_text('<VRTDataset rasterXSize="1" rasterYSize="1"/>')
    for name, words in {"nowhere": "belongs", "words": "cannot be read", "trick": "read"}.items():
        answer = client.post("/api/orthophotos", json={"path": str(tmp_path / f"{name}.tif")})
        assert answer.status_code == 409 and words in answer.json()["message"]
    assert client.get("/api/orthophotos").json() == []


def test_two_quick_clicks_start_one_app(tmp_path):
    command = [sys.executable, "-m", "visint_service.main", "--no-browser"]
    command += ["--folder", str(tmp_path)]
    both = [subprocess.Popen(command, stdout=subprocess.PIPE, text=True) for _ in range(2)]
    try:
        first, second = (app.stdout.readline() for app in both)
        assert first == second and first.startswith("http://127.0.0.1:")
        end = time.monotonic() + 10
        while all(app.poll() is None for app in both) and time.monotonic() < end:
            time.sleep(0.05)
        assert [app.poll() for app in both].count(0) == 1
    finally:
        for app in both:
            app.terminate()
            app.communicate(timeout=20)
