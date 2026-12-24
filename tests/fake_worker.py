"""The real worker program with a stand-in for the model, for tests without weights."""

import sys
import time
from pathlib import Path

import torch
from shipdet_contracts.detector import RawDetection
from shipdet_worker import cli, job
from shipdet_worker.descriptions import describe

SLOWLY = 0.03  # seconds for each group, so that a test can interrupt it


class BrightSpots:
    """Every pixel brighter than 9000 in the first band is a ship."""

    fast = None

    def __init__(self, satellite, *_, **__):
        self.description = describe(satellite)

    def prepare(self, pixels):
        return torch.from_numpy(pixels)

    def may_hold_ship(self, pixels):
        return True

    def predict(self, tiles):
        time.sleep(SLOWLY)
        return [
            [
                # The score depends on where the ship lies in the tile, as with a real model.
                RawDetection(x + 0.5, y + 0.5, 0.9 + (x + y) / 20000, (x - 1, y - 1, x + 2, y + 2))
                for y, x in torch.nonzero(t[0] > 9000).tolist()
            ]
            for t in tiles
        ]


if __name__ == "__main__":
    if sys.argv[1] == "job":
        sys.exit(job.main(Path(sys.argv[2]), "--finish-early" in sys.argv, BrightSpots))
    sys.exit(cli.main())
