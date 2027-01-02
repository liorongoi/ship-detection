"""What a map service may say and do, and where passwords and keys go (SEC-5)."""

import http.client
import io
import json
import logging
import socket
import subprocess
import sys
import urllib.error
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest
import rasterio
from PIL import Image
from rasterio.crs import CRS
from rasterio.errors import RasterioIOError
from rasterio.transform import from_origin
from visint_contracts.api import SourceAdd, SourceLook
from visint_service import internet, map_addresses, map_services
from visint_service.internet import Internet, NoAnswer
from visint_service.jobs import JobProblem
from visint_service.map_model import Kept
from visint_service.map_pieces import deepest, pieces_of
from visint_service.map_sources import Sources
from visint_service.sealed import seal
from visint_worker import register
from visint_worker.rasters import _check

BOX = (50.0, 15.2, 50.02, 15.22)
WMS = """<WMS_Capabilities version="1.3.0"><Capability><Request><GetMap><Format>image/jpeg</Format>
<Format>image/png</Format></GetMap></Request><Layer><Name>a</Name>{}</Layer></Capability>
</WMS_Capabilities>"""


def kept(address="https://maps.example/wms", **more):
    return replace(Kept("1", "map", "wms", "Map", address, False), **more)


class Recorder:
    """In place of the network: keeps each question, and answers all of them alike."""

    def __init__(self, content=b"\x89PNG", error=None):
        self.asked, self.content, self.error = [], content, error

    def __call__(self, url, saved, local, headers):
        self.asked.append((url, headers))
        if self.error:
            raise self.error
        return io.BytesIO(self.content)


@pytest.fixture
def sources(tmp_path):
    photos = SimpleNamespace(all=lambda: [], picture=lambda n: None)
    listed = Sources(tmp_path, Internet(tmp_path), photos)
    listed.internet.switch(True)
    listed.internet.near = lambda host: False
    return listed


# ---- what a service says ----


def test_a_service_cannot_name_a_file_as_its_grid():
    """PROJ would open it, and a path on a network tells its owner who asks."""
    bad = "<CRS>+init=//host/share:1</CRS><CRS>+proj=longlat +nadgrids=//host/a.gsb</CRS>"
    with pytest.raises(JobProblem, match="no layer"):
        map_services.read(kept(), "wms", WMS.format(bad).encode())
    _, offer = map_services.read(kept(), "wms", WMS.format(bad + "<CRS>EPSG:27700</CRS>").encode())
    assert offer.layers[0].about["crs"] == "EPSG:27700"


def test_thousands_of_grids_are_read_once(monkeypatch):
    """300 layers with 500 grids each: each grid is looked up once, and not for every layer."""
    map_services.code_of.cache_clear()
    looked = []
    monkeypatch.setattr(map_services, "CRS", SimpleNamespace(from_epsg=looked.append))
    grids = "".join(f"<CRS>EPSG:{n}</CRS>" for n in range(2000, 2500))
    layers = "".join(f"<Layer><Name>{n}</Name></Layer>" for n in range(300))
    _, offer = map_services.read(kept(), "wms", WMS.format(grids + layers).encode())
    assert len(offer.layers) == 301
    assert len(looked) == len(set(looked)) >= 499
    map_services.code_of.cache_clear()


def test_a_grid_is_asked_for_by_the_name_that_the_service_knows():
    _, offer = map_services.read(kept(), "wms", WMS.format("<SRS>EPSG:900913</SRS>").encode())
    one = kept(layer="a", about=offer.layers[0].about)
    [piece] = pieces_of(one, BOX, 10)
    assert piece.crs == "EPSG:3857" and "crs=EPSG:900913" in piece.url
    assert "format=image/png&transparent=true" in piece.url  # so that "nothing" can be told


@pytest.mark.parametrize("grids", ["+nadgrids=/x/a.gsb", "+nadgrids=@null,/x/a.gsb"])
def test_an_image_cannot_name_a_file_as_its_grid(grids):
    crs = CRS.from_proj4(f"+proj=longlat +ellps=intl {grids} +no_defs")
    image = SimpleNamespace(
        count=1, indexes=(1,), tags=lambda *_, **__: {}, crs=crs, gcps=([], None), width=9, height=9
    )
    with pytest.raises(RasterioIOError, match="names another file"):
        _check(image, 100, 1)
    image.crs, image.gcps = None, ([], crs)
    with pytest.raises(RasterioIOError, match="names another file"):
        _check(image, 100, 1)


def test_an_answer_that_cannot_be_read_is_no_crash():
    deep = b"[" * 200_000
    with pytest.raises(JobProblem):
        map_services.read(
            kept("https://a.example/arcgis/rest/services/A/MapServer"), "arcgis", deep
        )
    endless = b'{"mapName": "a", "maxImageWidth": 1e999}'
    map_services.read(kept("https://a.example/arcgis/rest/services/A/MapServer"), "arcgis", endless)


def test_only_a_map_in_web_tiles_can_lie_under_the_images():
    assert deepest(kept(kind="xyz", about={"deepest": 14})) == 14
    assert deepest(kept(about={"crs": "EPSG:3857"})) == 20
    assert deepest(kept(about={"crs": "EPSG:32639"})) is None
    assert deepest(kept(purpose="heights", kind="wcs")) is None


