import random

import numpy as np
import pytest
import torch
from shipdet_contracts.detector import RawDetection
from shipdet_worker import detect as detect_module
from shipdet_worker.detect import detect
from shipdet_worker.detectors import DESCRIPTIONS, ModelError, Sentinel1Detector, load_weights
from shipdet_worker.scenes import Scene
from shipdet_worker.tiling import merge_duplicates, plan_tiles


@pytest.mark.parametrize(("width", "height"), [(10980, 10980), (512, 512), (300, 700), (513, 961)])
def test_tiles_cover_every_pixel(width, height):
    covered = np.zeros((height, width), bool)
    for tile in plan_tiles(width, height, 512, 64):
        assert tile.column >= 0 and tile.row >= 0
        covered[tile.row : tile.row + 512, tile.column : tile.column + 512] = True
    assert covered.all()


def test_merge_does_not_depend_on_order():
    rng = random.Random(4)
    ships = [
        RawDetection(rng.uniform(0, 200), rng.uniform(0, 200), rng.random()) for _ in range(300)
    ]
    first = merge_duplicates(ships)
    rng.shuffle(ships)
    assert merge_duplicates(ships) == first
    best = max(ships, key=lambda s: s.score)
    assert best in first


class BrightPixels:
    """Stands in for a model: every bright pixel is a ship."""

    description = DESCRIPTIONS[1]
    largest_group = 99

    def prepare(self, pixels):
        return torch.from_numpy(pixels)

    def may_hold_ship(self, pixels):
        return True

    def work_ahead(self, tiles):
        return None

    def predict(self, tiles, maps=None):
        if len(tiles) > self.largest_group:
            raise torch.OutOfMemoryError
        return [
            [RawDetection(x + 0.5, y + 0.5, 0.9) for y, x in torch.nonzero(t[0] == 9).tolist()]
            for t in tiles
        ]


class Sea(Scene):
    width, height = 1400, 1000

    def __init__(self):
        self.pixels = np.ones((9, self.height, self.width), np.float32)
        self.pixels[:, :600, :600] = 0  # no data here
        # The second ship lies where tiles overlap, so several tiles see it.
        self.ships = [(700, 100), (470, 900), (1399, 999)]
        for x, y in self.ships:
            self.pixels[:, y, x] = 9

    def read(self, tile):
        r, c = tile.row, tile.column
        return self.pixels[:, r : r + tile.size, c : c + tile.size]

    def lonlat(self, x, y):
        return x / 1000, y / 1000


@pytest.mark.parametrize(("batch", "largest"), [(1, 99), (4, 99), (4, 1)])
def test_each_ship_is_found_once(monkeypatch, batch, largest):
    monkeypatch.setattr(detect_module.torch.cuda, "empty_cache", lambda: None)
    detector, sea = BrightPixels(), Sea()
    detector.largest_group = largest
    steps = []
    run = detect(sea, detector, batch, progress=lambda done, total: steps.append((done, total)))
    assert {(s.column - 0.5, s.row - 0.5) for s in run.ships} == set(sea.ships)
    assert run.tiles_skipped == 1
    assert steps[-1] == (run.tiles_total, run.tiles_total)


def test_only_the_approved_weights_are_loaded(tmp_path):
    file = DESCRIPTIONS[0].weights[0]
    with pytest.raises(ModelError, match="missing"):
        load_weights(tmp_path, file)
    (tmp_path / file.name).write_bytes(b"something else")
    with pytest.raises(ModelError, match="not the approved one"):
        load_weights(tmp_path, file)


def test_quiet_sea_is_skipped_but_a_faint_ship_is_not():
    detector = Sentinel1Detector.__new__(Sentinel1Detector)  # no weights needed
    rng = np.random.default_rng(1)
    # Speckle of a real product, which averages about five looks.
    speckle = np.sqrt(rng.gamma(5, 1 / 5, (4, 512, 512))).astype(np.float32)
    sea = speckle * np.array([90, 30, 90, 30], np.float32)[:, None, None]
    assert not detector.may_hold_ship(sea)
    for band in (0, 1):
        ship = sea.copy()
        ship[band, 100:103, 200:203] *= 2.5
        assert detector.may_hold_ship(ship)
    earlier_only = sea.copy()
    earlier_only[2, 100:103, 200:203] *= 9
    assert not detector.may_hold_ship(earlier_only)


def test_a_radar_image_without_an_earlier_one_gets_an_empty_one():
    detector = Sentinel1Detector.__new__(Sentinel1Detector)
    tile = detector.prepare(np.full((2, 8, 8), 250, np.float32))
    assert tile.shape == (4, 8, 8)
    assert tile[:2].min() == 1
    assert tile[2:].max() == 0


def test_only_doubtful_landsat_detections_get_a_second_look():
    asked = []

    class Checker:
        crop_size, sure_above, check_cutoff = 32, 0.9, 0.85

        def prepare(self, pixels):
            return torch.from_numpy(pixels)

        def check(self, crops):
            asked.append(len(crops))
            return [0.99, 0.10]

    scores = [0.95, 0.80, 0.75, 0.30]
    ships = [RawDetection(700.0, 700.0, score) for score in scores]
    kept = detect_module._second_look(Sea(), Checker(), ships, 0.7)
    assert asked == [2]
    assert sorted(s.score for s in kept) == [0.30, 0.80, 0.95]


def test_work_done_ahead_reaches_its_own_tiles():
    class Ahead(BrightPixels):
        def work_ahead(self, tiles):
            return (tiles.clone(),)

        def predict(self, tiles, maps=None):
            assert torch.equal(tiles, maps[0])
            return super().predict(tiles)

    sea = Sea()
    assert len(detect(sea, Ahead(), 2).ships) == len(sea.ships)
