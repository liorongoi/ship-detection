from types import SimpleNamespace

import numpy as np
import pytest
from rasterio.transform import Affine
from shipdet_contracts.detector import Satellite
from shipdet_worker.trails import Trails
from shipdet_worker.wakes import contradicts, find_radar_wake, find_tail, find_wake


def sea(heading=None, brighter=60, grows=0.0, grain=8):
    """A ship of 60 m in the middle, and perhaps a wake of 300 m behind it."""
    rng = np.random.default_rng(4)
    pixels = rng.normal(600, grain, (160, 160))
    rows, columns = np.mgrid[:160, :160]
    east, north = (columns + 0.5 - 80) * 10, (80 - rows - 0.5) * 10
    pixels[np.hypot(east, north) < 30] = 2000
    if heading is not None:
        angle = np.radians(heading + 180)
        along = east * np.sin(angle) + north * np.cos(angle)
        across = east * np.cos(angle) - north * np.sin(angle)
        here = (along > 20) & (along < 330) & (abs(across) < 12)
        pixels[here] += brighter + grows * along[here]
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


def test_what_is_faint_or_grows_with_the_distance_is_no_wake():
    look = (80, 80, 10, 60, 90)
    assert find_wake(sea(90, brighter=30, grain=2), *look)
    assert find_wake(sea(90, brighter=6, grain=0.5), *look) is None
    assert find_wake(sea(90, brighter=12, grows=0.4), *look) is None  # a cloud


class LandsatScene:
    """Pixels of 15 m, whose numbers become those of `sea`."""

    transform = Affine(15, 0, 0, 0, -15, 0)

    def __init__(self, pixels):
        self.pixels = pixels

    def look(self, tile):
        return (self.pixels[None] + 1000) * 5

    def lonlat(self, column, row):
        return column / 1000, -row / 1000


def landsat(pixels):
    product = SimpleNamespace(satellite=Satellite.LANDSAT_8)
    return Trails(LandsatScene(pixels), product, None).measure(80, 80)


def test_landsat_ships_are_measured_by_their_shape():
    pixels = sea()
    pixels[78:82, 70:91] = 2000  # east to west
    ship = landsat(pixels)
    assert (ship["motion"], ship["motion_by"]) == ("standing", "no_wake")
    assert ship["length"] == pytest.approx(315, abs=20)
    assert abs((ship["heading"] - 90 + 90) % 180 - 90) <= 3


def test_a_landsat_ship_with_a_wake_sails_away_from_it():
    pixels = sea(270)  # the wake lies to the east
    pixels[79:82, 76:84] = 2000
    ship = landsat(pixels)
    assert (ship["motion"], ship["motion_by"], ship["length"]) == ("moving", "wake", None)
    assert abs(ship["heading"] - 270) <= 6
    west, _, east, _, confidence = ship["wake"]
    assert 0.08 < west < east and confidence > 0.6
    assert landsat(sea())["motion"] == "standing"


def test_a_bright_wake_that_looks_like_part_of_the_ship():
    pixels = sea(270, brighter=1200)
    pixels[79:82, 76:84] = 2000
    pixels[79:82, 84:110] = np.linspace(1700, 1100, 26)
    ship = landsat(pixels)
    assert (ship["motion"], ship["length"]) == ("moving", None)
    assert abs(ship["heading"] - 270) <= 6


def boat(tail: int, hull: int = 2) -> np.ndarray:
    """A boat that sails to the west, with a wake that fades within `tail` pixels."""
    pixels = np.random.default_rng(3).normal(100, 1, (160, 160))
    pixels[79:81, 80 : 80 + hull] = 1000
    pixels[79:81, 80 + hull : 80 + hull + tail] += 800 * np.linspace(1, 0.05, tail) ** 2
    return pixels


def test_the_short_wake_of_a_boat_is_found():
    wake = find_tail(boat(10), 80, 80, 270)
    column, row, last_column, last_row = wake.line
    assert column < last_column
    assert 87 < last_column < 94
    assert abs(row - 80) < 2 and abs(last_row - 80) < 3


def test_a_hull_or_the_wrong_way_is_no_short_wake():
    assert find_tail(boat(10), 80, 80, 90) is None
    assert find_tail(boat(2, hull=2), 80, 80, 270) is None
    assert find_tail(boat(1, hull=20), 80, 80, 270) is None
    assert find_tail(boat(10), 1, 80, 270) is None


@pytest.mark.parametrize("contrast", [2.2, 0.4])
def test_the_distance_to_the_wake_contradicts_a_wrong_speed(contrast):
    track = 192
    per_knot = 30.0  # so this wake begins where it does at 12 knots
    gap = 360 * np.sin(np.radians(track)), 360 * np.cos(np.radians(track))
    pixels = radar_sea(130, gap, contrast)
    look = pixels, 270, 270, 10, 130
    assert contradicts(*look, 12, per_knot, track) is None
    assert contradicts(*look, 14, per_knot, track) is None
    assert contradicts(*look, 3, per_knot, track).confidence > 0.7
    assert contradicts(*look, 25, per_knot, track).confidence > 0.7
    # Nothing is said without a wake, with it on the other side, or along the track.
    assert contradicts(*look, 25, -per_knot, track) is None
    assert contradicts(*look, 25, 8, track) is None
    assert contradicts(radar_sea(130, gap, 1), *look[1:], 25, per_knot, track) is None