# ---- where it may be ----


def leads_to(monkeypatch, *addresses):
    def found(host, port, **_):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (one, port)) for one in addresses]

    monkeypatch.setattr(internet.socket, "getaddrinfo", found)


@pytest.mark.parametrize(
    "address",
    ["127.0.0.1", "10.1.2.3", "169.254.169.254", "100.64.0.1", "224.0.0.1", "::1", "fe80::1",
     "::ffff:10.0.0.1", "64:ff9b::a00:1", "2002:a00:1::"],
)  # fmt: skip
@pytest.mark.parametrize("proxy", ({}, {"https": "http://127.0.0.1:9"}))
def test_a_service_on_the_internet_leads_to_no_near_address(tmp_path, monkeypatch, address, proxy):
    web = Internet(tmp_path)
    web.switch(True)
    monkeypatch.setattr(internet.urllib.request, "getproxies", lambda: proxy)
    monkeypatch.setattr(internet.urllib.request, "proxy_bypass", lambda host: False)
    monkeypatch.setattr(
        internet.socket, "create_connection", lambda *_: pytest.fail("it was contacted")
    )
    url = "https://maps.example/wms"
    for places in ([address], ["93.184.215.14", address]):
        leads_to(monkeypatch, *places)
        with pytest.raises((JobProblem, OSError), match=r"not safe|not where"):
            web.source(url, url, False, {})


def test_every_address_of_a_service_is_tried(tmp_path, monkeypatch):
    """A computer without IPv6 may be given one of those first."""
    web, tried = Internet(tmp_path), []
    monkeypatch.setattr(internet.urllib.request, "getproxies", dict)

    def connect(place, *_):
        tried.append(place[0])
        raise OSError("not reached")

    monkeypatch.setattr(internet.socket, "create_connection", connect)
    web.switch(True)
    leads_to(monkeypatch, "2600:1f18::5", "52.1.2.3")
    with pytest.raises(OSError, match="not reached"):
        web.source("https://maps.example/a", "https://maps.example/", False, {})
    assert tried == ["2600:1f18::5", "52.1.2.3"]


def test_the_address_that_was_checked_is_the_one_that_is_contacted(tmp_path, monkeypatch):
    web, contacted = Internet(tmp_path), []
    monkeypatch.setattr(internet.urllib.request, "getproxies", dict)

    def connect(place, *_):
        contacted.append(place)
        raise OSError("far enough")

    monkeypatch.setattr(internet.socket, "create_connection", connect)
    web.switch(True)
    leads_to(monkeypatch, "93.184.215.14")
    with pytest.raises(OSError, match="far enough"):
        web.source("https://maps.example/a", "https://maps.example/", False, {})
    leads_to(monkeypatch, "192.168.1.5")
    with pytest.raises(OSError, match="far enough"):
        web.source("http://nas/a", "http://nas/", True, {})
    assert contacted == [("93.184.215.14", 443), ("192.168.1.5", 80)]


@pytest.mark.parametrize(
    "url",
    ["https://169.254.169%2e254/a", "https://a@b.example/", "https://a\\b.example/",
     "https://maps.example:443:80/", "https://\uff4daps.example/"],
)  # fmt: skip
def test_a_server_is_written_plainly(tmp_path, url):
    web = Internet(tmp_path)
    web.switch(True)
    with pytest.raises(JobProblem, match="not safe"):
        web.source(url, url, False, {})


# ---- passwords and keys ----


def test_a_key_goes_only_to_its_own_server(sources):
    sources.internet.source = asked = Recorder()
    address = "https://tiles.example/{z}/{x}/{y}.png?key=abc123"
    source = sources.add(SourceAdd(purpose="map", address=address, name="Tiles"))
    one = sources.find(source.id)
    sources._get(one, "https://tiles.example/1/1/1.png")
    sources._get(one, "https://elsewhere.example/1/1/1.png")
    sources._get(one, "http://tiles.example/1/1/1.png")
    assert ["abc123" in url for url, _ in asked.asked] == [True, False, False]
    assert "abc123" not in one.address and "abc123" not in source.model_dump_json()
    extra = json.loads((sources._file).read_text())[0]["about"]["extra"]
    assert extra == one.about["extra"] and extra != {"key": "abc123"}


def test_a_key_that_the_service_repeats_is_not_kept():
    about = map_addresses.sealed_keys({"apikey": "abc12345", "map": "sea"})
    one = kept("https://a.example/wmts", about=about)
    said = map_addresses.unsigned
    assert said("https://a.example/t/{TileRow}?apikey=abc12345&a=1", one) == (
        "https://a.example/t/{TileRow}?a=1"
    )
    assert said("https://a.example/abc12345/{TileRow}", one) == ""


def test_a_password_can_be_a_key(sources):
    sources.internet.source = asked = Recorder()
    one, _ = sources._ask(
        SourceLook(
            purpose="map", address="https://t.example/{z}/{x}/{y}?key={password}", password="p&q"
        )
    )
    sources._get(one, "https://t.example/1/1/1")
    assert asked.asked == [("https://t.example/1/1/1?key=p%26q", {})]


