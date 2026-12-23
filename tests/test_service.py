import json
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from shipdet_service.app import create_app
from shipdet_service.store import Store, StoreError

HOST = "http://127.0.0.1:8123"


@pytest.fixture
def client(tmp_path):
    app = create_app(tmp_path / "library", "secret", 8123)
    return TestClient(app, base_url=HOST, headers={"x-shipdet-session": "secret"})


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


def test_status(client):
    answer = client.get("/api/status").json()
    assert answer["air_gapped"] is True and answer["free_disk_gb"] > 0


@pytest.mark.parametrize(
    "headers",
    [
        {"x-shipdet-session": "wrong"},
        {"x-shipdet-session": ""},
        {"origin": "https://elsewhere.example"},
        {"host": "elsewhere.example:8123"},
        {"sec-fetch-site": "cross-site"},
    ],
)
def test_other_pages_are_refused(client, headers):
    assert client.get("/api/images", headers=headers).status_code == 403


def test_cookie_also_opens_the_service(tmp_path):
    app = create_app(tmp_path / "library", "secret", 8123)
    client = TestClient(app, base_url=HOST, cookies={"shipdet_session": "secret"})
    assert client.get("/api/status").status_code == 200


def test_published_api_description_is_current(client):
    saved = Path(__file__).parent.parent / "docs" / "openapi.json"
    assert json.loads(saved.read_text("utf-8")) == client.app.openapi(), (
        "Run: python tools/write_openapi.py"
    )


IMAGE = (
    "INSERT INTO image VALUES (?, ?, 'n', 'S2', 'MSIL1C', '2024-01-01T00:00:00Z',"
    " NULL, '{}', 'p', 0, NULL, 't')"
)
SHIP = (
    "INSERT INTO detection (id, image_id, source, lon, lat, motion, motion_by, zone)"
    " VALUES ('d', 'i', 'manual', 50, 15, 'standing', 'operator', 'sea')"
)


def test_database_rules(tmp_path):
    store = Store(tmp_path / "library.db")
    with store.transaction() as db:
        db.execute(IMAGE, ("i", "c"))
        db.execute(SHIP)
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
    # Deleting the image removes its ships, and keeps the decisions.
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
