import sys

import torch
from shipdet_worker.fast_cpu import FastFeatures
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


def test_the_fast_way_gives_the_same_numbers_for_every_tile(tmp_path):
    torch.manual_seed(0)
    net = Small().eval()
    tiles = torch.rand(3, 2, 64, 64)
    with torch.no_grad():
        expected = net(tiles)
        exported = torch.export.export(net, (tiles[:1],))
    path = tmp_path / "small.xml"
    openvino.save_model(openvino.convert_model(exported), path)
    fast = FastFeatures(path.read_bytes(), path.with_suffix(".bin").read_bytes())
    found = fast(tiles)
    assert [f.shape for f in found] == [e.shape for e in expected]
    for ours, theirs in zip(found, expected, strict=True):
        torch.testing.assert_close(ours, theirs, atol=1e-3, rtol=1e-3)


def test_heavy_and_light_part_together_are_the_whole_network():
    torch.manual_seed(0)
    net = ShipNet(channels=2, dates=2).eval()
    tiles = torch.rand(1, 4, 64, 64)
    with torch.no_grad():
        whole = net(tiles)
        parts = net.ships(tiles, net.features(tiles))
    torch.testing.assert_close(whole[0]["boxes"], parts[0]["boxes"])
