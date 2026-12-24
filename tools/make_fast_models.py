"""Makes the OpenVINO files that speed up detection on a processor.

Run it once when making a model package, then copy the printed checksums to
`worker/shipdet_worker/detectors.py`. Making them again gives the same checksums only with
the same versions; the present ones came from PyTorch 2.16.0 and OpenVINO 2026.5.1.
"""

from __future__ import annotations

import argparse
import hashlib
import re
import sys
from pathlib import Path

import torch
from shipdet_contracts.detector import Satellite
from shipdet_worker.detectors import describe, load_detector

# The converter reports its use to Google Analytics unless this package is absent.
sys.modules["openvino_telemetry"] = None  # type: ignore[assignment]
import openvino  # noqa: E402


class Features(torch.nn.Module):
    def __init__(self, net: torch.nn.Module) -> None:
        super().__init__()
        self.net = net

    def forward(self, tiles: torch.Tensor) -> tuple[torch.Tensor, ...]:
        return self.net.features(tiles)


def tidy(path: Path) -> None:
    """Makes the description the same whatever was converted before it, and on any system.

    The converter names parts after a counter that runs on from model to model. Nothing
    uses the names, so they become plain numbers.
    """
    text = path.read_text("utf-8")
    text = re.sub(r'<net name="[^"]*"', '<net name="ships"', text, count=1)
    text = re.sub(r'<layer id="(\d+)" name="[^"]*"', r'<layer id="\1" name="part \1"', text)
    path.write_text(text, "utf-8", newline="\n")


parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("models", type=Path, help="holds the weights, and receives the files")
args = parser.parse_args()

for satellite in (Satellite.SENTINEL_1, Satellite.SENTINEL_2, Satellite.LANDSAT_8):
    weights = describe(satellite).weights[0].name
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
    tidy(path)
    for file in (path, path.with_suffix(".bin")):
        print(file.name, hashlib.sha256(file.read_bytes()).hexdigest(), flush=True)
