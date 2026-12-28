import numpy as np
import pytest
import torch
from plugin import Ships
from shipfinder.attributes import WEIGHTS
from shipfinder.descriptions import LANDSAT, SENTINEL_1, SENTINEL_2
from shipfinder.detectors import LandsatDetector, ModelError, Sentinel1Detector, load_weights
from visint_contracts.detector import RawDetection
from visint_contracts.plugin import read_plugin
from visint_worker.scenes import Scene

from . import FOLDER


class Sea(Scene):
    width, height = 1400, 1000

    def __init__(self):
        self.pixels = np.ones((9, self.height, self.width), np.float32)

    def read(self, tile):
        r, c = tile.row, tile.column
        return self.pixels[:, r : r + tile.size, c : c + tile.size]

    def lonlat(self, x, y):
        return x / 1000, y / 1000


def test_only_the_approved_weights_are_loaded(tmp_path):
    file = SENTINEL_1.weights[0]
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

    class Checker(LandsatDetector):
        def __init__(self):
            pass  # no weights needed

        crop_size, sure_above, check_cutoff = 32, 0.9, 0.85

        def prepare(self, pixels):
            return torch.from_numpy(pixels)

        def check(self, crops):
            asked.append(len(crops))
            return [0.99, 0.10]

    scores = [0.95, 0.80, 0.75, 0.30]
    ships = [RawDetection(700.0, 700.0, score) for score in scores]
    ours = Ships.__new__(Ships)
    ours.detector, ours.cutoff = Checker(), 0.7
    kept = ours.finish(Sea(), ships)
    assert asked == [2]
    assert sorted(s.score for s in kept) == [0.30, 0.80, 0.95]


def test_a_build_needs_the_models_that_the_code_loads():
    files = [f for n in (SENTINEL_1, SENTINEL_2, LANDSAT) for f in (*n.weights, n.fast)]
    files += WEIGHTS.values()
    assert read_plugin(FOLDER).files == {f"models/{file.name}": file.sha256 for file in files}
