"""The search and the downloads, against a made-up provider."""

import base64
import hashlib
import io
import json
import time
import urllib.error
import urllib.request
from types import SimpleNamespace

import pytest
from shipdet_contracts.api import ImportResult, SearchRequest
from shipdet_service import search
from shipdet_service.downloads import Downloads
from shipdet_service.internet import Internet, _Redirects
from shipdet_service.jobs import JobProblem

RADAR = "S1C_IW_GRDH_1SDV_20261221T020629_20261221T020702_010866_015C16"
OPTICAL = "S2C_MSIL2A_20261220T064301_R120_T40RDN_20261220T095303"
PRODUCT = "S2C_MSIL1C_20261220T064301_N0513_R120_T40RDN_20261220T081500.SAFE"
SQUARE = [[56, 24], [58, 24], [58, 26], [56, 26], [56, 24]]
HALF = [[56, 24], [57, 24], [57, 26], [56, 26], [56, 24]]


class Answer(io.BytesIO):
    def __init__(self, content, status=200):
        super().__init__(content)
        self.status = status
        self.headers = {"content-length": str(len(content)), "content-md5": None}


class Provider(Internet):
    """Has one optical product of three files. `break_at` cuts the line once at that byte."""

    def __init__(self, folder, break_at=None):
        super().__init__(folder)
        self.files = {f"GRANULE/{n}.jp2": bytes([n]) * 700_000 for n in range(3)}
        self.break_at, self.wrong_once, self.asked = break_at, False, []

    def open(self, url, body=None, start=0, method=None):
        if not self.on:
            raise JobProblem("off")
        self.asked.append((url, start))
        if url == search.CATALOGUE:
            return Answer(json.dumps({"features": self.features(body)}).encode())
        if url.startswith(search.GOOGLE_LIST):
            entries = [
                {
                    "name": f"tiles/40/R/DN/{PRODUCT}/{name}",
                    "size": str(len(content)),
                    "md5Hash": base64.b64encode(hashlib.md5(content).digest()).decode(),
                }
                for name, content in self.files.items()
            ]
            return Answer(json.dumps({"items": entries}).encode())
        content = self.files[url.split(f"{PRODUCT}/")[1]]
        if self.wrong_once:
            self.wrong_once = False
            content = b"x" * len(content)
        if self.break_at and not start:
            content, self.break_at = content[: self.break_at], None
        return Answer(content[start:], 206 if start else 200)

    def features(self, body):
        optical = body["collections"] == ["sentinel-2-l2a"]
        about = {"datetime": "2026-12-20T06:43:01Z", "eo:cloud_cover": 12.5}
        return [
            {
                "id": OPTICAL if optical else RADAR,
                "properties": about,
                "geometry": {"type": "Polygon", "coordinates": [HALF]},
                "assets": {"vv": {}, "vh": {}},
            }
        ]


def request(**other):
    return SearchRequest(
        area={"type": "Polygon", "coordinates": [SQUARE]},
        start="2026-12-01",
        end="2026-12-24",
        satellites=["S1", "S2"],
        **other,
    )


def online(folder, **other):
    provider = Provider(folder, **other)
    provider.switch(True)
    return provider


def test_nothing_is_contacted_until_the_switch_is_on(tmp_path):
    internet = Internet(tmp_path)
    with pytest.raises(JobProblem, match="switched off"):
        search.search(internet, request(), [])
    internet.switch(True)
    assert Internet(tmp_path).on, "the choice is remembered"
    locked = Internet(tmp_path, locked=True)
    assert not locked.on
    with pytest.raises(JobProblem):
        locked.switch(True)
    with pytest.raises(JobProblem, match="not safe"):
        internet.open("http://example.org")


def test_search(tmp_path):
    found = search.search(online(tmp_path), request(), [PRODUCT.removesuffix(".SAFE")])
    assert {f.id: f.in_library for f in found} == {OPTICAL: True, RADAR: False}
    assert all(f.covered == 0.5 for f in found)
    assert {f.satellite: f.cloud for f in found} == {"S2": 12.5, "S1": None}


def test_size_of_a_download(tmp_path):
    assert search.megabytes(online(tmp_path), OPTICAL) == 2.1


