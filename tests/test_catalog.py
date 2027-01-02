"""The catalog of the operator's image folders, with real workers."""

import json
import os
import shutil
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pytest
import rasterio
from visint_contracts.api import CatalogImport, CatalogSearch
from visint_service import catalog as module
from visint_service.app import Service, create_app
from visint_service.catalog import Catalog
from visint_service.jobs import JobProblem
from visint_service.processes import inspect
from visint_service.store import StoreError

from .conftest import L9, PLUGINS, S1, S2, make_sentinel1, save
from .test_queue import wait

# Round the made-up images of conftest.py, and far away from them.
HERE = {"type": "Polygon", "coordinates": [[[50, 15], [51, 15], [50, 16], [50, 15]]]}
AWAY = {"type": "Polygon", "coordinates": [[[10, 50], [11, 50], [11, 51], [10, 50]]]}


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(module, "SETTLE_S", 0)
    monkeypatch.setattr(module, "SPARE", 0)


@pytest.fixture
def images(tmp_path):
    folder = tmp_path / "images"
    folder.mkdir()
    return folder


@pytest.fixture
def catalog(tmp_path):
    catalog = Catalog(tmp_path / "app" / "catalog")
    catalog.start()
    yield catalog
    catalog.close()


def looked(catalog):
    """Waits for the end of the look that was asked for."""
    wait(lambda: 0 not in catalog._due.values() and not catalog._progress)
    return catalog.folders()[0]


def add(catalog, folder, home=False):
    catalog.add_folder(folder, home)
    return looked(catalog)


def again(catalog):
    catalog.look(catalog.folders()[0].id)
    return looked(catalog)


def find(catalog, **wanted):
    return catalog.find(CatalogSearch(**wanted), lambda row: False)


def names(catalog, **wanted):
    return [one.name for one in find(catalog, **wanted).entries]


def test_a_folder_is_read_into_the_catalog(catalog, images, sentinel1, sentinel2, landsat):
    for product in (sentinel1, sentinel2, landsat):
        shutil.move(product, images / "2024" / product.name)
    save(images / "chart.tif", np.zeros((40, 40)), 10)
    (images / "flight.mp4").write_bytes(b"x")
    (images / "broken.zip").write_bytes(b"PK")
    (images / "notes.txt").write_text("x")
    before = sorted((p, p.stat().st_mtime_ns) for p in images.rglob("*"))

    folder = add(catalog, images)
    assert (folder.images, folder.others, folder.unusable) == (3, 2, 1)
    assert folder.looked_utc and folder.problem is None and not folder.looking
    assert names(catalog) == [S2, S1, L9]
    first = find(catalog).entries[0]
    assert first.satellite == "S2" and first.time_utc.isoformat().startswith("2024-12-21T07:02")
    assert Path(first.path) == images / "2024" / f"{S2}.SAFE"
    others = {one.name: one.footprint for one in find(catalog, show="others").entries}
    assert others["flight.mp4"] is None and others["chart.tif"]["type"] == "Polygon"
    [broken] = find(catalog, show="unusable").entries
    assert broken.name == "broken.zip" and "not a product" in broken.problem
    assert before == sorted((p, p.stat().st_mtime_ns) for p in images.rglob("*"))


def test_the_screen_searches(catalog, images, sentinel1, sentinel2, landsat):
    for product in (sentinel1, sentinel2, landsat):
        shutil.move(product, images / product.name)
    add(catalog, images)
    with catalog.store.transaction() as db:
        db.execute("UPDATE entry SET cloud = 60 WHERE satellite = 'L9'")
    assert names(catalog, satellites=["S1"]) == [S1]
    assert names(catalog, start="2024-12-20", end="2024-12-20") == [S1]
    assert names(catalog, most_cloud=50) == [S2, S1], "radar and unknown cloud always fit"
    assert names(catalog, words="t39pvs s2b") == [S2]
    assert names(catalog, words="%") == [] and names(catalog, words="images") == [S2, S1, L9]
    assert names(catalog, area=AWAY) == []
    found = find(catalog, area=HERE)
    assert found.total == len(found.entries) > 0
    assert all(0 <= one.covered <= 1 for one in found.entries)
    with pytest.raises(JobProblem):
        find(catalog, start="2024-12-21", end="2024-12-20")


