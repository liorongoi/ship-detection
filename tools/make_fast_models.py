"""Makes the OpenVINO weights that speed up detection on a processor.

Run it once when making a model package. The result must have the checksum in
`plugins/ships/shipfinder/descriptions.py`.

With --networks it also renews the network descriptions inside the app. That is only needed
for a new model or a new OpenVINO. The two belong together, so then copy the printed checksums to
`descriptions.py`. The present ones came from PyTorch 2.16.0 and OpenVINO 2026.5.1 on Linux;
Windows puts the parts of a description in another order, but makes the same weights.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import sys
from pathlib import Path

import torch
from visint_contracts.detector import Satellite

SHIPS = Path(__file__).parents[1] / "plugins" / "ships"
sys.path.append(str(SHIPS))
from shipfinder.descriptions import NETWORKS as MODELS  # noqa: E402
from shipfinder.detectors import load_detector  # noqa: E402

# The converter reports its use to Google Analytics unless this package is absent.
sys.modules["openvino_telemetry"] = None  # type: ignore[assignment]
import openvino  # noqa: E402

NETWORKS = SHIPS / "shipfinder" / "networks"


class Features(torch.nn.Module):
    def __init__(self, net: torch.nn.Module) -> None:
        super().__init__()
        self.net = net

    def forward(self, tiles: torch.Tensor) -> tuple[torch.Tensor, ...]:
        return self.net.features(tiles)


parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("models", type=Path, help="holds the weights, and receives the files")
parser.add_argument("--networks", action="store_true", help="also renew the descriptions")
args = parser.parse_args()

wrong = []
for satellite in (Satellite.SENTINEL_1, Satellite.SENTINEL_2, Satellite.LANDSAT_8):
    weights = MODELS[satellite].weights[0].name
    if not (args.models / weights).is_file():
        print(f"{weights} is not there, so it was left out")
        continue
    detector = load_detector(satellite, args.models, torch.device("cpu"), fast=False)
    about = detector.description
    side = about.tile_size
    example = torch.zeros(1, detector.net.dates * detector.net.channels, side, side)
    with torch.no_grad():
        exported = torch.export.export(Features(detector.net).eval(), (example,))
    path = args.models / f"{about.name}-cpu.xml"
    openvino.save_model(openvino.convert_model(exported), path)
    if args.networks:
        packed = gzip.compress(path.read_bytes(), mtime=0)
        (NETWORKS / f"{about.name}.xml.gz").write_bytes(packed)
    path.unlink()
    weights = path.with_suffix(".bin")
    checksum = hashlib.sha256(weights.read_bytes()).hexdigest()
    right = checksum == about.fast.sha256
    print(weights.name, checksum, "as expected" if right else "NOT AS EXPECTED", flush=True)
    if not right:
        wrong.append(weights.name)
if wrong and not args.networks:  # new descriptions come with new checksums
    raise SystemExit("Use the versions of PyTorch and OpenVINO that are named in this tool.")