def test_a_password_without_a_user_is_sent(sources):
    sources.internet.source = asked = Recorder()
    sources._get(kept(password=seal("secret")), "https://maps.example/wms")
    assert asked.asked[0][1] == {"authorization": "Basic OnNlY3JldA=="}


@pytest.mark.parametrize(
    "error",
    [
        http.client.InvalidURL("in /me/secret/ is a space"),
        http.client.BadStatusLine("/me/secret/"),
        urllib.error.URLError("/me/secret/"),
        urllib.error.HTTPError("https://maps.example/me/secret/", 500, "no", {}, None),
        ValueError("/me/secret/"),
    ],
)
def test_no_error_shows_the_password(sources, caplog, error):
    sources.internet.source = Recorder(error=error)
    one = kept("https://maps.example/{user}/{password}/wms", user="me", password=seal("secret"))
    with pytest.raises(NoAnswer) as caught:
        sources._get(one, one.address)
    logging.getLogger("visint").error("what the app writes down", exc_info=caught.value)
    assert "secret" not in caplog.text


def test_a_service_that_repeats_the_password_in_other_ways():
    one = kept("https://a.example/{user}/{password}/wmts", user="me", password=seal("p s/é"))
    tail = "/tiles/{TileRow}"
    for said in (
        "https://a.example/me/p%20s%2F%C3%A9",
        "https://a.example/me/p%20s%2f%c3%a9",
        "http://a.example:8080/me/p%20s%2F%C3%A9",  # behind another server
        "https://a.example/me/p s/é",
    ):
        assert map_addresses.unsigned(said + tail, one) == (
            "https://a.example/{user}/{password}" + tail
        )
    # It is left out if the password is somewhere else, or if nothing says where it belongs.
    assert map_addresses.unsigned("https://a.example/wmts?token=p%20s%2F%C3%A9", one) == ""
    assert map_addresses.unsigned("https://a.example/open/tiles", one) == ""
    plain = kept(password=seal("secret"))
    assert map_addresses.unsigned("https://b.example/secret/x", plain) == ""
    assert map_addresses.unsigned("https://b.example/x", plain) == "https://b.example/x"


def test_a_password_is_never_part_of_the_name_of_a_server():
    with pytest.raises(JobProblem, match="name of a server"):
        map_addresses.cleaned("https://{password}.example/wms")


def test_an_answer_ends(sources, monkeypatch):
    class Trickle(io.BytesIO):
        def read(self, size=-1):
            pytest.fail("this waits until all of it is there")

        def read1(self, size=-1):
            return b"."

    monkeypatch.setattr("visint_service.map_sources.LONGEST_S", 0.1)
    sources.internet.source = lambda *_: Trickle()
    with pytest.raises(NoAnswer):
        sources._get(kept(), "https://maps.example/wms")


# ---- heights and grids in the worker ----


@pytest.mark.parametrize(
    ("name", "driver", "side"),
    [("n15_e050_3arc.dt1", "DTED", 1201), ("N15E050.hgt", "SRTMHGT", 1201)],
)
def test_the_height_files_of_maps_and_shuttle_are_read(tmp_path, name, driver, side):
    step = 1 / (side - 1)
    with rasterio.open(
        tmp_path / name, "w", driver=driver, width=side, height=side, count=1, dtype="int16",
        crs="EPSG:4326", transform=from_origin(50 - step / 2, 16 + step / 2, step, step),
    ) as file:  # fmt: skip
        file.write(np.full((1, side, side), 321, "int16"))
    found = register.Pieces({"files": [str(tmp_path / name)]}, "EPSG:32639", 1)
    spot = register.Place(450000, 1700000, True)
    assert np.allclose(found.at(spot), 321)


def test_the_north_of_the_grid_is_not_the_true_one(tmp_path):
    """Far from the middle of a zone they differ by degrees. The list keeps true metres."""
    from visint_worker.scenes import Scene

    scene = Scene()
    scene._set_grid(CRS.from_epsg(32639), from_origin(200000, 6700000, 10, 10), 1000, 1000)
    east, north = scene.true_metres(0, 500)
    assert abs(east) > 20 and abs(np.hypot(east, north) - 500) < 2
    before = scene.transform
    scene.move(east, north)
    assert (scene.transform.c - before.c, scene.transform.f - before.f) == pytest.approx(
        (0, 500), abs=0.2
    )


def test_a_map_as_webp_is_read(tmp_path):
    path = tmp_path / "a.webp"
    Image.new("RGB", (256, 256), (90, 90, 90)).save(path, "WEBP")
    with register.open_raster(path, register.MAPS) as source:
        assert source.count == 3


def test_the_library_of_the_models_reports_nothing():
    """OpenVINO brings a package that tells Google Analytics that it is used (SEC-2)."""
    look = "import visint_worker.models, sys; print(sys.modules['openvino_telemetry'])"
    done = subprocess.run([sys.executable, "-c", look], capture_output=True, text=True, check=True)
    assert done.stdout.strip() == "None"
