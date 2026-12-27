"""The worker's saved progress. Forced ends lose nothing and change nothing (JOB-5, JOB-8)."""

import json
import random
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
import rasterio
from visint_service.processes import WORKER
from visint_worker.area import inside, touches
from visint_worker.job import ORDER, PAUSED, RESULT, TILES, Order, Progress
from visint_worker.land import LandMap, block_name

from .conftest import PLUGINS, TARGETS


def begin(folder: Path, *more: str) -> subprocess.Popen:
    return subprocess.Popen(
        [*WORKER, "job", str(folder), *more],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )


def finish(folder: Path, *more: str) -> dict:
    worker = begin(folder, *more)
    worker.stdout.read()
    assert worker.wait() == 0
    return json.loads((folder / RESULT).read_text())


def order(folder: Path, product: Path, plugin: str = "bright-test", **more) -> Path:
    Order(product=str(product), plugin=str(PLUGINS / plugin), **more).write(folder)
    return folder


def places(result: dict) -> set[tuple[float, float]]:
    return {(target["column"] - 0.5, target["row"] - 0.5) for target in result["targets"]}


def test_twenty_forced_ends_change_nothing(tmp_path, large_image):
    right = finish(order(tmp_path / "whole", large_image))
    assert places(right) == set(TARGETS)
    folder = order(tmp_path / "broken", large_image)
    rng = random.Random(7)
    finished = 0
    for _ in range(20):
        worker = begin(folder)
        seen = finished
        for _ in range(rng.randint(1, 5)):
            line = worker.stdout.readline()
            if not line:
                break
            seen = json.loads(line).get("done", seen)
        worker.kill()
        worker.stdout.read()
        worker.wait()
        now = Progress(folder).done if (folder / TILES).exists() else 0
        assert now >= seen >= finished  # nothing that was reported as done is ever lost
        finished = now
        if rng.random() < 0.3 and (folder / TILES).exists():
            with (folder / TILES).open("ab") as file:
                file.write(b'{"tiles": 2, "skip')  # a line cut short by a power cut
    assert finish(folder) == right


def test_pause_and_a_closed_input_both_save_and_end(tmp_path, large_image):
    folder = order(tmp_path / "job", large_image)
    for how in ("pause", "gone"):
        worker = begin(folder)
        before = Progress(folder).done if (folder / TILES).exists() else 0
        while json.loads(worker.stdout.readline()).get("done", 0) <= before:
            pass
        if how == "pause":
            worker.stdin.write("pause\n")
        worker.stdin.close()
        worker.stdout.read()
        assert worker.wait(timeout=10) == PAUSED
        assert before < Progress(folder).done < 36
    early = finish(folder, "--finish-early")
    assert not early["complete"]
    assert places(early) < set(TARGETS)


def test_a_changed_detector_does_not_continue_an_old_job(tmp_path, large_image):
    folder = order(tmp_path / "job", large_image)
    about = {"detector": "bright-test", "version": "older", "tiles": 36, "group": 2}
    (folder / TILES).write_text(json.dumps(about) + "\n")
    worker = begin(folder)
    said = worker.stdout.read()
    assert worker.wait() == 1
    assert "start it again" in json.loads(said.splitlines()[-1])["problem"]


def test_only_the_drawn_area_is_searched(tmp_path, large_image):
    # The image begins at 50.07 E, 15.38 N and is about 0.22 degrees wide.
    west, north = 50.05, 15.40
    ring = [(west, north), (west + 0.08, north), (west + 0.08, north - 0.15), (west, north - 0.15)]
    result = finish(order(tmp_path / "job", large_image, area=ring))
    assert places(result) == {(100, 100), (470, 900)}
    assert result["tiles"] < 36


def make_land(folder: Path, name: str, pixels: np.ndarray) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    options = {"driver": "GTiff", "count": 1, "dtype": "uint8"}
    with rasterio.open(
        folder / f"{name}.tif", "w", height=len(pixels), width=len(pixels), **options
    ) as file:
        file.write(pixels, 1)


@pytest.fixture
def land(tmp_path) -> Path:
    """Land west of 49.5 E in one block; the block to the north is open sea."""
    folder = tmp_path / "area" / "land"
    pixels = np.zeros((3000, 3000), "uint8")  # 111 m pixels
    pixels[:, :1500] = 1
    make_land(folder, "N12E048", pixels)
    (folder / "blocks.json").write_text(json.dumps(["N12E048", "N15E048"]))
    return folder


def test_land(land):
    places = LandMap(land)
    assert places.describe(49.0, 13) == "land"
    assert places.describe(49.505, 13) == "near_shore"
    assert places.describe(49.6, 13) == "sea"
    assert places.describe(49.2, 16) == "sea"
    assert places.describe(52, 13) == "unknown"
    assert places.only_land(48.2, 12.2, 49.4, 14.9)
    assert not places.only_land(48.2, 12.2, 49.6, 14.9)
    assert not places.only_land(47.0, 12.2, 49.4, 14.9)
    places.close()


def test_block_names():
    assert block_name(50.1, 15.2) == "N15E048"
    assert block_name(-79.9, 9.1) == "N09W081"
    assert block_name(-0.1, -0.1) == "S03W003"


def test_tiles_with_only_land_are_skipped(tmp_path, land, large_image):
    make_land(land, "N15E048", np.ones((3000, 3000), "uint8"))
    (land / "blocks.json").write_text(json.dumps(["N15E048"]))
    result = finish(order(tmp_path / "job", large_image, land=str(land)))
    assert result["tiles"] == 0 and result["targets"] == [] and result["complete"]


def test_shapes():
    ring = [(0, 0), (10, 0), (10, 10), (5, 5), (0, 10)]
    assert inside(5, 4, ring) and not inside(5, 6, ring)
    assert touches(4, 4, 6, 20, ring)
    assert touches(-5, 1, 15, 2, ring)  # crosses it from side to side
    assert touches(2, 1, 3, 2, ring)
    assert not touches(4.5, 7, 5.5, 9, ring)
    assert not touches(20, 1, 30, 10, ring)


def test_the_order_survives_a_round_trip(tmp_path):
    first = Order("a", "m", area=[(1.0, 2.0)], cutoff=0.5)
    first.write(tmp_path)
    again = Order.read(tmp_path)
    assert again.cutoff == 0.5 and [tuple(p) for p in again.area] == [(1.0, 2.0)]
    assert not (tmp_path / f"{ORDER}.new").exists()
