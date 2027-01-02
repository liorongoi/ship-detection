"""A server for several people: who comes in, what they may do, and which files they reach."""

import io
import json
import os
import stat
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from visint_service import server
from visint_service.app import Service, create_app
from visint_service.certificate import fingerprint, own
from visint_service.exchange import Exchange
from visint_service.people import People
from visint_service.problems import JobProblem
from visint_service.shared import ADMINISTRATOR, LOCAL, MEMBER, SHARED, Shared

from .conftest import PLUGINS

HOST = "ships.example:8443"
BASE = f"https://{HOST}"


class Server:
    def __init__(self, folder: Path) -> None:
        self.images, self.folder = folder / "images", folder / "data"
        self.images.mkdir()
        self.people = People(self.folder)
        self.shared = Shared(
            self.people, Exchange(self.folder / "exchange", [self.images]), [HOST], "en"
        )
        self.service = Service(self.folder / "library", PLUGINS, folder, algorithm="bright-test")
        self.app = create_app(self.service, "", 0, None, None, self.shared)
        self.dana = self.join("Dana", "administrator")
        self.noa = self.join("Noa", "member")

    def join(self, name: str, role: str) -> TestClient:
        _, secret = self.people.add(name, role)
        return self.client(secret)

    def client(self, secret: str = "") -> TestClient:
        return TestClient(self.app, base_url=BASE, headers={"x-visint-session": secret})


@pytest.fixture
def place(tmp_path):
    return Server(tmp_path)


def test_every_part_of_the_api_says_who_may_use_it(place):
    parts = {
        (method, route.path)
        for route in place.app.routes
        if isinstance(route, APIRoute) and route.path.startswith("/api/")
        for method in route.methods
    }
    changes = {part for part in parts if part[0] not in ("GET", "HEAD")}
    assert changes == {p for p in ADMINISTRATOR | MEMBER | LOCAL if p[0] != "GET"}
    assert not ADMINISTRATOR & MEMBER and not LOCAL & (ADMINISTRATOR | MEMBER)
    assert parts >= SHARED | ADMINISTRATOR


def test_only_a_personal_link_opens_it(place):
    assert place.client().get("/api/status").status_code == 403
    assert place.client("x" * 43).get("/api/status").status_code == 403
    me = place.noa.get("/api/status").json()["me"]
    assert me["name"] == "Noa" and me["administrator"] is False


@pytest.mark.parametrize(
    "headers",
    [
        {"host": "elsewhere.example:8443"},
        {"origin": "https://elsewhere.example"},
        {"origin": f"http://{HOST}"},
        {"sec-fetch-site": "cross-site"},
    ],
)
def test_other_pages_are_refused(place, headers):
    assert place.noa.get("/api/images", headers=headers).status_code == 403


def test_a_secret_is_kept_only_as_a_hash(place):
    secret = place.noa.headers["x-visint-session"]
    for file in place.folder.rglob("*"):
        assert not file.is_file() or secret.encode() not in file.read_bytes()
    if sys.platform != "win32":
        assert stat.S_IMODE((place.folder / "people.db").stat().st_mode) == 0o600


def test_a_link_stops_when_it_is_taken_away(place):
    number = next(p.id for p in place.people.all() if p.name == "Noa")
    answer = place.dana.post(f"/api/people/{number}/link").json()
    assert place.noa.get("/api/status").status_code == 403
    again = place.client(answer["address"].partition("#key=")[2])
    assert again.get("/api/status").json()["me"]["name"] == "Noa"
    assert place.dana.delete(f"/api/people/{number}").status_code == 204
    assert again.get("/api/status").status_code == 403


def test_one_administrator_stays(place):
    number = next(p.id for p in place.people.all() if p.name == "Dana")
    assert place.dana.delete(f"/api/people/{number}").status_code == 409
    answer = place.dana.put(f"/api/people/{number}/role", json={"role": "member"})
    assert answer.status_code == 409


