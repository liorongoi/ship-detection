"""Every bright area of the first band. For tests of the app itself."""

from visint_contracts.detector import RawDetection
from visint_worker.models import areas
from visint_worker.tiling import around


class BrightAreas:
    at_once = 1

    def find(self, tiles):
        return [
            [
                around(RawDetection(0, 0, 0.9, kind="tank"), outline)
                for outline, _ in areas(piece.pixels[0] > 9000, piece.pixels[0])
            ]
            for piece in tiles
        ]


def load(setup):
    return BrightAreas()
