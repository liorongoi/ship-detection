"""Makes the test images of the example plug-ins, from a made-up scene, for the self-test.

A plug-in of your own should have pieces of real images instead: `visint-worker sample`.
"""

from pathlib import Path

import numpy as np
import torch
from visint_contracts.detector import Satellite
from visint_contracts.plugin import read_plugin
from visint_worker.plugins import load
from visint_worker.selftest import sample_file, save_sample

PLUGINS = Path(__file__).parents[1] / "plugins"
MADE = (("bright-spots", "S1"), ("bright-spots", "S2"), ("water-areas", "S2"), ("hot-spots", "S2"))
WEST, NORTH, PIXEL, GRID = 500_000, 2_700_000, 10, 32639
# Usual values of land, of water, and of something hot. Radar has one band, in its own numbers.
LAND = {"B03": 900, "B04": 1100, "B08": 2600, "B11": 2400, "B12": 1700, "VV": 120}
WATER = {"B03": 700, "B04": 500, "B08": 200, "B11": 100, "B12": 80, "VV": 40}
HOT = {"B03": 900, "B04": 1200, "B08": 3000, "B11": 4000, "B12": 9000, "VV": 120}
BRIGHT = 9000


def scene(bands: tuple[str, ...], size: int) -> np.ndarray:
    rows, columns = np.mgrid[:size, :size]
    lake = ((columns - 300) / 140) ** 2 + ((rows - 620) / 90) ** 2 < 1
    river = np.abs(rows - 150 - 40 * np.sin(columns / 90)) < 12
    # One small piece of noise again and again, so that the file stays small.
    noise = np.random.default_rng(7).normal(1, 0.06, (64, 64))
    noise = np.tile(noise, (size // 64 + 1, size // 64 + 1))[:size, :size]
    layers = []
    for band in bands:
        layer = np.where(lake | river, WATER[band], LAND[band]) * noise
        for n, (x, y) in enumerate(((290, 600), (700, 420), (810, 830), (520, 960))):
            layer[y : y + 2 + n, x : x + 3 + n] = BRIGHT if band in ("B04", "VV") else LAND[band]
        for x, y in ((880, 300), (640, 700)):
            layer[y : y + 3, x : x + 3] = HOT[band]
        layers.append(layer)
    return np.stack(layers).round().astype("uint16")


def main() -> None:
    for name, satellite in MADE:
        folder = PLUGINS / name
        detector = read_plugin(folder).detector(satellite)
        pixels = scene(detector.bands, detector.tile_size)
        place = np.array([WEST, NORTH, PIXEL, GRID])
        runner = load(folder, Satellite(satellite), torch.device("cpu"), allow_graphics=False)
        count = save_sample(sample_file(folder, satellite), runner, pixels, place)
        print(f"{name} {satellite}: {count} targets")


if __name__ == "__main__":
    main()