def run(tmp_path, provider, until, start=True):
    taken = []

    def take(paths):
        for path in paths:
            taken.append({p.name: p.read_bytes() for p in path.rglob("*") if p.is_file()})
        return [ImportResult(path=str(p)) for p in paths]

    downloads = Downloads(tmp_path / "d", provider, SimpleNamespace(take=take), lambda: None)
    if start:
        downloads.add([OPTICAL])
    downloads.start()
    end = time.monotonic() + 20
    while not until(downloads) and time.monotonic() < end:
        time.sleep(0.02)
    downloads.close()
    return taken, downloads


@pytest.mark.parametrize("trouble", ["none", "broken line", "damaged file"])
def test_download_ends_with_a_whole_product(tmp_path, monkeypatch, trouble):
    monkeypatch.setattr("shipdet_service.downloads.WAITS", (0, 0))
    provider = online(tmp_path, break_at=300_000 if trouble == "broken line" else None)
    provider.wrong_once = trouble == "damaged file"
    [product], downloads = run(tmp_path, provider, lambda d: not d.all())
    assert product == {k.split("/")[1]: v for k, v in provider.files.items()}
    assert (300_000 in [start for _, start in provider.asked]) == (trouble == "broken line")
    assert not list(downloads.folder.iterdir()), "nothing is left behind"


def test_download_goes_on_after_the_app_was_closed(tmp_path, monkeypatch):
    provider = online(tmp_path)
    folder = tmp_path / "d"
    whole = folder / OPTICAL / PRODUCT / "GRANULE" / "0.jp2"
    whole.parent.mkdir(parents=True)
    whole.write_bytes(provider.files["GRANULE/0.jp2"])
    (folder / f"{OPTICAL}.json").write_text("{}")
    [product], _ = run(tmp_path, provider, lambda d: not d.all(), start=False)
    assert len(product) == 3
    assert not any(url.endswith("0.jp2") for url, _ in provider.asked)


def test_download_waits_while_the_internet_is_switched_off(tmp_path):
    provider = online(tmp_path)
    ask = provider.open

    def then_off(url, *more, **named):
        if url.endswith("1.jp2") and provider.on:
            provider.switch(False)
        return ask(url, *more, **named)

    provider.open = then_off
    seen = []

    def until(downloads):
        items = downloads.all()
        if not provider.on and items and items[0].state == "queued":
            seen.append("waits")
            provider.open = ask
            provider.switch(True)
        return not items

    [product], _ = run(tmp_path, provider, until)
    assert seen and len(product) == 3


def test_failed_download_says_why_and_can_be_removed(tmp_path, monkeypatch):
    provider = online(tmp_path)

    def refuse(url, *_, **__):
        raise urllib.error.HTTPError(url, 404, "gone", {}, None)

    monkeypatch.setattr(provider, "json", lambda *_: {"features": []})
    monkeypatch.setattr(provider, "open", refuse)
    _, downloads = run(tmp_path, provider, lambda d: d.all()[0].state == "failed")
    assert "no longer offers" in downloads.all()[0].error
    downloads.remove(OPTICAL)
    assert not downloads.all()
    assert not list(downloads.folder.iterdir())


@pytest.mark.parametrize("name", ["../x", "a/../../x", "/x", "a\\b", "..", "c:x"])
def test_unsafe_names_are_refused(name):
    from shipdet_service.downloads import _safe

    assert not _safe(name)


def test_online_map_pieces(tmp_path, monkeypatch):
    from shipdet_service.online_maps import tile

    internet = online(tmp_path)
    monkeypatch.setattr(internet, "open", lambda url: Answer(b"\x89PNG" + url.encode()))
    assert tile(internet, "streets", 3, 1, 2)[1] == "image/png"
    assert tile(internet, "streets", 3, 8, 2) is None, "outside the world"
    assert tile(internet, "other", 3, 1, 2) is None
    monkeypatch.setattr(internet, "open", lambda url: Answer(b"<html>"))
    assert tile(internet, "streets", 3, 1, 2) is None, "not a picture"
    internet.switch(False)
    assert tile(internet, "streets", 3, 1, 2) is None


@pytest.mark.parametrize(
    "address",
    (
        "http://storage.googleapis.com/x",
        "https://else.example/x",
        "https://storage.googleapis.com@else.example/x",
        "https://storage.googleapis.com:444/x",
    ),
)
def test_only_known_providers_are_contacted(tmp_path, address):
    internet = Internet(tmp_path)
    internet.switch(True)
    with pytest.raises(JobProblem, match="not safe"):
        internet.open(address)
    asked = urllib.request.Request("https://storage.googleapis.com/a")
    with pytest.raises(urllib.error.URLError):
        _Redirects().redirect_request(asked, None, 302, "Found", {}, address)