def test_workflows_search_it(catalog, images, sentinel1, sentinel2):
    assert "no folder" in catalog.problem()
    shutil.move(sentinel2, images / sentinel2.name)
    add(catalog, images)
    assert catalog.problem() is None
    began = datetime.now(UTC)
    [first] = catalog.search(None, ["S1", "S2"], None, None)
    assert (first.satellite, first.covered, first.name) == ("S2", 1, S2)
    assert catalog.fetch(first.id) == images / sentinel2.name
    assert catalog.search(HERE, ["S1"], None, None) == [] == catalog.search(None, [], None, None)
    assert catalog.search(AWAY, ["S2"], None, None) == []
    assert catalog.search(None, ["S2"], first.time_utc + timedelta(seconds=1), None) == []
    assert catalog.search(None, ["S2"], None, first.time_utc - timedelta(seconds=1)) == []

    with catalog.store.transaction() as db:  # as if it had been there for an hour
        db.execute("UPDATE entry SET added_utc = ?", (module._text(began - timedelta(hours=1)),))
    shutil.move(sentinel1, images / sentinel1.name)
    again(catalog)
    both = ["S1", "S2"]
    assert [i.name for i in catalog.search(None, both, None, None, 100, began)] == [S1]
    assert [i.name for i in catalog.search(None, both, None, None)] == [S1, S2], "the oldest first"
    (images / sentinel2.name / "more.txt").write_text("x")
    with pytest.raises(JobProblem, match="changed since"):
        catalog.fetch(first.id)
    looked(catalog)
    assert catalog.fetch(first.id)
    shutil.rmtree(images / sentinel2.name)
    with pytest.raises(JobProblem, match="not in"):
        catalog.fetch(first.id)
    with pytest.raises(JobProblem, match="no longer"):
        catalog.fetch("unknown")


def test_files_go_and_come_back(catalog, images, tmp_path, sentinel2):
    place = images / sentinel2.name
    shutil.copytree(sentinel2, place)
    add(catalog, images)
    [entry] = find(catalog).entries
    shutil.move(place, tmp_path / "aside")
    assert again(catalog).images == 0 and names(catalog) == []
    shutil.move(tmp_path / "aside", place)
    assert again(catalog).images == 1
    assert find(catalog).entries[0].id == entry.id, "it is the same image as before"

    os.rename(images, tmp_path / "unplugged")
    folder = again(catalog)
    assert "cannot be reached" in folder.problem and folder.images == 1, "nothing is forgotten"
    os.rename(tmp_path / "unplugged", images)
    assert again(catalog).problem is None


def test_a_repaired_image_counts_as_new(catalog, images, sentinel2):
    band = next(sentinel2.rglob("*B02.jp2"))
    band.rename(aside := band.with_name("aside"))
    shutil.move(sentinel2, place := images / sentinel2.name)
    assert add(catalog, images).unusable == 1
    with catalog.store.transaction() as db:
        db.execute("UPDATE entry SET added_utc = '2020-01-01T00:00:00Z'")
    aside = place / aside.relative_to(sentinel2)
    aside.rename(aside.with_name(band.name))
    assert again(catalog).images == 1
    assert catalog.search(None, ["S2"], None, None, 100, datetime(2021, 1, 1))


def test_an_unfinished_copy_waits(catalog, images, sentinel2, monkeypatch):
    sizes = iter(range(3))
    monkeypatch.setattr(module, "signature", lambda path: f"1 {next(sizes, 2)} 0")
    monkeypatch.setattr(module, "SETTLE_S", 0.05)
    shutil.move(sentinel2, images / sentinel2.name)
    add(catalog, images)
    wait(lambda: names(catalog) == [S2])
    assert next(sizes, None) is None


def test_two_copies_are_listed_once(catalog, images, sentinel2):
    for place in ("a", "b"):
        shutil.copytree(sentinel2, images / place / sentinel2.name)
    assert add(catalog, images).images == 2
    assert names(catalog) == [S2] and len(catalog.search(None, ["S2"], None, None)) == 1
    shutil.rmtree(images / "a")
    again(catalog)
    assert names(catalog) == [S2]