def test_a_name_belongs_to_one_person(place):
    with pytest.raises(JobProblem, match="already"):
        place.people.add("noa", "member")
    first = place.people.named("Noa")
    place.people.remove(first.id)
    back, _ = place.people.add("Noa", "member")
    assert back.id == first.id  # the decisions are kept under this name
    for name in ("", "a\nb", "<b>", "x" * 41, " "):
        with pytest.raises(JobProblem):
            place.people.add(name, "member")


def test_names_differ_by_more_than_capitals(place):
    place.people.add("Élan", "member")
    with pytest.raises(JobProblem):
        place.people.add("élan", "member")
    with pytest.raises(JobProblem):
        place.people.add("E\u0301lan", "member")  # the same name, written in two characters
    assert place.people.named("ÉLAN").name == "Élan"


def test_a_member_cannot_change_what_counts_for_everyone(place):
    for method, path in ADMINISTRATOR:
        address = path.replace("{number}", "1").replace("{folder_id}", "1")
        answer = place.noa.request(method, address, json={})
        # A request that is not well formed is refused for that, and does nothing either.
        assert answer.status_code in (409, 422), (method, path)
    assert "administrator" in place.noa.get("/api/people").json()["message"]
    assert place.noa.put("/api/processor", json={"share": "half"}).status_code == 409
    assert place.dana.put("/api/processor", json={"share": "half"}).status_code == 204


def test_a_window_of_the_server_is_never_opened(place):
    assert place.dana.post("/api/choose", json={"kind": "files"}).status_code == 409


def test_the_app_of_one_operator_has_no_people(tmp_path):
    app = create_app(Service(tmp_path / "library", tmp_path, tmp_path), "secret", 8123)
    client = TestClient(
        app, base_url="http://127.0.0.1:8123", headers={"x-visint-session": "secret"}
    )
    assert client.get("/api/status").json()["me"] is None
    assert client.get("/api/people").status_code == 409
    assert client.get("/api/server-files", params={"path": "/"}).status_code == 409


def test_only_the_named_folders_are_reached(place, tmp_path):
    (place.images / "week 1").mkdir()
    (place.images / "a.zip").write_bytes(b"12")
    secret = tmp_path / "secret.txt"
    secret.write_text("x")
    found = place.noa.get("/api/server-files").json()
    assert [one["path"] for one in found["entries"]] == [str(place.images)]
    found = place.noa.get("/api/server-files", params={"path": str(place.images)}).json()
    assert [(e["name"], e["folder"], e["bytes"]) for e in found["entries"]] == [
        ("week 1", True, None),
        ("a.zip", False, 2),
    ]
    assert found["parent"] is None
    for path in (tmp_path, place.folder, place.images / "..", "relative", "/", "\0"):
        answer = place.noa.get("/api/server-files", params={"path": str(path)})
        assert answer.status_code == 409, path
    for part, body in {
        "images": {"paths": [str(secret)], "copy_to_library": False},
        "area": {"path": str(secret)},
        "ais/look": {"path": str(secret), "columns": None, "day_first": True},
    }.items():
        answer = place.noa.post(f"/api/{part}", json=body)
        assert answer.status_code == 409 and "may not be used" in answer.json()["message"], part


@pytest.mark.skipif(sys.platform == "win32", reason="links need a right there")
def test_a_link_does_not_lead_out(place, tmp_path):
    (place.images / "out").symlink_to(tmp_path)
    found = place.noa.get("/api/server-files", params={"path": str(place.images)}).json()
    assert found["entries"] == []
    answer = place.noa.get("/api/server-files", params={"path": str(place.images / "out")})
    assert answer.status_code == 409


def test_a_workflow_watches_only_a_named_folder(place, tmp_path):
    plan = {
        "mode": "folder", "source": "folder", "folder": str(tmp_path), "existing": False,
        "area": None, "inside_only": True, "radar": True, "optical": True, "most_cloud": 40,
        "least_cover": 1, "start": None, "until": None, "minutes": 5, "georegister": False,
        "georegister_options": None, "notify": "screen", "copy_to_library": False,
    }  # fmt: skip
    request = {"group": {"name": "New"}, "plan": plan}
    answer = place.noa.post("/api/workflows", json=request)
    assert answer.status_code == 409 and "may not be used" in answer.json()["message"]


