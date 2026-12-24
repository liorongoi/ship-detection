import numpy as np
import pytest
from shipdet_worker.wakes import find_radar_wake, find_wake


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


def radar_sea(heading, gap, contrast=1.6):
    """A bright wake of 1.5 km that begins `gap` metres east and north of the ship."""
    rng = np.random.default_rng(4)
    pixels = 60 * rng.gamma(4.4, 1 / 4.4, (540, 540)) ** 0.5
    rows, columns = np.mgrid[:540, :540]
    east, north = (columns + 0.5 - 270) * 10, (270 - rows - 0.5) * 10
    pixels[np.hypot(east, north) < 60] = 3000
    angle = np.radians(heading + 180)
    x, y = east - gap[0], north - gap[1]
    along = x * np.sin(angle) + y * np.cos(angle)
    across = x * np.cos(angle) - y * np.sin(angle)
    pixels[(along > 0) & (along < 1500) & (abs(across) < 25)] *= contrast
    return pixels


@pytest.mark.parametrize("contrast", [1.6, 0.6])
def test_a_radar_wake_begins_beside_the_ship(contrast):
    pixels = radar_sea(130, (80, 380), contrast)
    wake = find_radar_wake(pixels, 270, 270, 10, 128, (90, 430), 191.6)
    column, row, last_column, last_row = wake.line
    assert abs(10 * (column - 270) - 80) < 70 and abs(10 * (270 - row) - 380) < 70
    direction = np.degrees(np.arctan2(last_column - column, row - last_row)) % 360
    assert abs(direction - 310) <= 3
    assert 1100 <= 10 * np.hypot(last_column - column, last_row - row) <= 1900


def test_what_is_not_a_radar_wake():
    pixels = radar_sea(130, (80, 380))
    look = (270, 270, 10)
    assert find_radar_wake(pixels, *look, 310, (90, 430), 191.6) is None  # ahead of the ship
    assert find_radar_wake(pixels, *look, 130, (-90, -430), 191.6) is None  # on the wrong side
    assert find_radar_wake(pixels, *look, 130, (90, 430), 130) is None  # the cross of a ship
    # Along the beach a bright line alone is surf.
    assert find_radar_wake(pixels, *look, 130, (90, 430), 191.6, both=True) is None
    pixels[:, :250] = np.nan  # land
    assert find_radar_wake(pixels, *look, 130, (90, 430), 191.6) is None
