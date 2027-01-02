"""Clouds, as the satellite's own product marks them (FLT-3, FLT-6).

A target can only be judged where the sea can be seen. The product's cloud map is coarse and
sometimes takes a bright target for a small cloud. So a detection counts as covered only if most
of the sea around it is covered too.
"""

from __future__ import annotations

import re

import numpy as np
from numpy.typing import NDArray
from pyproj import Transformer
from rasterio.enums import Resampling
from rasterio.errors import RasterioIOError
from rasterio.features import rasterize, shapes, sieve
from rasterio.transform import Affine, from_origin
from visint_contracts.detector import Satellite

from .products import Container, Product, ProductError, mask_outlines
from .rasters import open_raster
from .scenes import Scene

CELL_M = 60
AROUND_M = 500
COVERED = 0.6  # of the sea around a detection
NEAR_M = 1000
# Landsat quality bits: cirrus, and cloud with high confidence.
LANDSAT_THIN, LANDSAT_THICK = 1 << 2, 1 << 3


class Clouds:
    """`thick` hides targets and `thin` only blurs them. Both are on one 60 m grid."""

    def __init__(
        self,
        thick: NDArray[np.bool_],
        thin: NDArray[np.bool_],
        seen: NDArray[np.bool_],
        transform: Affine,
        scene: Scene,
    ) -> None:
        self.thick, self.thin, self.seen, self.transform = thick, thin, seen, transform
        self._to_degrees = Transformer.from_crs(scene.crs, "EPSG:4326", always_xy=True)
        self._scene = scene

    def _around(self, x: float, y: float, metres: float) -> tuple[slice, slice]:
        """The cells around a place that is given in pixels of the scene."""
        east, north = self._scene.transform * (x, y)
        column, row = ~self.transform * (east, north)
        reach = metres / CELL_M
        return (
            slice(max(0, int(row - reach)), max(0, int(row + reach) + 1)),
            slice(max(0, int(column - reach)), max(0, int(column + reach) + 1)),
        )

    def covers(self, x: float, y: float) -> bool:
        around = self.thick[self._around(x, y, AROUND_M)]
        return around.size > 0 and around.mean() >= COVERED

    def near(self, x: float, y: float) -> bool:
        place = self._around(x, y, NEAR_M)
        return bool(self.thick[place].any() or self.thin[place].any())

    def hide(self, left: float, top: float, right: float, bottom: float) -> bool:
        """Whether a part of the scene shows nothing but thick cloud (PER-11)."""
        c0, r0 = ~self.transform * (self._scene.transform * (left, top))
        c1, r1 = ~self.transform * (self._scene.transform * (right, bottom))
        rows = slice(max(0, int(r0)), max(0, int(np.ceil(r1))))
        columns = slice(max(0, int(c0)), max(0, int(np.ceil(c1))))
        part = self.thick[rows, columns] | ~self.seen[rows, columns]
        return part.size > 0 and bool(part.all())

    def share(self) -> float:
        """How much of what the satellite saw is hidden by thick cloud, from 0 to 1."""
        seen = int(self.seen.sum())
        return float((self.thick & self.seen).sum() / seen) if seen else 0.0

    def outline(self) -> dict:
        """Where thick cloud hides the sea, as coarse GeoJSON for the map."""
        step = 8  # about 500 m
        rows, columns = (n // step * step for n in self.thick.shape)
        cells = (self.thick & self.seen)[:rows, :columns]
        cells = cells.reshape(rows // step, step, columns // step, step).mean(axis=(1, 3)) >= 0.5
        cells = sieve(cells.astype("uint8"), 4)
        coarse = self.transform * Affine.scale(step)
        polygons = []
        for shape, _ in shapes(cells, mask=cells > 0, transform=coarse):
            polygons.append(
                [
                    [[round(v, 5) for v in self._to_degrees.transform(*p)] for p in ring]
                    for ring in shape["coordinates"]
                ]
            )
        return {"type": "MultiPolygon", "coordinates": polygons}


def read_clouds(product: Product, scene: Scene) -> Clouds | None:
    """None if the product brings no cloud map, and for radar, which sees through clouds."""
    if product.satellite == Satellite.SENTINEL_1 or not product.clouds:
        return None
    size = abs(scene.transform.a)
    width = int(np.ceil(scene.width * size / CELL_M))
    height = int(np.ceil(scene.height * size / CELL_M))
    grid = from_origin(scene.transform.c, scene.transform.f, CELL_M, CELL_M)
    try:
        if product.clouds.lower().endswith(".gml"):
            # These outlines are where the files say, and the scene may have been moved.
            unmoved = Affine.translation(*(-v for v in scene.moved)) * grid
            thick, thin = _polygons(product, product.clouds, unmoved, (height, width))
        else:
            thick, thin = _raster(product.clouds, product.satellite, (height, width))
        band = "B04" if product.satellite == Satellite.SENTINEL_2 else "B4"
        with open_raster(product.bands[band]) as source:
            seen = source.read(1, out_shape=(height, width), resampling=Resampling.nearest) > 0
    except RasterioIOError as error:
        raise ProductError(
            f"The cloud map of {product.name} cannot be read. Copy the product again."
        ) from error
    return Clouds(thick, thin, seen, grid, scene)


def _raster(path: str, satellite: Satellite, shape: tuple[int, int]) -> tuple[NDArray, NDArray]:
    with open_raster(path) as source:
        if satellite == Satellite.SENTINEL_2:  # layers: thick, cirrus, snow
            layers = source.read((1, 2), out_shape=(2, *shape), resampling=Resampling.nearest)
            return layers[0] > 0, layers[1] > 0
        bits = source.read(1, out_shape=shape, resampling=Resampling.nearest)
    seen = (bits & 1) == 0  # bit 0: outside the image
    return (bits & LANDSAT_THICK > 0) & seen, (bits & LANDSAT_THIN > 0) & seen


def _polygons(
    product: Product, path: str, grid: Affine, shape: tuple[int, int]
) -> tuple[NDArray, NDArray]:
    """Sentinel-2 products from before 2022 have outlines in the image's own map grid."""
    container = Container(product.path)
    [name] = container.find(re.escape(re.split(r"[/\\]", path)[-1]))
    found: dict[str, list] = {"OPAQUE": [], "CIRRUS": []}
    for _, kind, rings in mask_outlines(container, name):
        if kind in found:
            found[kind].append({"type": "Polygon", "coordinates": rings})
    layers = [
        rasterize(polygons, out_shape=shape, transform=grid, dtype="uint8")
        if polygons
        else np.zeros(shape, "uint8")
        for polygons in found.values()
    ]
    return layers[0] > 0, layers[1] > 0