def test_nothing_is_written_outside_of_the_own_exchange(place):
    target = place.images / "x.zip"
    assert place.dana.post("/api/support", json={"path": str(target)}).status_code == 409
    path = place.dana.post("/api/save-as", json={"kind": "new_log"}).json()
    assert place.dana.post("/api/support", json={"path": path}).status_code == 204
    # What one person fetches, another one cannot.
    assert place.noa.post("/api/fetch", json={"path": path}).status_code == 409
    address = place.dana.post("/api/fetch", json={"path": path}).json()
    answer = place.client().get(address)  # a download carries no header, but has its ticket
    assert answer.status_code == 200 and zipfile.ZipFile(io.BytesIO(answer.content)).namelist()
    assert "attachment" in answer.headers["content-disposition"]
    assert place.client().get("/api/take/wrong").status_code == 404


def test_an_upload_lands_in_the_own_exchange(place):
    path = place.noa.put("/api/uploads/area.geojson", content=b"{}").json()
    assert Path(path).read_bytes() == b"{}"
    assert Path(path).is_relative_to(place.folder / "exchange")
    for name in ("..%2F..%2Fx", "%2E%2E", "a%5Cb", "con"):
        assert place.noa.put(f"/api/uploads/{name}", content=b"").status_code in (404, 405, 409)


def test_old_files_of_the_exchange_go_away(place):
    path = Path(place.noa.put("/api/uploads/a.csv", content=b"1").json())
    old = time.time() - 2 * 86400
    os.utime(path.parent, (old, old))
    place.noa.put("/api/uploads/b.csv", content=b"1")
    assert not path.exists()


def test_each_person_has_a_language(place):
    place.noa.put("/api/language", json={"language": "he"})
    assert place.noa.get("/api/status").json()["language"] == "he"
    assert place.dana.get("/api/status").json()["language"] == "en"
    assert "מנהל" in place.noa.get("/api/people").json()["message"]


def test_a_decision_tells_who_made_it(place, sentinel2):
    batch = place.noa.post("/api/drops").json()
    for file in sentinel2.rglob("*"):
        if file.is_file():
            name = file.relative_to(sentinel2.parent).as_posix()
            place.noa.put(f"/api/drops/{batch}/{name}", content=file.read_bytes())
    [added] = place.noa.post(f"/api/drops/{batch}").json()
    image = added["image"]
    lon, lat = image["footprint"]["coordinates"][0][0][:2]
    line = {"start": [lon + 0.002, lat - 0.002], "end": [lon + 0.002, lat - 0.001]}
    drawn = place.noa.post("/api/targets", json={"image_id": image["id"], "line": line}).json()
    assert drawn["decided_by"] == "Noa"
    place.dana.patch("/api/targets", json={"ids": [drawn["id"]], "review": "declined"})
    assert place.noa.get(f"/api/targets/{drawn['id']}").json()["decided_by"] == "Dana"
    place.service.shapefiles.write_due()
    address = place.noa.post("/api/fetch", json={"shapefile_of": image["id"]}).json()
    names = zipfile.ZipFile(io.BytesIO(place.client().get(address).content)).namelist()
    assert {Path(name).suffix for name in names} >= {".shp", ".shx", ".dbf", ".prj"}


def test_a_far_administrator_reaches_no_service_of_the_server(tmp_path):
    from visint_service.internet import Internet

    near = "http://127.0.0.1:9/{z}"
    for named in ([], ["127.0.0.1:10"], ["other"]):
        with pytest.raises(JobProblem, match="must allow it first"):
            Internet(tmp_path, near=named).source(near, near, True, {})
    with pytest.raises(OSError):  # it is asked, and nothing is there
        Internet(tmp_path, near=["127.0.0.1:9"]).source(near, near, True, {})


