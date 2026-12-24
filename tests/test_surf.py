import json

import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin
from shipdet_contracts.detector import Satellite
from shipdet_worker.land import LandMap
from shipdet_worker.surf import Line, Shore, is_wave, line_at, shore_near

S1, S2 = Satellite.SENTINEL_1, Satellite.SENTINEL_2
BEACH = Shore(200, 20)


@pytest.fixture
def land(tmp_path):
    """A straight beach along the meridian of 34.8 degrees, land to the east."""
    (tmp_path / "blocks.json").write_text(json.dumps(["N30E033", "N30E030"]))
    size = 9000
    ground = np.zeros((size, size), "uint8")
    ground[:, round(1.8 * size / 3) :] = 1
    with rasterio.open(
        tmp_path / "N30E033.tif", "w", driver="GTiff", width=size, height=size, count=1,
        dtype="uint8", crs="EPSG:4326", transform=from_origin(33, 33, 3 / size, 3 / size),
        compress="deflate",
    ) as file:  # fmt: skip
        file.write(ground, 1)
    made = LandMap(tmp_path)
    yield made
    made.close()


def picture(*lines, size=96):
    """Sea with bright lines: middle, length and width in pixels, direction, and bend."""
    rng = np.random.default_rng(1)
    pixels = rng.normal(500, 10, (size, size)).astype("float32")
    rows, columns = np.mgrid[:size, :size]
    for column, row, length, width, direction, bend in lines:
        angle = np.radians(direction)
        east, north = columns - column, row - rows
        along = east * np.sin(angle) + north * np.cos(angle)
        across = east * np.cos(angle) - north * np.sin(angle) - bend * (along**2) / length
        pixels[(abs(along) <= length / 2) & (abs(across) <= width / 2)] = 1500
    return pixels


SEA = np.zeros((96, 96), bool)


def test_the_shore_and_its_direction_are_found(land):
    shore = shore_near(land, 34.796, 31.5)
    assert 330 < shore.distance_m < 440
    assert min(shore.direction, 180 - shore.direction) < 5
    assert shore_near(land, 34.7, 31.5) is None  # 9 km out
    assert shore_near(land, 40.0, 31.5) is None  # not known


def test_a_bright_shape_is_measured():
    line = line_at(picture((48, 48, 40, 3, 20, 0)), SEA, 10)
    assert line.length_m == pytest.approx(400, abs=40)
    assert line.width_m == pytest.approx(30, abs=10)
    assert line.direction == pytest.approx(20, abs=3)
    assert line.bend < 0.03 and line.beside == 0
    bent = line_at(picture((48, 48, 40, 3, 20, 0.8)), SEA, 10)
    assert bent.bend > 0.12
    many = line_at(picture(*((48 + 12 * n, 48, 25, 2, 20, 0) for n in (-2, -1, 0, 1))), SEA, 10)
    assert many.beside == 3
    assert line_at(picture(), SEA, 10) is None or line_at(picture(), SEA, 10).length_m < 60


@pytest.mark.parametrize(
    ("satellite", "score", "shore", "line", "wave"),
    [
        (S2, 0.92, BEACH, Line(300, 20, 25, 0, 0), True),  # thin
        (S2, 0.92, BEACH, Line(150, 40, 25, 0.15, 0), True),  # bent
        (S2, 0.92, BEACH, Line(150, 40, 25, 0, 2), True),  # several
        (S2, 0.92, BEACH, Line(150, 40, 25, 0, 0), False),
        (S2, 0.92, BEACH, Line(300, 20, 100, 0, 3), False),  # comes from the sea
        (S2, 0.99, BEACH, Line(300, 32, 20, 0, 1), False),  # a ship at a quay
        (S2, 0.99, BEACH, Line(700, 30, 20, 0, 0), True),  # no ship is so long
        (S2, 0.85, BEACH, None, True),  # so close to the shore that is too doubtful
        (S2, 0.85, Shore(200, None), None, False),  # in a harbour
        (S2, 0.85, Shore(600, 20), None, False),
        (S1, 0.87, Shore(200, 20), Line(60, 30, 20, 0, 0), False),
    ],
)
def test_waves_and_ships(satellite, score, shore, line, wave):
    assert is_wave(satellite, score, shore, line) is wave
