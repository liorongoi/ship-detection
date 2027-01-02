"""A made-up place for the geo-registration. The try of an installed copy uses it too."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import numpy as np
import rasterio
from PIL import Image as Picture
from rasterio.enums import Resampling
from rasterio.transform import from_origin
from rasterio.warp import reproject

from .conftest import TARGETS, large_sentinel2, save

EAST, NORTH = 120, -70  # metres that the image must be moved
SIDE, SPARE = 2400, 100  # pixels of the image, and how far the map reaches around it
CRS = "EPSG:32639"


def noise(rng, side, size):
    """Smooth hills of about `size` pixels, from 0 to 1."""
    small = rng.random((side // size + 2, side // size + 2), "float32")
    large = Picture.fromarray(small).resize((side, side), Picture.Resampling.BICUBIC)
    return np.clip(np.asarray(large), 0, 1)


def world(seed=7, sea=True):
    """Dark water, and land with fields and roads in it."""
    rng, side = np.random.default_rng(seed), SIDE + 2 * SPARE
    land = noise(rng, side, 300) > (0.5 if sea else -1)
    fields = np.round(noise(rng, side, 24) * 6) / 6
    return land, np.where(land, 1200 + 2500 * fields, 500).astype("float32")


def make_place(folder: Path, sea: bool = True, day: int = 21) -> SimpleNamespace:
    """A map, its coastline, heights, and an image that says it lies somewhere else.

    With the real coastline it must be without a sea, because all of it is land there.
    """
    land, ground = world(sea=sea)
    grid = from_origin(400000 - SPARE * 10, 1700000 + SPARE * 10, 10, 10)
    # Without any noise even the faintest edge counts, which no real map has.
    photo = ground / 16 + np.random.default_rng(2).normal(0, 2, ground.shape)
    colours = np.repeat(photo[None].clip(1, 255).astype("uint8"), 3, axis=0)
    about = {"driver": "GTiff", "crs": CRS, "transform": grid, "height": len(land),
             "width": len(land), "tiled": True, "compress": "deflate"}  # fmt: skip
    with rasterio.open(folder / "map.tif", "w", count=3, dtype="uint8", **about) as file:
        file.write(colours)
        file.build_overviews([4, 16], Resampling.average)
    with rasterio.open(folder / "wrong.tif", "w", count=3, dtype="uint8", **about) as file:
        file.write(np.repeat((world(8)[1][None] / 16).astype("uint8"), 3, axis=0))
    with rasterio.open(folder / "heights.tif", "w", count=1, dtype="float32", **about) as file:
        file.write(np.where(land, 300, 0).astype("float32"), 1)

    block = np.zeros((3600, 3600), "uint8")
    there = from_origin(48, 18, 3 / 3600, 3 / 3600)
    reproject(land.astype("uint8"), block, src_transform=grid, src_crs=CRS, dst_transform=there,
              dst_crs="EPSG:4326", resampling=Resampling.nearest)  # fmt: skip
    (folder / "land").mkdir()
    (folder / "land" / "blocks.json").write_text('["N15E048"]')
    with rasterio.open(
        folder / "land" / "N15E048.tif", "w", driver="GTiff", width=3600, height=3600, count=1,
        dtype="uint8", crs="EPSG:4326", transform=there, compress="deflate",
    ) as file:  # fmt: skip
        file.write(block, 1)

    image = large_sentinel2(folder / "images", day)
    row, column = SPARE - NORTH // 10, SPARE + EAST // 10
    seen = ground[row : row + SIDE, column : column + SIDE].copy()
    seen += np.random.default_rng(1).normal(0, 60, seen.shape)
    for x, y in TARGETS:
        seen[y, x] = 10000
    path = next(image.rglob("*_B04.jp2"))
    save(path, seen, 10, tiled=True, compress="deflate")
    return SimpleNamespace(folder=folder, image=image, land=folder / "land", grid=grid)