def test_folders_that_cannot_be_used_are_refused(catalog, images, tmp_path, sentinel2):
    (images / "inside").mkdir()
    add(catalog, images)
    for path, why in (
        (images, "already"),
        (images / "inside", "one another"),
        (tmp_path, "one another"),
        (sentinel2, "one image"),
        (tmp_path / "missing", "cannot be reached"),
    ):
        with pytest.raises(JobProblem, match=why):
            catalog.add_folder(path, False)
    with pytest.raises(JobProblem, match="own files"):
        catalog.add_folder(tmp_path / "app" / "catalog", False, tmp_path / "app")
    for call in (catalog.look, catalog.set_home):
        with pytest.raises(JobProblem, match="no longer"):
            call("unknown")


def test_a_folder_is_taken_out(catalog, images, sentinel2):
    shutil.move(sentinel2, images / sentinel2.name)
    folder = add(catalog, images, home=True)
    catalog.remove_folder(folder.id)
    assert catalog.folders() == [] and names(catalog) == [] and catalog.home is None
    assert (images / sentinel2.name / "MTD_MSIL1C.xml").is_file()


def test_a_damaged_catalog_begins_again(tmp_path):
    folder = tmp_path / "catalog"
    folder.mkdir()
    (folder / "catalog.db").write_bytes(b"not a database at all" * 100)
    assert Catalog(folder).folders() == []
    assert list(folder.glob("damaged-*.db"))


def test_an_older_catalog_is_kept(catalog, images, sentinel2):
    add(catalog, images)
    place = catalog.store.path.parent
    catalog.close()
    with catalog.store.transaction() as db:
        db.execute("ALTER TABLE folder DROP COLUMN first_utc")
        db.execute("PRAGMA user_version = 1")
    with Catalog(place).store.transaction() as db:
        [(first, last)] = db.execute("SELECT first_utc, looked_utc FROM folder").fetchall()
    assert first == last is not None


def test_a_newer_catalog_is_left_alone(tmp_path):
    with Catalog(tmp_path).store.transaction() as db:
        db.execute("PRAGMA user_version = 99")
    with pytest.raises(StoreError, match="newer"):
        Catalog(tmp_path)


def test_outlines_across_the_date_line():
    def box(west, east):
        ring = [[west, 0], [east, 0], [east, 2], [west, 2], [west, 0]]
        return {"type": "Polygon", "coordinates": [ring]}

    image = box(179, -179)
    assert module.Polygon(module._corners(image, "product")).bounds == (179, 0, 181, 2)
    for west, east, share in ((-180, -179, 1), (179, 180, 1), (0, 2, None), (180, 181, 1),
                              (178, 182, 0.5), (539, 541, 1)):  # fmt: skip
        ring = module._home_world(module.Polygon(box(west, east)["coordinates"][0]))
        assert module._covered(ring, [(image, "product")]) == [share], (west, east)
    ring = module.Polygon(box(178, 186)["coordinates"][0])
    beyond = (box(-177, -175), "product")
    assert module._covered(ring, [beyond]) == [0.25], "the map shows it at 183"
    world = (box(-180, 180), "picture")
    assert module._covered(module.Polygon(box(10, 12)["coordinates"][0]), [world]) == [1]


# ---- when something goes wrong ----


def test_damage_deep_in_the_file_is_noticed(tmp_path):
    first = Catalog(tmp_path)
    first.add_folder(tmp_path.parent, False)
    with module.closing(first.store._open()) as db:
        db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    content = (tmp_path / "catalog.db").read_bytes()
    (tmp_path / "catalog.db").write_bytes(content[:4096] + b"x" * (len(content) - 4096))
    assert Catalog(tmp_path).folders() == [] and list(tmp_path.glob("damaged-*.db"))


def test_the_catalog_goes_on_after_a_full_disk(catalog, images, sentinel2, monkeypatch):
    monkeypatch.setattr(module, "AFTER_TROUBLE_S", 0)
    real, left = catalog._look_once, [1, 1]

    def troubled(row):
        if left:
            left.pop()
            raise module.sqlite3.OperationalError("database or disk is full")
        real(row)

    monkeypatch.setattr(catalog, "_look_once", troubled)
    shutil.move(sentinel2, images / sentinel2.name)
    catalog.add_folder(images, False)
    wait(lambda: names(catalog) == [S2])


def test_a_read_does_not_wait_for_a_write(catalog, images):
    catalog.add_folder(images, True)
    looked(catalog)
    with catalog.store.transaction():
        assert catalog.home == str(images) and names(catalog) == []


