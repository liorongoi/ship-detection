"""Cuts the test images for the self-test out of real scenes, and records the ships in them.

Run it on a computer whose detections have been checked against the reference.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import torch
from shipdet_worker.descriptions import describe
from shipdet_worker.detectors import load_detector
from shipdet_worker.products import recognise
from shipdet_worker.scenes import open_scene
from shipdet_worker.tiling import Tile

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("product", type=Path)
parser.add_argument("models", type=Path, help="holds the weights, and receives the sample")
parser.add_argument("column", type=int)
parser.add_argument("row", type=int)
parser.add_argument("--earlier", type=Path)
args = parser.parse_args()

product = recognise(args.product)
about = describe(product.satellite)
with open_scene(product, recognise(args.earlier) if args.earlier else None) as scene:
    pixels = scene.read(Tile(args.column, args.row, about.tile_size)).astype(np.uint16)
detector = load_detector(product.satellite, args.models, torch.device("cpu"), fast=False)
found = detector.predict(detector.prepare(pixels.astype(np.float32))[None])[0]
ships = np.array([(s.x, s.y, s.score) for s in found if s.score > about.score_cutoff])
if not len(ships):
    raise SystemExit("No ships there. Choose another place.")
np.savez_compressed(args.models / f"sample-{about.name}.npz", pixels=pixels, ships=ships)
print(f"{len(ships)} ships, scores {ships[:, 2].round(2).tolist()}")
