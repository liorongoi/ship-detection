"""Every pixel brighter than 9000 in the first band is a target. For tests of the app itself."""

import time

import numpy as np
from visint_contracts.detector import RawDetection

SLOWLY = 0.03  # seconds for each group, so that a test can interrupt it


class BrightTest:
    def find(self, tiles):
        time.sleep(SLOWLY)
        return [
            [
                # The score depends on where the target lies in the tile, as with a real model.
                RawDetection(
                    x + 0.5,
                    y + 0.5,
                    0.9 + (x + y) / 20000,
                    (x - 1, y - 1, x + 2, y + 2),
                    moving=False,
                )
                for y, x in np.argwhere(piece.pixels[0] > 9000).tolist()
            ]
            for piece in tiles
        ]


def load(setup):
    return BrightTest()