def test_the_log_tells_who_changed_what(place, tmp_path):
    server._keep_audit(tmp_path)
    place.noa.put("/api/language", json={"language": "en"})
    place.noa.get("/api/images")
    place.client("a wrong secret").get("/api/images")
    lines = (tmp_path / "audit.log").read_text("utf-8").splitlines()
    told = [json.loads(line.split(" ", 2)[2]) for line in lines]
    assert [(t["what"], t["person"], t["status"]) for t in told] == [
        ("PUT", "Noa", 204), ("GET", None, 403),
    ]  # fmt: skip
    assert "a wrong secret" not in "".join(lines)


# ---- the server itself ----


def test_settings_that_would_be_unsafe_are_refused(tmp_path):
    data, program, images = tmp_path / "data", tmp_path / "app", tmp_path / "images"
    for folder in (data, program, images):
        folder.mkdir()
    for root in (tmp_path, data, program, program / "plugins"):
        assert server.faults(data, program, server.Settings(images=[root])), root
    assert not server.faults(data, program, server.Settings(images=[images]))
    for wrong in (
        {"port": 443},
        {"names": ["a b"]},
        {"names": []},
        {"listen": "x"},
        {"card": "0; x"},
    ):
        with pytest.raises(ValueError):
            server.Settings(**wrong)


def test_a_server_knows_how_it_is_called():
    names = server.own_names()
    assert names and server.Settings(names=names).names == names


def test_looking_at_the_server_does_not_change_its_certificate(tmp_path):
    first, _ = own(tmp_path / "certificate", ["ships"])
    before = first.read_bytes()
    assert not server.answers(tmp_path, server.Settings(names=["other"], port=1025))
    assert server.sealed_with(tmp_path, server.Settings(names=["other"])).read_bytes() == before


def test_a_certificate_is_found_from_every_folder(tmp_path, monkeypatch):
    sealed, key = own(tmp_path / "mine", ["ships"])
    monkeypatch.chdir(tmp_path / "mine")
    data = tmp_path / "data"
    options = ["--folder", str(data), "--program", str(tmp_path / "app"), "set"]
    server.main([*options, "--certificate", sealed.name, "--key", key.name])
    found = server.read(data)
    assert (found.certificate, found.key) == (sealed, key)


def test_the_certificate_is_kept_until_the_names_change(tmp_path):
    first = fingerprint(own(tmp_path, ["ships", "10.1.2.3"])[0])
    assert fingerprint(own(tmp_path, ["ships", "10.1.2.3"])[0]) == first
    assert fingerprint(own(tmp_path, ["other"])[0]) != first
    if sys.platform != "win32":
        assert stat.S_IMODE((tmp_path / "certificate.key").stat().st_mode) == 0o600


def test_a_running_server_answers_and_begins_again(tmp_path):
    import socket

    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    data, program = tmp_path / "data", tmp_path / "app"
    program.mkdir()
    base = [
        sys.executable, "-I", "-m", "visint_service.server",
        "--folder", str(data), "--program", str(program),
    ]  # fmt: skip

    def ask(*words: str) -> subprocess.CompletedProcess:
        return subprocess.run([*base, *words], capture_output=True, text=True, timeout=60)

    assert (
        ask("set", "--port", str(port), "--listen", "127.0.0.1", "--names", "localhost").returncode
        == 0
    )
    link = ask("person", "add", "Dana", "--administrator").stdout.strip()
    assert link.startswith(f"https://localhost:{port}/#key=")
    running = subprocess.Popen([*base, "run"], stdout=subprocess.PIPE, text=True)
    try:
        assert running.stdout.readline().strip() == f"https://localhost:{port}"
        assert _soon(lambda: ask("answers").returncode == 0)
        import httpx

        key = {"x-visint-session": link.partition("#key=")[2]}
        # No proxy, as for everything that stays on the computer.
        with httpx.Client(verify=False, trust_env=False, headers=key) as client:
            address = f"https://localhost:{port}/api"
            assert client.get(f"{address}/status").json()["me"]["name"] == "Dana"
            assert client.post(f"{address}/close").status_code == 204
        if sys.platform != "win32":
            assert running.stdout.readline().strip() == f"https://localhost:{port}"
            assert running.poll() is None
    finally:
        running.terminate()
        running.wait(30)


def _soon(check, seconds: float = 30) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.5)
    return False
