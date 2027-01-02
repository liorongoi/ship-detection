"""Geo-registration of made-up images, with the real worker and a small map server."""

import json
import math
import os
import shutil
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest
import rasterio
import torch
from PIL import Image as Picture
from rasterio.enums import Resampling
from rasterio.transform import from_origin
from rasterio.warp import reproject, transform_bounds
from visint_contracts.api import (
    GroupChoice,
    JobRequest,
    RegistrationOptions,
    SourceAdd,
    SourceLook,
    WorkflowPlan,
    WorkflowRequest,
)
from visint_service import map_addresses, registration, workflows
from visint_service import sources as workflow_sources
from visint_service.internet import Internet
from visint_service.jobs import JobProblem
from visint_service.map_model import COPERNICUS, Kept
from visint_service.map_pieces import pieces_of
from visint_service.map_sources import Sources
from visint_service.sealed import seal
from visint_worker import register
from visint_worker.products import recognise

from .conftest import S1, TARGETS, large_sentinel2, make_sentinel1, save
from .map_server import MapServer
from .test_queue import Bench, wait

EAST, NORTH = 120, -70  # metres that the image must be moved
SIDE, SPARE = 2400, 100  # pixels of the image, and how far the map reaches around it
CRS = "EPSG:32639"


def noise(rng, side, size):
    """Smooth hills of about `size` pixels, from 0 to 1."""
    small = rng.random((side // size + 2, side // size + 2), "float32")
    large = Picture.fromarray(small).resize((side, side), Picture.Resampling.BICUBIC)
    return np.clip(np.asarray(large), 0, 1)


def world(seed=7):
    """Dark water, and land with fields and roads in it."""
    rng, side = np.random.default_rng(seed), SIDE + 2 * SPARE
    land = noise(rng, side, 300) > 0.5
    fields = np.round(noise(rng, side, 24) * 6) / 6
    return land, np.where(land, 1200 + 2500 * fields, 500).astype("float32")


@pytest.fixture(scope="module")
def place(tmp_path_factory):
    """A map, its coastline, heights, and an image that says it lies somewhere else."""
    folder = tmp_path_factory.mktemp("world")
    land, ground = world()
    grid = from_origin(400000 - SPARE * 10, 1700000 + SPARE * 10, 10, 10)
    # Without any noise even the faintest edge counts, which no real map has.
    photo = ground / 16 + np.random.default_rng(2).normal(0, 2, ground.shape)
    colours = np.repeat(photo[None].clip(1, 255).astype("uint8"), 3, axis=0)
    about = {"driver": "GTiff", "crs": CRS, "transform": grid, "height": len(land),
             "width": len(land), "tiled": True, "compress": "deflate"}  # fmt: skip
    with rasterio.open(folder / "map.tif", "w", count=3, dtype="uint8", **about) as file:
        file.write(colours)
        file.build_overviews([4, 16], Resampling.average)
    with rasterio.open(folder / "wrong.tif", "w", count=3, dtype="uint8", **about) as file:
        file.write(np.repeat((world(8)[1][None] / 16).astype("uint8"), 3, axis=0))
    with rasterio.open(folder / "heights.tif", "w", count=1, dtype="float32", **about) as file:
        file.write(np.where(land, 300, 0).astype("float32"), 1)

    block = np.zeros((3600, 3600), "uint8")
    there = from_origin(48, 18, 3 / 3600, 3 / 3600)
    reproject(land.astype("uint8"), block, src_transform=grid, src_crs=CRS, dst_transform=there,
              dst_crs="EPSG:4326", resampling=Resampling.nearest)  # fmt: skip
    (folder / "land").mkdir()
    (folder / "land" / "blocks.json").write_text('["N15E048"]')
    with rasterio.open(
        folder / "land" / "N15E048.tif", "w", driver="GTiff", width=3600, height=3600, count=1,
        dtype="uint8", crs="EPSG:4326", transform=there, compress="deflate",
    ) as file:  # fmt: skip
        file.write(block, 1)

    image = large_sentinel2(folder / "images", 21)
    row, column = SPARE - NORTH // 10, SPARE + EAST // 10
    seen = ground[row : row + SIDE, column : column + SIDE].copy()
    seen += np.random.default_rng(1).normal(0, 60, seen.shape)
    for x, y in TARGETS:
        seen[y, x] = 10000
    path = next(image.rglob("*_B04.jp2"))
    save(path, seen, 10, tiled=True, compress="deflate")
    return SimpleNamespace(folder=folder, image=image, land=folder / "land", grid=grid)


def measure(tmp_path, place, map_name="map.tif", **more):
    order = {
        "product": str(place.image), "land": str(place.land), "target_m": 30,
        "map": {"files": [str(place.folder / map_name)]},
    } | more  # fmt: skip
    (tmp_path / "order.json").write_text(json.dumps(order))
    register.plan(tmp_path)
    return register.fit(tmp_path)


def test_the_shift_is_found_and_checked(tmp_path, place):
    found = measure(tmp_path, place)
    assert found.good and math.hypot(found.east_m - EAST, found.north_m - NORTH) < 2
    assert found.before_m == pytest.approx(math.hypot(EAST, NORTH), abs=6)
    assert found.check_m < 5 and found.places >= 5
    about = json.loads((tmp_path / "result.json").read_text())
    assert about["pictures"] == 3 and not about["heights"]
    assert (tmp_path / "before-0.webp").stat().st_size and (tmp_path / "after-2.webp").is_file()


def test_a_map_of_another_place_moves_nothing(tmp_path, place):
    found = measure(tmp_path, place, "wrong.tif")
    assert not found.good and found.note.startswith("The image does not fit the map")
    assert (found.east_m, found.north_m, found.check_m) == (0, 0, None)


def test_heights_are_only_read_from_files_with_heights(place):
    spot = register.Place(405000, 1695000, True)
    path = str(place.folder / "heights.tif")
    found = register.Pieces({"files": [str(place.folder / "map.tif"), path]}, CRS, 1)
    assert set(np.unique(found.at(spot))) >= {0, 300} and found.found
    picture = register.Pieces({"files": [str(place.folder / "map.tif")]}, CRS, 1)
    assert np.isnan(picture.at(spot)).all() and not picture.found


@pytest.mark.parametrize(("direction", "east"), [("DESCENDING", 1), ("ASCENDING", -1)])
def test_high_ground_leans_towards_the_satellite(tmp_path, direction, east):
    """Sentinel-1 looks to the right: from the east on its way south, else from the west."""
    root = make_sentinel1(tmp_path / f"{S1}.SAFE", "2024-12-20T14:51:00", direction)
    for path in (root / "measurement").glob("*.tiff"):
        with rasterio.open(path) as file:
            points, pixels = file.gcps[0], file.read(1)
        if direction == "DESCENDING":  # the first column lies on the side of the satellite
            middle = 2 * 50.0093
            for point in points:
                point.x = middle - point.x
        save(path, pixels, 10, transform=None, crs="EPSG:4326", gcps=points)
    product = recognise(root)
    with register._open(product) as scene:
        lean = register.Lean(product, scene)
        x, y = scene.to_degrees.transform(50.009, 14.99, direction="INVERSE")
        across, along = lean.at(x, y)
    assert across * east > 1 and abs(along) < abs(across) / 2
    # The ground is moved by one over the tangent of 30 to 46 degrees.
    assert 0.95 < math.hypot(across, along) < 1.75


# ---- the whole way, through the service ----


@pytest.fixture
def server(place):
    server = MapServer([place.folder / "map.tif"], [place.folder / "heights.tif"], "map:secret")
    server.grid = {"left": 399000.0, "top": 1701000.0, "pixels": (40.0, 10.0)}
    yield server
    server.close()


@pytest.fixture
def bench(tmp_path, place):
    area = tmp_path / "area"
    shutil.copytree(place.land, area / "land")
    bench = Bench(tmp_path / "library")
    yield bench
    bench.service.close()


def added(bench, server, path="/wms", layer="photo", purpose="map", name="Map"):
    return bench.service.sources.add(
        SourceAdd(
            purpose=purpose, address=server.address + path, user="map", password="secret",
            layer=layer, name=name,
        )
    )  # fmt: skip


def finished(bench):
    return wait(
        lambda: (r := bench.image().registration) and r.state in ("done", "failed") and r, 120
    )


SERVICES = [
    ("/wms?service=WMS&request=GetCapabilities", "photo"),
    ("/wms", "degrees"),
    ("/wmts", "photo"),
    ("/tiles/{z}/{x}/{y}.jpg", ""),
    ("/arcgis/rest/services/Map/MapServer", ""),
]


@pytest.mark.parametrize(("path", "layer"), SERVICES)
def test_each_kind_of_service_gives_the_map_at_its_place(place, server, tmp_path, path, layer):
    """Every kind of question is put together by its own code, and each can be a little off."""
    service = Service(tmp_path)
    source = added(SimpleNamespace(service=service), server, path, layer)
    assert source.local and source.problem is None and "secret" not in source.model_dump_json()
    one = service.sources.find(source.id)
    spot = register.Place(405000, 1695000, True)
    box = transform_bounds(CRS, "EPSG:4326", *spot.bounds())
    found = []
    for number, piece in enumerate(pieces_of(one, box, 10)):
        if content := service.sources.fetch(one, piece):
            file = tmp_path / f"{number}.bin"
            file.write_bytes(content)
            found.append({k: v for k, v in vars(piece).items() if k != "url"} | {"path": str(file)})
    seen = register.Pieces({"pieces": found}, CRS, 3).at(spot)
    right = register.Pieces({"files": [str(place.folder / "map.tif")]}, CRS, 3)
    assert not np.isnan(seen).any()
    shift = register.peak(
        register.scores(
            register.edges(seen.mean(axis=0), 1.0),
            register.edges(right.at(spot, register.REACH).mean(axis=0), 1.0),
            torch.ones(register.SIDE, register.SIDE),
        )
    )
    assert math.hypot(*shift) < 1.5, "metres"


class Service:
    """Only the list of services."""

    def __init__(self, folder):
        photos = SimpleNamespace(all=lambda: [], picture=lambda n: None)
        self.internet = Internet(folder)
        self.sources = Sources(folder, self.internet, photos)


def test_heights_come_from_their_services(tmp_path, server):
    service = Service(tmp_path)
    box = (50.0, 15.2, 50.02, 15.22)
    for path, layer in (
        ("/wcs", "dem"),
        ("/arcgis/rest/services/Dem/ImageServer", ""),
    ):
        source = added(SimpleNamespace(service=service), server, path, layer, "heights", path)
        one = service.sources.find(source.id, "heights")
        [piece] = pieces_of(one, box, 30)
        content = service.sources.fetch(one, piece)
        assert content[:4] in (b"II*\0", b"MM\0*")
    one = service.sources.find("copernicus")
    [piece] = pieces_of(one, box, 30)
    assert piece.url == (
        f"{COPERNICUS}/Copernicus_DSM_COG_30_N15_00_E050_00_DEM/"
        "Copernicus_DSM_COG_30_N15_00_E050_00_DEM.tif"
    )


@pytest.mark.parametrize(
    ("ending", "layer"),
    [("wms", "photo"), ("wmts", "photo"), ("tiles/{z}/{x}/{y}.jpg", "")],
)
def test_the_user_and_the_password_can_be_part_of_the_address(tmp_path, server, ending, layer):
    service = Service(tmp_path)
    where = f"/{{user}}/{{password}}/{ending}"
    source = added(SimpleNamespace(service=service), server, where, layer)
    assert service.sources.check(source.id).picture
    assert server.asked[-1].startswith("/map/secret/")
    [file] = [f for f in tmp_path.iterdir() if f.name.startswith("sources")]
    assert "secret" not in file.read_text() + source.model_dump_json()


def test_a_password_in_the_address_is_written_as_an_address_needs_it():
    one = Kept("1", "map", "wms", "", "https://a.example/{user}/{password}/wms", False)
    one = replace(one, user="a b", password=seal("p/?#é"))
    url = "https://a.example/a%20b/p%2F%3F%23%C3%A9/wms"
    assert map_addresses.signed(one.address, one) == url
    assert map_addresses.unsigned(url + "?x=1", one) == one.address + "?x=1"
    assert map_addresses.signed("https://a.example/?k=%7Bpassword%7D", one).endswith(
        "k=p%2F%3F%23%C3%A9"
    )


def test_a_map_in_tiny_pieces_is_refused(bench, place, server, monkeypatch):
    monkeypatch.setattr(registration, "MOST_PIECES", 20)
    [image] = bench.add(place.image)
    source = added(bench, server, "/wmts")
    bench.service.registrations.start(image, RegistrationOptions(reference=source.id))
    found = finished(bench)
    assert found.state == "failed" and "too many small pieces" in found.note


def look(address, **more):
    return SourceLook(purpose="map", address=address, **more)


def test_what_a_service_may_not_be(tmp_path, server, monkeypatch):
    listed = Service(tmp_path).sources
    for address, words in (
        ("https://maps.example/wms", "switched off in Settings"),
        ("ftp://127.0.0.1/wms", "not an address of a map service"),
        ("https://me:secret@127.0.0.1/wms", "their own fields"),
        (f"{server.address}/tiles/{{z}}/1.jpg", "curly brackets"),
        (f"{server.address}/wms", "refused the question"),  # without the password
        ("http://169.254.169.254/wms", "switched off in Settings"),  # no service of a cloud
    ):
        with pytest.raises(JobProblem, match=words):
            listed.look(look(address))
    listed.internet.switch(True)
    with pytest.raises(JobProblem, match="https"):
        listed.look(look("http://1.1.1.1/wms"))


def test_a_service_cannot_lead_elsewhere(tmp_path, server):
    """Its answer may name another server. On the own network that one is never asked."""
    service = Service(tmp_path)
    saved = f"{server.address}/wms"
    with pytest.raises(JobProblem, match="not safe"):
        service.internet.source("http://127.0.0.1:1/wms", saved, True, {})
    with pytest.raises(JobProblem, match="not safe"):
        service.internet.source("file:///etc/passwd", saved, True, {})
    with pytest.raises(JobProblem, match="switched off"):
        service.internet.source("https://maps.example/", saved, False, {})


def test_the_list_is_kept_for_this_user_only(tmp_path, server):
    service = Service(tmp_path)
    source = added(SimpleNamespace(service=service), server)
    [file] = [f for f in tmp_path.iterdir() if f.name.startswith("sources")]
    assert "secret" not in file.read_text()
    if os.name != "nt":  # Windows has no such modes, and there the password is sealed
        assert file.stat().st_mode & 0o077 == 0
    again = Service(tmp_path).sources
    assert again.shown(source.id) == source
    again.remove(source.id)
    assert Service(tmp_path).sources.shown(source.id) is None


def middle(image):
    ring = image.footprint["coordinates"][0][:4]
    return np.mean(ring, axis=0)


def metres(one, other):
    east, north = (np.array(one) - other) * 111_320
    return east * math.cos(math.radians(15.3)), north


def test_an_image_gets_its_place_and_its_targets_follow(bench, place, server):
    [image] = bench.add(place.image)
    was = middle(bench.image())
    chosen = RegistrationOptions(reference=added(bench, server).id)
    service = bench.service
    service.registrations.start_all([image], chosen, JobRequest(image_ids=[image]))
    with pytest.raises(JobProblem):
        service.jobs.add(JobRequest(image_ids=[image]))  # not before it has its place

    found = finished(bench)
    assert (found.state, found.note, found.applied) == ("done", None, True)
    assert found.moved_m == pytest.approx(math.hypot(EAST, NORTH), abs=2)
    assert found.bearing_deg == pytest.approx(math.degrees(math.atan2(EAST, NORTH)), abs=2)
    assert metres(middle(bench.image()), was) == pytest.approx((EAST, NORTH), abs=3)
    assert service.registrations.picture(image, 0, "after").is_file()

    job = wait(lambda: service.jobs.jobs())[0]
    bench.until(job.id, "done")
    right = [
        rasterio.warp.transform(
            CRS, "EPSG:4326", [400005 + x * 10 + EAST], [1699995 - y * 10 + NORTH]
        )
        for x, y in TARGETS
    ]
    rows = bench.shapes()
    assert rows, "those on the land are left out"
    for row in rows:
        here = row["LON"], row["LAT"]
        assert min(np.hypot(*metres(here, (x[0], y[0]))) for x, y in right) < 12


def test_it_can_be_taken_back(bench, place, server):
    [image] = bench.add(place.image)
    was = bench.image().footprint
    service = bench.service
    service.registrations.start(image, RegistrationOptions(reference=added(bench, server).id))
    assert finished(bench).applied and bench.image().footprint != was
    service.registrations.undo(image)
    now = bench.image()
    assert now.registration is None
    assert np.allclose(middle(now), np.mean(was["coordinates"][0][:4], axis=0), atol=1e-6)


def test_what_cannot_be_registered_says_why(bench, place, server):
    [image] = bench.add(place.image)
    start = bench.service.registrations.start
    with pytest.raises(JobProblem, match="not in the list"):
        start(image, RegistrationOptions(reference="gone"))
    with pytest.raises(JobProblem):
        start(image, RegistrationOptions(reference="sentinel2"))  # the internet is off
    server.maps = []  # black everywhere
    start(image, RegistrationOptions(reference=added(bench, server).id))
    found = finished(bench)
    assert found.state == "failed" and not found.applied and "too few places" in found.note


def test_a_workflow_registers_before_it_searches(bench, place, server, tmp_path, monkeypatch):
    monkeypatch.setattr(workflow_sources, "SETTLE_S", 0)
    monkeypatch.setattr(workflows, "TURN_S", 0.05)
    options = {"reference": added(bench, server).id, "heights": None, "target_m": 30}
    flow = bench.service.workflows
    plan = WorkflowPlan(
        mode="folder", source="folder", folder=str(place.image.parent), existing=True,
        georegister=True, georegister_options=options,
    )  # fmt: skip
    number = flow.add(WorkflowRequest(group=GroupChoice(name="Port"), plan=plan)).id
    wait(lambda: [i.state for i in flow.items(number)] == ["done"], 120)
    assert bench.image().registration.applied and bench.image().targets > 0
