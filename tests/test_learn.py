"""Training a detector on reviewed ships: the learning itself, without the real weights."""

import json

import pytest
import torch
from safetensors.torch import load_file
from shipdet_worker import learn
from shipdet_worker.descriptions import SENTINEL_2
from shipdet_worker.detectors import LEARNED, LearnedPart, ModelError, Sentinel2Detector
from shipdet_worker.device import DeviceChoice
from shipdet_worker.learn import Example, Score, compare, examples
from shipdet_worker.nets import ShipNet
from shipdet_worker.products import recognise
from shipdet_worker.scenes import open_scene
from torchvision.ops import FeaturePyramidNetwork

CPU = DeviceChoice(torch.device("cpu"), "Not using a graphics card.")


class SmallNet(ShipNet):
    """The real last parts behind a small stand-in for the backbone."""

    def __init__(self, channels: int, dates: int = 1, fpn_channels: int = 128) -> None:
        torch.nn.Module.__init__(self)
        torch.manual_seed(0)
        self.channels, self.dates = channels, dates
        self.backbone = torch.nn.ModuleList(
            torch.nn.Conv2d(channels * dates, fpn_channels, 1, stride) for stride in (4, 8, 16, 32)
        )
        self.fpn = FeaturePyramidNetwork([fpn_channels] * 4, fpn_channels)
        self.rpn, self.roi_heads = ShipNet.light_part(fpn_channels)

    def views(self, tiles):
        return [layer(tiles) for layer in self.backbone]


@pytest.fixture
def small_detector(monkeypatch):
    def load(satellite, models, device, *_, **__):
        detector = Sentinel2Detector.__new__(Sentinel2Detector)
        detector.device, detector.net = device, SmallNet(9).eval()
        return detector

    monkeypatch.setattr(learn, "load_detector", load)
    return load


def test_only_reviewed_tiles_are_used_and_unknown_places_are_left_out(large_image):
    with open_scene(recognise(large_image)) as scene:

        def at(column, row, label):
            lon, lat = scene.lonlat(column, row)
            return {"lon": lon, "lat": lat, "label": label}

        found = list(
            examples(
                scene,
                [
                    at(100, 100, "ship"),
                    at(300, 200, "other"),
                    at(400, 400, "unknown"),
                    at(405, 405, "ship"),  # too near to something that nobody reviewed
                    at(700, 100, "unknown"),
                ],
                512,
            )
        )
    [(tile, example)] = found
    assert (tile.column, tile.row) == (0, 0)
    assert example.ships == [pytest.approx((100, 100), abs=0.01)]
    assert example.others == [pytest.approx((300, 200), abs=0.01)]
    assert example.unknown == [pytest.approx((400, 400), abs=0.01)]


def test_the_comparison_counts_each_ship_once():
    score = Score()
    example = Example(ships=[(50, 50), (200, 200)], others=[(90, 90)], unknown=[(400, 400)])
    found = [(52, 49, 0.9), (48, 51, 0.8), (90, 91, 0.7), (410, 400, 0.6), (300, 10, 0.5)]
    compare(found, example, score)
    # The second detection of one ship is no false ship, and nobody knows about (410, 400).
    assert score == Score(ships=2, found=[0.9], false=[0.7, 0.5])
    assert score.above(0.6) == {"found": 1, "false": 1}


def test_the_new_cutoff_finds_as_many_ships_as_before():
    score = Score(ships=5, found=[0.66, 0.99, 0.72, 0.41], false=[0.7, 0.5])
    assert score.cutoff_for(3) == 0.65 and score.above(0.65) == {"found": 3, "false": 1}
    assert score.cutoff_for(5) == 0.4  # it finds fewer, whatever the cut-off
    assert score.cutoff_for(0) == 0.95 and Score().cutoff_for(3) == 0.95


def test_a_training_changes_only_the_last_parts(small_detector, large_image, tmp_path, monkeypatch):
    monkeypatch.setattr(learn, "ROUNDS", 2)
    monkeypatch.setattr(learn, "SEEN", 0)
    with open_scene(recognise(large_image)) as scene:
        places = [scene.lonlat(x, y) for x, y in ((100, 100), (900, 900))]
    images = [
        {
            "path": str(large_image),
            "earlier": None,
            "check": check,
            "ships": [{"lon": lon, "lat": lat, "label": "ship"} for lon, lat in places],
        }
        for check in (True, False)
    ]
    order = {"satellite": "S2", "models": str(tmp_path), "images": images}
    (tmp_path / "order.json").write_text(json.dumps(order))
    with pytest.raises(ModelError, match="NVIDIA"):
        learn.run(tmp_path, lambda _: None, CPU)
    (tmp_path / "order.json").write_text(json.dumps(order | {"without_card": True}))
    heard = []
    learn.run(tmp_path, heard.append, CPU)
    result = json.loads((tmp_path / "result.json").read_text())
    assert result["learned_ships"] == result["ships"] == 2 and result["lost_images"] == 0
    assert {"stage": "Training", "done": 4, "total": 4} in heard

    detector = small_detector("S2", tmp_path, torch.device("cpu"))
    before = {k: v.clone() for k, v in detector.net.state_dict().items()}
    assert set(load_file(tmp_path / learn.WEIGHTS)) == {k for k in before if k.startswith(LEARNED)}
    part = LearnedPart(str(tmp_path), learn.WEIGHTS, result["sha256"], "20250213+own1")
    detector.use(part)
    after = detector.net.state_dict()
    changed = {k for k in before if not torch.equal(before[k], after[k])}
    assert changed and all(k.startswith(LEARNED) for k in changed)
    assert detector.description.version == "20250213+own1"
    assert SENTINEL_2.version == "20250213"
    with pytest.raises(ModelError, match="not the approved one"):
        detector.use(LearnedPart(part.folder, part.file, "0" * 64, part.version))


def test_images_that_are_gone_are_explained(small_detector, tmp_path):
    ship = {"lon": 50, "lat": 15, "label": "ship"}
    image = {"path": str(tmp_path / "gone"), "earlier": None, "check": False, "ships": [ship]}
    order = {"satellite": "S2", "models": ".", "images": [image], "without_card": True}
    (tmp_path / "order.json").write_text(json.dumps(order))
    with pytest.raises(ModelError, match="files are still there"):
        learn.run(tmp_path, lambda _: None, CPU)


def test_a_full_disk_ends_the_training(small_detector, large_image, tmp_path, monkeypatch):
    with open_scene(recognise(large_image)) as scene:
        lon, lat = scene.lonlat(100, 100)
    image = {"path": str(large_image), "earlier": None, "check": False,
             "ships": [{"lon": lon, "lat": lat, "label": "ship"}]}  # fmt: skip

    def full(*_):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(learn.Tiles, "add", full)
    detector = small_detector("S2", tmp_path, torch.device("cpu"))
    with pytest.raises(OSError, match="No space"):
        learn._read([image, image], detector, tmp_path, lambda _: None)
