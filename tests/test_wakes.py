import numpy as np
import pytest
from shipdet_worker.wakes import find_wake


def sea(heading=None):
    """A ship of 60 m in the middle, and perhaps a wake of 300 m behind it."""
    rng = np.random.default_rng(4)
    pixels = rng.normal(600, 8, (160, 160))
    rows, columns = np.mgrid[:160, :160]
    east, north = (columns + 0.5 - 80) * 10, (80 - rows - 0.5) * 10
    pixels[np.hypot(east, north) < 30] = 2000
    if heading is not None:
        angle = np.radians(heading + 180)
        along = east * np.sin(angle) + north * np.cos(angle)
        across = east * np.cos(angle) - north * np.sin(angle)
        pixels[(along > 20) & (along < 330) & (abs(across) < 12)] += 60
    return pixels


@pytest.mark.parametrize("heading", [0, 47, 171, 300])
def test_a_wake_is_found_behind_the_ship(heading):
    wake = find_wake(sea(heading), 80, 80, 10, 60, heading + 4)
    column, row, last_column, last_row = wake.line
    direction = np.degrees(np.arctan2(last_column - column, row - last_row))
    assert abs((direction - heading) % 360 - 180) <= 3
    assert 150 <= 10 * np.hypot(last_column - column, last_row - row) <= 350
    assert 0.6 < wake.confidence <= 1


def test_nothing_is_found_without_a_wake_or_ahead_of_the_ship():
    assert find_wake(sea(), 80, 80, 10, 60, 90) is None
    assert find_wake(sea(90), 80, 80, 10, 60, 270) is None
    assert find_wake(sea(90), 80, 80, 10, 60, 180) is None
    # At the edge of the image there is nothing to look at.
    assert find_wake(sea(90), 1, 80, 10, 60, 90) is None
