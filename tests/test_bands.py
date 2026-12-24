"""Movement measured between colours, on made-up ships that move or stand."""

import numpy as np
import pytest
from rasterio.transform import Affine
from shipdet_worker.bands import SECONDS, SIDE, movement


class Sea:
    """One ship, 60 m long, that moves `east` and `north` metres each second."""

    order = ("B04", "B03", "B02", "B08")
    transform = Affine(10, 0, 0, 0, -10, 0)

    def __init__(self, east, north, reversed_order=False, brightness=1500):
        rows, columns = np.mgrid[:SIDE, :SIDE] - SIDE / 2 + 0.5
        random = np.random.default_rng(1)
        self.layers = []
        for band in self.order:
            time = SECONDS[band] * (-1 if reversed_order else 1)
            x, y = columns - east * time / 10, rows + north * time / 10
            along, across = (x + y) / 2**0.5, (x - y) / 2**0.5
            ship = np.exp(-((along / 3) ** 2) - (across / 1.2) ** 2)
            self.layers.append(400 + random.normal(0, 12, x.shape) + brightness * ship)

    def read(self, tile):
        return np.array(self.layers, "float32")


class Strip:
    def __init__(self, order):
        self._order = order

    def order(self, column, row):
        return self._order


@pytest.mark.parametrize("order", [1, -1])
@pytest.mark.parametrize(("east", "north", "heading"), [(5, 5, 45), (0, -7, 180), (-6, 0, 270)])
def test_a_moving_ship(order, east, north, heading):
    found = movement(Sea(east, north, order == -1), Strip(order), 32, 32)
    assert found.speed_kn == pytest.approx(np.hypot(east, north) * 1.944, abs=1.2)
    assert abs((found.heading_deg - heading + 180) % 360 - 180) < 8


def test_a_standing_ship():
    assert movement(Sea(0, 0), Strip(1), 32, 32).speed_kn < 1


def test_no_answer_without_the_strip_or_a_clear_ship():
    assert movement(Sea(5, 5), Strip(0), 32, 32) is None
    assert movement(Sea(5, 5, brightness=10), Strip(1), 32, 32) is None
