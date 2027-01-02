"""Several processes read one radar image as a single one does, and none of them stays behind."""

import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import psutil
import pytest
import torch
from visint_contracts.detector import Satellite
from visint_worker import job
from visint_worker.detect import _groups
from visint_worker.device import DeviceChoice
from visint_worker.products import recognise
from visint_worker.readers import MOST, how_many, more_readers
from visint_worker.scenes import open_scene
from visint_worker.tiling import Tile, plan_tiles

from .conftest import make_sentinel1

BANDS = ("VV", "VH")


class Plain:
    """Refuses every tile in the third column."""

    detector = SimpleNamespace(earlier_image=True)

    def worth(self, pixels):
        return pixels[0, 0, 0] % 3 != 0


@pytest.fixture
def pair(tmp_path):
    return [
        str(make_sentinel1(tmp_path / name, day))
        for name, day in (("now", "20241223T021549"), ("before", "20241105T021552"))
    ]


@pytest.mark.parametrize("sea_level", [True, False])
def test_a_reader_places_an_image_as_the_search_does(pair, sea_level):
    product = recognise(Path(pair[0]), sea_level)
    with (
        open_scene(product, bands=BANDS) as scene,
        open_scene(recognise(Path(pair[0]), not sea_level), bands=BANDS) as other,
        more_readers(pair[0], None, BANDS, 1, sea_level) as [helper],
    ):
        tile = plan_tiles(scene.width, scene.height, 64, 8)[5]
        pixels = scene.look(tile)
        assert np.array_equal(pixels, helper.look(tile))
        assert not np.array_equal(pixels, other.look(tile))


@pytest.mark.parametrize("with_earlier", [True, False])
def test_more_readers_give_the_same_tiles_in_the_same_order(pair, with_earlier):
    now, before = pair[0], pair[1] if with_earlier else None
    products = [recognise(Path(path)) if path else None for path in (now, before)]
    with open_scene(*products, BANDS) as scene, more_readers(now, before, BANDS, 2) as helpers:
        tiles = plan_tiles(scene.width, scene.height, 32, 8)
        assert len(tiles) > 40
        alone = list(_groups([scene], Plain(), tiles, 4))
        together = list(_groups([scene, *helpers], Plain(), tiles, 4))
    assert [len(group) for group in alone] == [len(group) for group in together]
    left_out = 0
    for (tile, right), (same_tile, pixels) in zip(sum(alone, ()), sum(together, ()), strict=True):
        assert tile == same_tile
        assert (right is None) == (pixels is None)
        left_out += right is None
        assert right is None or np.array_equal(right, pixels)
    assert 0 < left_out < len(tiles)


def test_a_reader_that_dies_is_noticed(pair):
    with more_readers(*pair, BANDS, 1) as [helper]:
        assert helper.look(Tile(0, 0, 32)).shape == (2, 32, 32)
        helper._process.kill()
        helper._process.wait()
        with pytest.raises(OSError):
            helper.look(Tile(0, 0, 32))


def test_readers_end_with_the_job_even_if_it_is_killed(pair):
    code = (
        "import sys, time; "
        "from visint_worker.readers import DistantScene; "
        "from visint_worker.tiling import Tile; "
        "scene = DistantScene(sys.argv[1], None, ['VV', 'VH']); "
        "scene.look(Tile(0, 0, 32)); print(scene._process.pid, flush=True); time.sleep(60)"
    )
    owner = subprocess.Popen(
        [sys.executable, "-c", code, pair[0]], stdout=subprocess.PIPE, text=True
    )
    reader = psutil.Process(int(owner.stdout.readline()))
    owner.kill()
    owner.wait()
    owner.stdout.close()
    psutil.wait_procs([reader], timeout=20)
    assert not reader.is_running() or reader.status() == psutil.STATUS_ZOMBIE


def test_the_operators_limit_counts(monkeypatch):
    monkeypatch.setattr(psutil, "cpu_count", lambda logical=True: 16)
    assert how_many(None) == MOST
    assert how_many(2) == 2
    monkeypatch.setattr(psutil, "cpu_count", lambda logical=True: 2)
    assert how_many(None) == 1


def test_only_radar_images_on_a_graphics_card_get_helpers(pair, monkeypatch):
    monkeypatch.setattr(psutil, "cpu_count", lambda logical=True: 8)
    order = job.Order(product="p", plugin="p")
    card, processor = (DeviceChoice(torch.device(kind), "") for kind in ("cuda", "cpu"))
    radar = recognise(Path(pair[0]))
    assert job._helpers(radar, order, card) == MOST - 1
    assert job._helpers(radar, order, processor) == 0
    assert job._helpers(replace(radar, satellite=Satellite.SENTINEL_2), order, card) == 0
