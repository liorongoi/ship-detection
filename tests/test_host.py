"""Changes between algorithms, each with a library of its own."""

import html
import json
import re
import shutil

import pytest
from fastapi.testclient import TestClient
from visint_contracts.api import JobRequest
from visint_contracts.plugin import Noun, named
from visint_service.app import Service, create_app
from visint_service.host import Host
from visint_service.problems import JobProblem
from visint_service.security import HEADER

from .conftest import PLUGINS
from .test_queue import wait

SECRET = "secret"


@pytest.fixture
def opened(tmp_path):
    """Opens the app, as often as a test wants."""
    made = []

    def make(library, algorithm):
        return Service(
            library, tmp_path / "plugins", tmp_path / "area", pictures=False, algorithm=algorithm
        )

    def opened():
        while made:
            made.pop().__exit__(None, None, None)
        host = Host(tmp_path, tmp_path / "plugins", make, SECRET, 8123)
        client = TestClient(host, base_url="http://127.0.0.1:8123", headers={HEADER: SECRET})
        client.__enter__()
        client.host = host
        made.append(client)
        return client

    shutil.copytree(PLUGINS, tmp_path / "plugins")
    yield opened
    for client in made:
        client.__exit__(None, None, None)


def choose(client, name):
    return client.put("/api/algorithms", json={"name": name})


def names(client):
    return [one["name"] for one in client.get("/api/images").json()]


def test_each_algorithm_keeps_its_own_images_and_results(opened, large_image, tmp_path):
    client = opened()
    about = client.get("/api/algorithms").json()
    installed = ["bright-areas", "bright-test", "bright-tool"]
    assert [one["name"] for one in about["installed"]] == installed
    assert about["now"]["name"] == "bright-areas" and about["ready"]
    assert about["installed"][2]["kinds"] == ["command"]

    assert choose(client, "bright-test").status_code == 204
    assert client.get("/api/status").json()["algorithm"]["name"] == "bright-test"
    [added] = client.post("/api/images", json={"paths": [str(large_image)]}).json()
    image = added["image"]["id"]
    client.post("/api/jobs", json={"image_ids": [image]})
    refused = choose(client, "bright-areas")
    assert refused.status_code == 409 and "still under way" in refused.text
    wait(lambda: not client.host.service.busy)
    found = client.get("/api/images").json()[0]["targets"]
    assert found > 0

    assert choose(client, "bright-areas").status_code == 204
    assert names(client) == []
    client = opened()  # the choice stays
    assert client.get("/api/status").json()["algorithm"]["name"] == "bright-areas"
    assert choose(client, "bright-test").status_code == 204
    assert client.get("/api/images").json()[0]["targets"] == found
    assert (tmp_path / "libraries" / "bright-test" / "output").is_dir()


def test_settings_of_the_app_go_along(opened):
    client = opened()
    client.put("/api/language", json={"language": "he"})
    choose(client, "bright-test")
    assert client.host.service.language.now == "he"
    client.put("/api/language", json={"language": "en"})
    choose(client, "bright-areas")
    assert client.host.service.language.now == "en"


def test_what_is_not_installed_or_broken_is_not_opened(opened, tmp_path):
    client = opened()
    assert choose(client, "unknown").status_code == 409
    broken = tmp_path / "libraries" / "bright-test"
    broken.mkdir()
    (broken / "project.db").write_bytes(b"not a database" * 1000)
    with pytest.raises(Exception, match=r"."):
        client.host.service.library_changed()
        assert choose(client, "bright-test").status_code < 400
    # The one before is open again, and stays the choice.
    assert client.get("/api/status").json()["algorithm"]["name"] == "bright-areas"
    assert opened().get("/api/status").json()["algorithm"]["name"] == "bright-areas"


def test_results_stay_where_their_algorithm_is_gone(opened, large_image, tmp_path):
    client = opened()
    choose(client, "bright-test")
    client.post("/api/images", json={"paths": [str(large_image)]})
    shutil.rmtree(tmp_path / "plugins" / "bright-test")
    client = opened()
    about = client.get("/api/algorithms").json()
    assert about["now"]["name"] == "bright-test" and not about["ready"]
    assert len(names(client)) == 1
    with pytest.raises(JobProblem, match="not installed"):
        client.host.service.jobs.add(
            JobRequest(image_ids=[client.get("/api/images").json()[0]["id"]])
        )
    assert choose(client, "bright-areas").status_code == 204


# ---- the word for what it finds ----

SHIP = Noun(en=("ship", "ships"), he=("ספינה", "ספינות", "ספינת"))
ANT = Noun(en=("aircraft", "aircraft"), he=("מטוס", "מטוסים", "מטוס"))


@pytest.mark.parametrize(
    ("text", "noun", "says"),
    (
        ("Targets: a target, 2 targets.", SHIP, "Ships: a ship, 2 ships."),
        ("A target is here.", ANT, "An aircraft is here."),
        ("Saved in C:\\targets\\target_1.csv", SHIP, "Saved in C:\\targets\\target_1.csv"),
        ("המטרה הזאת, 3 מטרות ומטרת רדאר", SHIP, "הספינה הזאת, 3 ספינות וספינת רדאר"),
        ("667 מטרים", SHIP, "667 מטרים"),
        ("A target", Noun(), "A target"),
    ),
)
def test_the_app_speaks_of_what_the_algorithm_finds(text, noun, says):
    assert named(text, noun) == says


def test_problems_and_the_page_use_the_word(opened, tmp_path):
    place = tmp_path / "plugins" / "bright-test" / "plugin.json"
    about = json.loads(place.read_text("utf-8")) | {"noun": SHIP.model_dump()}
    place.write_text(json.dumps(about), "utf-8")
    client = opened()
    assert "target" in client.post("/api/training", json={"folder": str(tmp_path)}).text
    choose(client, "bright-test")
    said = client.post("/api/training", json={"folder": str(tmp_path)}).json()["message"]
    assert "reviewed ships" in said and "target" not in said


def test_the_page_learns_the_word(tmp_path):
    (tmp_path / "page").mkdir()
    (tmp_path / "page" / "index.html").write_text('<!doctype html>\n<html lang="en">', "utf-8")
    service = Service(tmp_path / "library", PLUGINS.parents[1] / "plugins", tmp_path)
    app = create_app(service, SECRET, 8123, tmp_path / "page")
    client = TestClient(app, base_url="http://127.0.0.1:8123")
    guide = tmp_path / "page" / "guide" / "he"
    guide.mkdir(parents=True)
    (guide / "index.html").write_text("<p>מטרות, target.</p>", "utf-8")
    assert client.get("/guide/he/index.html").text == "<p>ספינות, ship.</p>"
    assert client.get("/guide/he/../../index.html").status_code != 500
    assert client.get("/guide/else.html").status_code == 404
    text = client.get("/").text
    [about] = re.findall(r'<html lang="en" data-algorithm="([^"]*)">', text)
    about = json.loads(html.unescape(about))
    assert about["name"] == "ships" and about["noun"]["en"] == ["ship", "ships"] and about["wakes"]
