import sys

import numpy as np
import pytest
import torch
from shipdet_worker.fast import FastFeatures
from shipdet_worker.nets import ShipNet

sys.modules["openvino_telemetry"] = None  # the converter must not use the network
import openvino  # noqa: E402


class Small(torch.nn.Module):
    def __init__(self):
        super().__init__()
        self.fine = torch.nn.Conv2d(2, 3, 3, padding=1)
        self.coarse = torch.nn.Conv2d(3, 4, 3, stride=2, padding=1)

    def forward(self, tiles):
        fine = self.fine(tiles)
        return fine, self.coarse(fine)


@pytest.fixture(scope="module")
def small(tmp_path_factory):
    """A small network, its OpenVINO files, three tiles and the right answers."""
    torch.manual_seed(0)
    net = Small().eval()
    tiles = torch.rand(3, 2, 64, 64)
    with torch.no_grad():
        expected = net(tiles)
        exported = torch.export.export(net, (tiles[:1],))
    path = tmp_path_factory.mktemp("small") / "small.xml"
    openvino.save_model(openvino.convert_model(exported), path)
    return path.read_bytes(), path.with_suffix(".bin").read_bytes(), tiles, expected


def assert_right(found, expected):
    assert [f.shape for f in found] == [e.shape for e in expected]
    for ours, theirs in zip(found, expected, strict=True):
        torch.testing.assert_close(ours, theirs, atol=1e-3, rtol=1e-3)


def test_the_fast_way_gives_the_same_numbers_for_every_tile(small):
    model, weights, tiles, expected = small
    assert_right(FastFeatures(model, weights, (2, 64, 64))(tiles), expected)


class WithGraphics(FastFeatures):
    """Plays Intel graphics on the processor. `spoil` changes or breaks its answers."""

    spoil = staticmethod(lambda values, run_number: values)

    def _graphics(self):
        return ["GPU"]

    def _compile(self, device):
        run = super()._compile("CPU")
        if device == "CPU":
            return run
        numbers = iter(range(100))

        def graphics(tile):
            found, number = run(tile), next(numbers)
            return [self.spoil(found[i].copy(), number) for i in range(len(found))]

        return graphics


def broken(values, run_number):
    raise RuntimeError("driver failed")


@pytest.mark.parametrize(
    ("spoil", "used"),
    [
        (lambda values, _: values + 0.001, True),
        (lambda values, _: values + 0.1, False),
        (lambda values, _: values * np.nan, False),
        (broken, False),
    ],
)
def test_graphics_are_used_only_if_they_agree_with_the_processor(monkeypatch, small, spoil, used):
    model, weights, tiles, expected = small
    monkeypatch.setattr(WithGraphics, "spoil", staticmethod(spoil))
    fast = WithGraphics(model, weights, (2, 64, 64))
    assert fast.on_graphics == used
    if not used:
        assert_right(fast(tiles), expected)
    assert not WithGraphics(model, weights, (2, 64, 64), allow_graphics=False).on_graphics


def test_the_processor_finishes_when_the_graphics_fail_during_a_job(monkeypatch, small):
    model, weights, tiles, expected = small

    def fails_later(values, run_number):
        return values if run_number < 2 else broken(values, run_number)

    monkeypatch.setattr(WithGraphics, "spoil", staticmethod(fails_later))
    fast = WithGraphics(model, weights, (2, 64, 64))
    assert fast.on_graphics
    assert_right(fast(tiles), expected)
    assert not fast.on_graphics


def test_heavy_and_light_part_together_are_the_whole_network():
    torch.manual_seed(0)
    net = ShipNet(channels=2, dates=2).eval()
    tiles = torch.rand(1, 4, 64, 64)
    with torch.no_grad():
        whole = net(tiles)
        parts = net.ships(tiles, net.features(tiles))
    torch.testing.assert_close(whole[0]["boxes"], parts[0]["boxes"])