def test_an_import_during_a_look_stays_listed(catalog, images, sentinel2, monkeypatch):
    add(catalog, images, home=True)
    real = module.products_in

    def listing(folder, closed):
        before = real(folder, closed)
        monkeypatch.setattr(module, "products_in", real)
        [found] = inspect([sentinel2])
        catalog.keep(found, False)
        return before

    monkeypatch.setattr(module, "products_in", listing)
    again(catalog)
    assert names(catalog) == [S2]


def test_a_file_replaced_while_it_is_read_waits(catalog, images, sentinel2, monkeypatch):
    shutil.move(sentinel2, place := images / sentinel2.name)
    real, seen = catalog._ask, []

    def ask(ready):
        answers = real(ready)
        if ready and not seen:
            (place / "new.bin").write_bytes(b"another image")
        seen.append(len(ready))
        return answers

    monkeypatch.setattr(catalog, "_ask", ask)
    add(catalog, images)
    wait(lambda: names(catalog) == [S2])
    assert len([n for n in seen if n]) == 2, "it is read a second time"


def test_another_copy_serves_if_one_is_away(catalog, images, tmp_path, sentinel2):
    for name in ("first", "second"):
        shutil.copytree(sentinel2, images / name / sentinel2.name)
    add(catalog, images)
    assert names(catalog, words="first") == names(catalog, words="second") == [S2]
    [entry] = find(catalog).entries
    shutil.rmtree(Path(entry.path))
    assert catalog.fetch(entry.id).is_dir()


# ---- imported images ----


@pytest.fixture
def service(tmp_path):
    shutil.copytree(PLUGINS / "bright-test", tmp_path / "plugins" / "bright-test")
    service = Service(
        tmp_path / "app" / "libraries" / "x",
        tmp_path / "plugins",
        tmp_path / "area",
        pictures=False,
        catalog=tmp_path / "app" / "catalog",
    )
    service.start()
    yield service
    service.close()


def test_an_imported_image_is_saved_and_listed(service, images, sentinel2):
    catalog, library = service.catalog, service.library
    add(catalog, images, home=True)
    [answer] = library.add([sentinel2], copy=True)
    saved = images / "Sentinel-2" / "2024-12" / sentinel2.name
    assert answer.problem is None and library.path(answer.image.id) == saved
    assert sentinel2.exists() and not answer.image.in_library, "one copy is enough"
    assert not list(library.images_folder.iterdir()) and not list(images.glob(".*"))
    found = catalog.find(CatalogSearch(), library.known())
    assert [(one.name, one.in_library) for one in found.entries] == [(S2, True)]

    [answer] = library.add([sentinel2], copy=False)
    assert answer.already_added and len(list(saved.parent.iterdir())) == 1
    assert again(catalog).images == 1, "a look finds what was listed already"
    library.remove(answer.image.id)
    assert saved.exists(), "the catalog keeps what leaves the library"


def test_a_catalogued_image_is_not_copied(service, images, tmp_path, sentinel1):
    (home := tmp_path / "home").mkdir()
    shutil.move(sentinel1, place := images / sentinel1.name)
    service.catalog.add_folder(home, True)
    service.catalog.add_folder(images, False)
    looked(service.catalog)
    [entry] = find(service.catalog).entries
    [answer] = service.library.add([service.catalog.fetch(entry.id)], copy=False)
    assert service.library.path(answer.image.id) == place and not list(home.iterdir())


def test_a_download_is_moved_into_the_folder(service, images, sentinel1):
    add(service.catalog, images, home=True)
    [answer] = service.library.take([sentinel1])
    saved = images / "Sentinel-1" / "2024-12" / sentinel1.name
    assert service.library.path(answer.image.id) == saved and not sentinel1.exists()


def test_a_dropped_image_is_saved_too(service, images, sentinel2):
    add(service.catalog, images, home=True)
    for file in sentinel2.rglob("*"):
        if file.is_file():
            name = file.relative_to(sentinel2.parent).as_posix()
            shutil.copy(file, service.library.upload_path("0" * 32, name))
    [answer] = service.library.add_dropped("0" * 32)
    assert answer.problem is None and names(service.catalog) == [S2]
    assert images in service.library.path(answer.image.id).parents


