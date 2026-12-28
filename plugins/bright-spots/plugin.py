"""The smallest useful Python plug-in: small things that are much brighter than their surroundings.

It is an example to copy, not a trained detector.
"""

import numpy as np
from rasterio.features import shapes
from rasterio.transform import Affine
from visint_contracts.detector import RawDetection

BLOCK = 32  # pixels of the surroundings
FAINTEST = 4.0  # times their usual spread
LARGEST = 60  # pixels, as wide or high as a find may be


def contrast(band):
    """How far each pixel lies above its surroundings, in units of their usual spread."""
    size = band.shape[0] // BLOCK * BLOCK
    blocks = band[:size, :size].reshape(size // BLOCK, BLOCK, -1, BLOCK).swapaxes(1, 2)
    flat = blocks.reshape(*blocks.shape[:2], -1)
    middle = np.median(flat, axis=2)
    spread = np.median(np.abs(flat - middle[..., None]), axis=2) * 1.5
    spread = np.maximum(spread, np.maximum(middle * 0.05, 1))
    # The rest of a tile whose size is no multiple of BLOCK takes the numbers of its neighbour.
    place = np.minimum(np.arange(band.shape[0]) // BLOCK, size // BLOCK - 1)
    around = np.ix_(place, place)
    return np.where(band > 0, (band - middle[around]) / spread[around], 0)


class BrightSpots:
    def find(self, tiles):
        return [self._one(piece.pixels[0]) for piece in tiles]

    def _one(self, band):
        above = contrast(band)
        bright = above > FAINTEST
        found = []
        for shape, _ in shapes(bright.astype("uint8"), mask=bright, transform=Affine.identity()):
            x, y = np.array(shape["coordinates"][0]).T
            left, top, right, bottom = (float(v) for v in (x.min(), y.min(), x.max(), y.max()))
            if max(right - left, bottom - top) > LARGEST:
                continue
            peak = above[int(top) : int(bottom), int(left) : int(right)].max()
            score = float(1 - np.exp(-peak / 12))
            found.append(
                RawDetection(
                    (left + right) / 2, (top + bottom) / 2, score, (left, top, right, bottom)
                )
            )
        return found


def load(setup):
    """The app calls this once. `setup` tells the folder, the device and the operator's limits."""
    return BrightSpots()
