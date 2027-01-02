import numpy as np
import pytest
import rasterio
from rasterio.control import GroundControlPoint
from visint_worker.geoid import sea_height
from visint_worker.picture import make_picture
from visint_worker.products import ProductError, recognise
from visint_worker.scenes import at_sea_level, footprint, open_scene
from visint_worker.tiling import Tile

from .conftest import make_sentinel1, ramp


def test_sentinel2_offset_and_coarse_bands(sentinel2):
    with open_scene(recognise(sentinel2)) as scene:
        pixels = scene.read(Tile(3, 5, 20))
    assert pixels.shape == (9, 20, 20)
    np.testing.assert_array_equal(pixels[0], ramp(60, 500)[5:25, 3:23])
    # A 20 m pixel covers two by two pixels of 10 m.
    rows, columns = np.arange(5, 25) // 2, np.arange(3, 23) // 2
    np.testing.assert_array_equal(pixels[3], ramp(30, 500)[np.ix_(rows, columns)])


def test_outside_the_image_is_zero(sentinel2):
    with open_scene(recognise(sentinel2)) as scene:
        pixels = scene.read(Tile(50, -10, 20))
    assert not pixels[:, :10].any() and not pixels[:, :, 10:].any()
    assert pixels[:, 10:, :10].all()


def test_landsat_bands_line_up_on_the_ground(landsat):
    with open_scene(recognise(landsat)) as scene:
        pixels = scene.read(Tile(0, 0, 40))
    np.testing.assert_array_equal(pixels[6], ramp(59, 6000)[:40, :40])
    # The 15 m grid starts 7.5 m inside the 30 m grid, so its first pixel centre is
    # at 15 m, on the edge between two 30 m pixels' halves: still the first one.
    centres = (np.arange(40) * 15 + 15) // 30
    np.testing.assert_array_equal(pixels[0], ramp(30, 6000)[np.ix_(centres, centres)])


def test_sentinel1_bright_point_lands_on_its_control_points(sentinel1, tmp_path):
    earlier = make_sentinel1(tmp_path / "earlier.SAFE", "2024-10-21T14:51:00")
    with open_scene(recognise(sentinel1), recognise(earlier)) as scene:
        pixels = scene.read(Tile(0, 0, max(scene.width, scene.height)))
        row, column = np.unravel_index(pixels[0].argmax(), pixels[0].shape)
        lon, lat = scene.lonlat(column + 0.5, row + 0.5)
        tile = Tile(0, 0, 64)
        np.testing.assert_array_equal(scene.complete(tile, scene.look(tile)), scene.read(tile))
    assert pixels.shape[0] == 4
    # Control points sit on pixel corners; the bright pixel's centre is half a pixel on. The sea
    # lies lower than they say, and the satellite was in the west.
    lower = sea_height(50, 15) / np.tan(np.radians(38)) / 10 * 9.3e-5
    assert lower < -1e-4
    assert lon == pytest.approx(50.0 + 100.5 * 9.3e-5 + 100.5 * 1e-5 + lower, abs=1e-4)
    assert lat == pytest.approx(15.0 - 100.5 * 9.0e-5 + 100.5 * 1e-5, abs=1e-4)


@pytest.mark.parametrize(
    ("start", "direction", "reason"),
    [
        ("2024-10-21T14:51:00", "ASCENDING", "other orbit direction"),
        ("2025-01-21T14:51:00", "DESCENDING", "not older"),
    ],
)
def test_unsuitable_earlier_image(sentinel1, tmp_path, start, direction, reason):
    other = make_sentinel1(tmp_path / "other.SAFE", start, direction)
    with pytest.raises(ProductError, match=reason):
        open_scene(recognise(sentinel1), recognise(other))


def test_footprints(sentinel1, sentinel2, landsat):
    for path in (sentinel1, sentinel2, landsat):
        ring = footprint(recognise(path))["coordinates"][0]
        assert ring[0] == ring[-1] and len(ring) == 5
        assert all(49.9 < lon < 50.2 and 14.8 < lat < 15.5 for lon, lat in ring)


@pytest.mark.parametrize("eastwards", [1, -1])
def test_radar_points_on_mountains_are_moved_to_sea_level(eastwards):
    """A 500 m mountain displaces points by 500 / tan(angle), away from the satellite."""
    width, degrees = 1000, 1e-4 * eastwards  # one 10 m pixel
    points, sea = [], []
    for row in (0, 500):
        for col in (0, 500, 1000):
            height = 500 if (row, col) == (500, 500) else 0
            shift = height / np.tan(np.radians(38)) / 10 * degrees
            sea.append((50 + col * degrees, 15 - row * 1e-4))
            points.append(GroundControlPoint(row, col, sea[-1][0] + shift, sea[-1][1], height))
    moved = at_sea_level(points, width, real=False)
    np.testing.assert_allclose([(p.x, p.y) for p in moved], sea, atol=1e-9)
    assert abs(points[4].x - sea[4][0]) > 60e-4


def test_the_height_of_the_sea_is_that_of_the_public_model():
    """Places with known heights: the lowest sea, the highest, the poles and the date line."""
    places = [(78.75, 4.75, -106.6), (56.5, 25.25, -25.6), (0, 90, 13.6), (100, -90, -29.5)]
    for lon, lat, height in places:
        assert sea_height(lon, lat) == pytest.approx(height, abs=1)
    assert sea_height(-180, 12.3) == pytest.approx(sea_height(180, 12.3))
    assert sea_height(-0.1, 50) == pytest.approx(sea_height(0.1, 50), abs=0.5)


@pytest.mark.parametrize("eastwards", [1, -1])
def test_a_low_sea_lies_nearer_to_the_satellite(eastwards):
    """Off Fujairah it is 25 m below height 0, so a radar draws it 25 / tan(angle) too far away."""
    width, degrees = 1000, 1e-4 * eastwards
    points = [
        GroundControlPoint(row, col, 56.5 + col * degrees, 25 - row * 1e-4, 0)
        for row in (0, 500)
        for col in (0, 500, 1000)
    ]
    moved = at_sea_level(points, width)
    for before, after, angle in zip(points, moved, (30, 38, 46) * 2, strict=True):
        pixels = -sea_height(before.x, before.y) / np.tan(np.radians(angle)) / 10
        assert 2 < pixels < 5
        assert (before.x - after.x) / degrees == pytest.approx(pixels)
        assert after.y == pytest.approx(before.y)


@pytest.mark.parametrize(
    ("image", "views"),
    [("sentinel1", {"vv", "vh"}), ("sentinel2", {"true", "nir"}), ("landsat", {"true", "nir"})],
)
def test_each_satellite_gets_its_pictures_for_the_map(image, views, tmp_path, request):
    """They need bands of their own, whatever the algorithm reads."""
    make_picture(recognise(request.getfixturevalue(image)), tmp_path / "pictures")
    files = {path.stem: path for path in (tmp_path / "pictures").glob("*.tif")}
    assert files.keys() == views
    for path in files.values():
        with rasterio.open(path) as file:
            assert file.read(1).any()