def test_an_image_is_not_added_if_it_cannot_be_saved(service, images, sentinel2, monkeypatch):
    add(service.catalog, images, home=True)
    full = shutil.disk_usage(images)._replace(free=0)
    with monkeypatch.context() as patch:
        patch.setattr(module.shutil, "disk_usage", lambda _: full)
        [answer] = service.library.add([sentinel2], copy=False)
        assert "could not be saved" in answer.problem
    assert service.library.images() == [] and not list(images.iterdir()), "nothing half done"

    real = os.rename

    def breaks(source, target):
        if "Sentinel-2" in str(target):
            raise OSError("the drive went away")
        real(source, target)

    with monkeypatch.context() as patch:
        patch.setattr(module.os, "rename", breaks)
        [answer] = service.library.take([sentinel2])
    assert answer.problem and (sentinel2 / "MTD_MSIL1C.xml").is_file(), "the only copy is kept"
    shutil.rmtree(images)
    assert service.library.add([sentinel2], copy=False)[0].problem
    assert not images.exists(), "an unplugged drive does not become a folder"


def test_another_file_of_the_same_name_stays(service, images, tmp_path, sentinel2):
    add(service.catalog, images, home=True)
    service.library.add([sentinel2], copy=False)
    (tmp_path / "more").mkdir()
    other = make_sentinel1(tmp_path / "more" / f"{S1}.SAFE", "2024-12-20T14:51:00")
    there = images / "Sentinel-1" / "2024-12" / other.name
    there.mkdir(parents=True)
    (there / "mine.txt").write_text("x")
    [answer] = service.library.add([other], copy=False)
    assert service.library.path(answer.image.id).name == f"{S1} (2).SAFE"
    assert (there / "mine.txt").read_text() == "x"


def test_old_unfinished_copies_are_removed(catalog, images):
    old, new = (images / f".incoming-{n * 32}" for n in "ab")
    other = images / ".incoming-mine"
    for folder in (old, new, other):
        folder.mkdir()
    for folder in (old, other):
        os.utime(folder, (0, 0))
    add(catalog, images, home=True)
    assert not old.exists() and new.exists() and other.exists()


def test_without_a_folder_imports_work_as_before(service, sentinel2):
    [answer] = service.library.add([sentinel2], copy=False)
    assert service.library.path(answer.image.id) == sentinel2
    assert json.loads(service.now().model_dump_json())["catalog"] >= 0


def test_files_that_are_gone_are_not_added(service, images, sentinel2):
    add(service.catalog, images, home=True)
    [found] = inspect([sentinel2])
    shutil.rmtree(sentinel2)
    assert "not there any more" in service.library.add_found(found, False).problem
    assert service.library.images() == [] and names(service.catalog) == []


def test_only_the_product_of_an_unpacked_folder_is_saved(service, images, tmp_path, sentinel2):
    add(service.catalog, images, home=True)
    (outer := tmp_path / "downloads" / "extracted").mkdir(parents=True)
    shutil.move(sentinel2, outer / sentinel2.name)
    (outer / "other.bin").write_bytes(b"x" * 100)
    [answer] = service.library.add([tmp_path / "downloads"], copy=False)
    saved = images / "Sentinel-2" / "2024-12" / sentinel2.name
    assert service.library.path(answer.image.id) == saved
    again(service.catalog)
    [entry] = service.catalog.find(CatalogSearch(), service.library.known()).entries
    assert entry.path == str(saved) and entry.in_library


def test_a_download_from_another_disk_is_copied(service, images, sentinel1, monkeypatch):
    add(service.catalog, images, home=True)
    monkeypatch.setattr(module, "_moved", lambda *_: None)
    [answer] = service.library.take([sentinel1])
    assert service.library.path(answer.image.id).is_relative_to(images)


def test_workflows_can_tell_that_the_folder_is_away(catalog, images, tmp_path):
    assert catalog.away() is None, "without a folder nothing has to be saved"
    add(catalog, images, home=True)
    assert catalog.away() is None
    os.rename(images, tmp_path / "unplugged")
    assert "cannot be reached" in catalog.away()


