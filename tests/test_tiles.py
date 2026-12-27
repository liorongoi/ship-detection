"""How the map shows the pictures: smooth, and stretched when the operator asks for it."""

import io
import re
from pathlib import Path

import numpy as np
import pytest
import rasterio
from PIL import Image
from rasterio.transform import from_origin
from visint_service import tiles

SIDE = 256
ZOOM = 12
METRES = 2 * tiles.HALF / 2**ZOOM  # of one tile


def _picture(path: Path, pixels: np.ndarray, metres: float = METRES / 128) -> Path:
    """Its corner lies on the corner of the tile 2048, 2047."""
    pixels = pixels if pixels.ndim == 3 else pixels[None]
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        dtype="uint8",
        crs="EPSG:3857",
        count=len(pixels),
        width=pixels.shape[2],
        height=pixels.shape[1],
        transform=from_origin(0, METRES, metres, metres),
    ) as target:
        target.write(pixels.astype(np.uint8))
        target.write_mask(np.full(pixels.shape[1:], 255, np.uint8))
    return path


def _tile(path: Path, x: int, y: int, stretch: str | None = None) -> np.ndarray:
    content = tiles.piece(path, ZOOM, 2048 + x, 2047 + y, stretch)
    assert content
    return np.asarray(Image.open(io.BytesIO(content)).convert("RGBA")).astype(int)


def _degrees(metres: float) -> float:
    return metres / tiles.HALF * 180


def test_enlarged_picture_is_smooth_also_between_tiles(tmp_path):
    ramp = np.tile(np.arange(SIDE), (SIDE, 1))  # one step brighter with each pixel
    path = _picture(tmp_path / "ramp.tif", ramp)
    row = np.concatenate([_tile(path, x, 0)[200, :, 0] for x in (0, 1)])
    assert np.abs(row - (np.arange(1024) + 0.5) / 4).max() < 4  # WebP is not exact
    path = _picture(tmp_path / "turned.tif", ramp.T)
    column = np.concatenate([_tile(path, 0, y)[:, 200, 0] for y in (0, 1)])
    assert np.abs(column - (np.arange(1024) + 0.5) / 4).max() < 4


@pytest.mark.parametrize("shape", [(1, 1), (3, 200), (200, 1)])
def test_tiny_pictures_are_shown(tmp_path, shape):
    tile = _tile(_picture(tmp_path / "p.tif", np.full(shape, 90)), 0, 0)
    assert (tile[..., 3] > 0).sum() == min(512, shape[0] * 4) * min(512, shape[1] * 4)


def test_auto_makes_a_target_stand_out_and_keeps_the_sea_calm(tmp_path):
    sea = np.random.default_rng(1).normal(50, 3, (SIDE, SIDE))
    sea[100:103, 100:106] = 130
    path = _picture(tmp_path / "sea.tif", sea)
    words = tiles.levels(path, 0, 0, _degrees(2 * METRES), _degrees(METRES))
    assert words and re.fullmatch(tiles.STRETCH, words)
    plain, best = _tile(path, 0, 0)[..., 0], _tile(path, 0, 0, words)[..., 0]
    assert best.max() - np.median(best) > 1.8 * (plain.max() - np.median(plain))
    assert best.std() < 40
    assert 40 < np.median(best) < 120  # neither black nor grey fog


def test_auto_looks_only_at_the_part_in_sight(tmp_path):
    both = np.full((SIDE, SIDE), 40)
    both[:, 128:] = np.random.default_rng(1).integers(150, 250, (SIDE, 128))
    path = _picture(tmp_path / "coast.tif", both)
    north = _degrees(METRES)
    sea, land = (
        tiles.levels(path, _degrees(a * METRES), 0, _degrees(b * METRES), north)
        for a, b in ((0, 0.9), (1.1, 2))
    )
    assert int(sea.split("-")[0]) < 40 and int(re.split("[-@]", sea)[1]) < 100
    assert int(land.split("-")[0]) > 100
    assert tiles.levels(path, 100, 0, 101, 1) is None


def test_auto_shows_blue_sea_as_blue(tmp_path):
    noise = np.random.default_rng(1).normal(0, 1, (3, SIDE, SIDE))
    path = _picture(tmp_path / "sea.tif", noise + np.array([25, 45, 75])[:, None, None])
    words = tiles.levels(path, 0, 0, _degrees(METRES), _degrees(METRES))
    red, green, blue = np.median(_tile(path, 0, 0, words)[..., :3], axis=(0, 1))
    assert 30 < red < green < blue < 160