def test_one_missing_image_does_not_stop_the_others(service, images, sentinel1, sentinel2):
    for product in (sentinel1, sentinel2):
        shutil.move(product, images / product.name)
    add(service.catalog, images)
    ids = [one.id for one in find(service.catalog).entries]
    shutil.rmtree(images / sentinel1.name)
    app = create_app(service, "secret", None)
    route = next(r for r in app.routes if getattr(r, "path", "") == "/api/catalog/import")
    answers = route.endpoint(CatalogImport(ids=ids))
    assert sorted(answer.problem is None for answer in answers) == [False, True]
    assert len(service.library.images()) == 1


def test_a_closed_folder_inside_hides_nothing(catalog, images, sentinel2, monkeypatch):
    shutil.copytree(sentinel2, images / "2024" / sentinel2.name)
    add(catalog, images)
    real = os.scandir

    def scandir(place):
        if Path(place).name == "2024":
            raise PermissionError
        return real(place)

    with monkeypatch.context() as patch:
        patch.setattr(os, "scandir", scandir)
        again(catalog)
    assert names(catalog) == [S2]


def test_a_folder_taken_out_during_an_import(service, images, sentinel2, monkeypatch):
    add(service.catalog, images, home=True)
    real = service.catalog._save

    def save(*values):
        target = real(*values)
        service.catalog.remove_folder(service.catalog.folders()[0].id)
        return target

    monkeypatch.setattr(service.catalog, "_save", save)
    [answer] = service.library.add([sentinel2], copy=False)
    assert answer.problem is None and service.library.path(answer.image.id).is_dir()


def test_what_the_app_saved_is_known(service, images, sentinel1, sentinel2):
    shutil.move(sentinel1, images / sentinel1.name)
    add(service.catalog, images, home=True)
    service.library.add([sentinel2], copy=False)
    again(service.catalog)
    assert service.catalog.saved() == {str(images / "Sentinel-2" / "2024-12" / sentinel2.name)}


def test_a_link_in_a_product_brings_nothing_along(service, images, tmp_path, sentinel2):
    add(service.catalog, images, home=True)
    (private := tmp_path / "private").mkdir()
    (private / "plans.txt").write_text("secret")
    if os.name == "nt":  # a junction needs no rights, and is not a symbolic link
        command = ["cmd", "/c", "mklink", "/J", str(sentinel2 / "x"), str(private)]
        subprocess.run(command, check=True, capture_output=True)
    else:
        (sentinel2 / "x").symlink_to(private)
    [answer] = service.library.add([sentinel2], copy=False)
    assert "link" in answer.problem and not list(images.iterdir())


def test_a_link_in_the_place_of_an_image_is_not_followed(catalog, images, tmp_path, sentinel2):
    (images / "inside").mkdir()
    shutil.copytree(sentinel2, images / "inside" / sentinel2.name)
    add(catalog, images)
    [one] = catalog.search(None, ["S2"], None, None)
    assert catalog.fetch(one.id).exists()
    (images / "inside").rename(tmp_path / "elsewhere")
    if os.name == "nt":
        command = ["cmd", "/c", "mklink", "/J", str(images / "inside"), str(tmp_path / "elsewhere")]
        subprocess.run(command, check=True, capture_output=True)
    else:
        (images / "inside").symlink_to(tmp_path / "elsewhere")
    with pytest.raises(JobProblem, match="not in"):
        catalog.fetch(one.id)


def test_an_image_from_nowhere_is_unusable(catalog, images, sentinel2):
    """Its place would stop each search of an area."""
    path = shutil.copytree(sentinel2, images / sentinel2.name)
    for band in path.rglob("*B04*"):
        with rasterio.open(band, "r+") as image:
            image.transform = rasterio.Affine(1e30, 0, 1e30, 0, -1e30, 1e30)
    add(catalog, images)
    [entry] = find(catalog, show="unusable").entries
    assert "no map position" in entry.problem
    assert catalog.search(HERE, ["S2"], None, None) == []


def test_closing_ends_the_workers(tmp_path, images, sentinel2):
    slow = tmp_path / "slow.py"
    slow.write_text("import time; time.sleep(60)")
    catalog = Catalog(tmp_path / "app", worker=(sys.executable, str(slow)))
    catalog.start()
    shutil.move(sentinel2, images / sentinel2.name)
    catalog.add_folder(images, False)
    wait(lambda: catalog.workers._running)
    begun = time.monotonic()
    catalog.close()
    assert time.monotonic() - begun < 5 and not catalog._thread.is_alive()
