"""Reads pieces of a product as the pixel values that detectors get (PER-9).

Nothing here loads a whole image. Each scene has one pixel grid, in the UTM zone
of the image, and `read` returns any window of that grid with zeros where there
is no data.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from types import TracebackType
from typing import Self
from xml.etree.ElementTree import Element, SubElement, tostring

import numpy as np
import rasterio
from numpy.typing import NDArray
from pyproj import CRS, Transformer
from rasterio.control import GroundControlPoint
from rasterio.enums import Resampling
from rasterio.errors import RasterioIOError
from rasterio.transform import Affine
from rasterio.vrt import WarpedVRT
from rasterio.windows import Window
from visint_contracts.detector import Satellite

from .geoid import sea_height
from .land import METRES_PER_DEGREE
from .products import Product, ProductError
from .rasters import IMAGES, open_raster
from .tiling import Tile

Pixels = NDArray[np.float32]


def read_window(
    source: rasterio.DatasetReader, column: int, row: int, width: int, height: int
) -> NDArray:
    """Reads one band. Parts outside the image are zero."""
    result = np.zeros((height, width), dtype=source.dtypes[0])
    left, top = max(column, 0), max(row, 0)
    right, bottom = min(column + width, source.width), min(row + height, source.height)
    if right > left and bottom > top:
        window = Window(left, top, right - left, bottom - top)
        result[top - row : bottom - row, left - column : right - column] = source.read(
            1, window=window
        )
    return result


def read_coarse(
    source: rasterio.DatasetReader, factor: int, column: int, row: int, size: int
) -> NDArray:
    """Reads a band whose pixels are `factor` times larger, by nearest pixel."""
    if factor == 1:
        return read_window(source, column, row, size, size)
    first_column, first_row = column // factor, row // factor
    count = size // factor + 2
    coarse = read_window(source, first_column, first_row, count, count)
    rows = np.arange(row, row + size) // factor - first_row
    columns = np.arange(column, column + size) // factor - first_column
    return coarse[np.ix_(rows, columns)]


class Scene:
    """An open image. Use it in a `with` block."""

    satellite: Satellite
    width: int
    height: int
    transform: Affine
    crs: CRS
    bands: tuple[str, ...]

    def __init__(self) -> None:
        self._open: list[rasterio.DatasetReader] = []
        self.moved = (0.0, 0.0)  # on the grid

    def _source(self, path: str, formats: tuple[str, ...] = IMAGES) -> rasterio.DatasetReader:
        try:
            source = open_raster(path, formats)
        except RasterioIOError as error:
            self.close()
            raise ProductError(
                f"{path.rsplit('/', 1)[-1]} cannot be read. Copy the product again."
            ) from error
        self._open.append(source)
        return source

    def read(self, tile: Tile) -> Pixels:
        raise NotImplementedError

    def look(self, tile: Tile) -> Pixels:
        """Enough bands to see whether the tile is worth a full read."""
        return self.read(tile)

    def complete(self, tile: Tile, seen: Pixels) -> Pixels:
        """What `read` gives, without reading again what `look` already gave."""
        return seen

    def close(self) -> None:
        while self._open:
            self._open.pop().close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        self.close()

    def lonlat(self, column: float, row: float) -> tuple[float, float]:
        grid = self.transform  # always north up, so no rotation terms
        return self.to_degrees.transform(grid.a * column + grid.c, grid.e * row + grid.f)

    def pixel(self, lon: float, lat: float) -> tuple[float, float]:
        grid = self.transform
        x, y = self.to_degrees.transform(lon, lat, direction="INVERSE")
        return (x - grid.c) / grid.a, (y - grid.f) / grid.e

    def _set_grid(self, crs: CRS, transform: Affine, width: int, height: int) -> None:
        self.crs, self.transform = crs, transform
        self.width, self.height = width, height
        self.to_degrees = Transformer.from_crs(crs, "EPSG:4326", always_xy=True)

    def move(self, east_m: float, north_m: float) -> None:
        """Places the image where geo-registration found it. Its pixels stay as they are (GEO-4)."""
        lon, lat = self._middle()
        there = lon + east_m / _wide(lat), lat + north_m / METRES_PER_DEGREE
        x, y = self.to_degrees.transform((lon, there[0]), (lat, there[1]), direction="INVERSE")
        self.moved = (x[1] - x[0], y[1] - y[0])
        self.transform = Affine.translation(*self.moved) * self.transform

    def true_metres(self, x: float, y: float) -> tuple[float, float]:
        """A short way on the grid as metres to the east and the north, which `move` takes.

        The north of a grid is up to a few degrees beside the true one.
        """
        lon, lat = self._middle()
        grid = self.transform
        there = self.lonlat(self.width / 2 + x / grid.a, self.height / 2 + y / grid.e)
        return (there[0] - lon) * _wide(lat), (there[1] - lat) * METRES_PER_DEGREE

    def _middle(self) -> tuple[float, float]:
        return self.lonlat(self.width / 2, self.height / 2)


def _wide(lat: float) -> float:
    return METRES_PER_DEGREE * max(0.05, math.cos(math.radians(lat)))


class OpticalScene(Scene):
    """Shared by Sentinel-2 and Landsat, whose bands come in two pixel sizes."""

    every: tuple[str, ...]  # what is read if nobody asks for less
    finest: str  # its pixels are the grid of the scene

    def __init__(self, product: Product, bands: Sequence[str] | None = None) -> None:
        super().__init__()
        self.satellite, self.bands = product.satellite, tuple(bands or self.every)
        sources = {
            band: self._source(product.bands[band])
            for band in dict.fromkeys((self.finest, *self.bands))
        }
        fine = sources[self.finest]
        if fine.crs is None:
            self.close()
            raise ProductError(f"{product.name} has no map position.")
        self._set_grid(CRS.from_user_input(fine.crs), fine.transform, fine.width, fine.height)
        self._fine = fine.transform
        self._bands = [
            (sources[band], round(sources[band].transform.a / fine.transform.a))
            for band in self.bands
        ]

    def raw(self, tile: Tile) -> NDArray:
        return np.stack(
            [
                read_coarse(source, factor, tile.column, tile.row, tile.size)
                for source, factor in self._bands
            ]
        )


class Sentinel2Scene(OpticalScene):
    every = ("B04", "B03", "B02", "B05", "B06", "B07", "B08", "B11", "B12")
    finest = "B04"

    def __init__(self, product: Product, bands: Sequence[str] | None = None) -> None:
        super().__init__(product, bands)
        self._offset = -product.offset

    def read(self, tile: Tile) -> Pixels:
        pixels = self.raw(tile)
        if self._offset:
            # Remove the brightness offset of newer products, as the published
            # recipe does (DET-3). A valid pixel never becomes 0, which means "no data".
            valid = pixels > 0
            pixels = np.clip(pixels, self._offset, None) - self._offset
            pixels[(pixels == 0) & valid] = 1
        return pixels.astype(np.float32)


class LandsatScene(OpticalScene):
    """The panchromatic band has 15 m pixels and the others 30 m."""

    every = ("B2", "B3", "B4", "B5", "B6", "B7", "B8")
    finest = "B8"

    def __init__(self, product: Product, bands: Sequence[str] | None = None) -> None:
        super().__init__(product, bands)
        # The 30 m bands start half a 30 m pixel further out than the 15 m band,
        # so their pixels do not line up with it exactly.
        fine = self._fine
        self._shift = []
        for source, _ in self._bands:
            coarse = source.transform
            self._shift.append(
                (round((fine.c - coarse.c) / fine.a, 3), round((fine.f - coarse.f) / fine.e, 3))
            )

    def raw(self, tile: Tile) -> NDArray:
        layers = []
        for (source, factor), (dx, dy) in zip(self._bands, self._shift, strict=True):
            columns = np.floor((np.arange(tile.size) + tile.column + 0.5 + dx) / factor).astype(int)
            rows = np.floor((np.arange(tile.size) + tile.row + 0.5 + dy) / factor).astype(int)
            block = read_window(
                source,
                columns[0],
                rows[0],
                columns[-1] - columns[0] + 1,
                rows[-1] - rows[0] + 1,
            )
            layers.append(block[np.ix_(rows - rows[0], columns - columns[0])])
        return np.stack(layers)

    def read(self, tile: Tile) -> Pixels:
        return self.raw(tile).astype(np.float32)


def utm_zone(lon: float, lat: float) -> CRS:
    return CRS.from_epsg((32600 if lat >= 0 else 32700) + min(int((lon + 180) // 6) + 1, 60))


def at_sea_level(
    points: list[GroundControlPoint], width: int, real: bool = True
) -> list[GroundControlPoint]:
    """Moves control points to where the sea would be.

    The points of a radar product follow the terrain. On a mountain they are off to
    the side of the sea-level position by height / tan(incidence angle), away from
    the satellite. A coast with mountains behind it then pulls nearby targets as much
    as several hundred metres out of place, because points are 20 km apart.

    The heights count from the ellipsoid, and a product gives the sea height 0. The real sea lies up
    to 107 m below it or 85 m above it, which moves everything by about as much. `real` is for
    images that the app placed before it knew this.
    """
    lines: dict[float, list[GroundControlPoint]] = {}
    for point in points:
        lines.setdefault(point.row, []).append(point)
    moved = []
    for line in lines.values():
        line.sort(key=lambda p: p.col)
        first, last = line[0], line[-1]
        span = last.col - first.col
        if not span:
            return points
        # Degrees across one 10 m pixel. Columns run away from the satellite.
        step_x, step_y = (last.x - first.x) / span, (last.y - first.y) / span
        for p in line:
            # The incidence angle of IW products grows from about 30 to 46 degrees.
            angle = np.radians(30 + 16 * p.col / width)
            sea = sea_height(p.x, p.y) if real else 0
            columns = ((p.z or 0) - sea) / np.tan(angle) / 10
            moved.append(
                GroundControlPoint(
                    row=p.row, col=p.col, x=p.x - columns * step_x, y=p.y - columns * step_y, z=0
                )
            )
    return moved


class Sentinel1Scene(Scene):
    """Radar image, with an earlier image of the same place if there is one.

    The product has no map grid, only control points. As in the published pipeline,
    GDAL first bends each band to a UTM grid of its own through those points, and
    then moves it to the exact 10 m grid shared by all bands.
    """

    satellite = Satellite.SENTINEL_1
    pixel_m = 10.0
    every = ("VV", "VH")

    def __init__(
        self,
        product: Product,
        earlier: Product | None = None,
        bands: Sequence[str] | None = None,
    ) -> None:
        super().__init__()
        self.bands = tuple(bands or self.every)
        self._real_sea = product.sea_level
        first = self._source(product.bands["VV"])
        points, crs = first.gcps
        if not points or crs is None:
            self.close()
            raise ProductError(f"{product.name} has no control points to place it on the map.")
        lons, lats = [p.x for p in points], [p.y for p in points]
        zone = utm_zone((min(lons) + max(lons)) / 2, (min(lats) + max(lats)) / 2)
        bent = self._bend(first, zone)
        left = np.floor(bent.bounds.left / self.pixel_m) * self.pixel_m
        top = np.ceil(bent.bounds.top / self.pixel_m) * self.pixel_m
        self._set_grid(
            zone,
            Affine(self.pixel_m, 0, left, 0, -self.pixel_m, top),
            int(np.ceil((bent.bounds.right - left) / self.pixel_m)),
            int(np.ceil((top - bent.bounds.bottom) / self.pixel_m)),
        )
        if self.width * self.height > 4 * first.width * first.height:
            self.close()
            # The box around a real image has at most twice its pixels.
            raise ProductError(f"{product.name} covers more than a Sentinel-1 image can.")
        self.has_earlier = earlier is not None
        self._warped = [
            self._align(
                bent
                if image is product and band == "VV"
                else self._bend(self._source(image.bands[band]), zone)
            )
            for image in (product, earlier)
            if image is not None
            for band in self.bands
        ]

    def _bend(self, source: rasterio.DatasetReader, zone: CRS) -> WarpedVRT:
        points, crs = source.gcps
        if not points or crs is None:
            self.close()
            raise ProductError("A Sentinel-1 band has no control points.")
        source = self._with_points(source, at_sea_level(points, source.width, self._real_sea), crs)
        # Do not pass a grid or a source projection here: rasterio then ignores the
        # control points without a word. -1 selects a thin plate spline, which
        # passes through every control point.
        with rasterio.Env():
            bent = WarpedVRT(
                source, crs=zone.to_wkt(), resampling=Resampling.cubic, MAX_GCP_ORDER="-1"
            )
        # Closed before the file it reads, because the list is emptied from the end.
        self._open.append(bent)
        return bent

    def _with_points(
        self, source: rasterio.DatasetReader, points: list[GroundControlPoint], crs: CRS
    ) -> rasterio.DatasetReader:
        """The same image with other control points, as a small description in memory."""
        root = Element("VRTDataset", rasterXSize=str(source.width), rasterYSize=str(source.height))
        gcps = SubElement(root, "GCPList", Projection=crs.to_wkt())
        gcps.set("dataAxisToSRSAxisMapping", "2,1")
        for number, p in enumerate(points):
            place = {"Pixel": p.col, "Line": p.row, "X": p.x, "Y": p.y, "Z": p.z}
            SubElement(gcps, "GCP", Id=str(number), **{k: repr(float(v)) for k, v in place.items()})
        band = SubElement(root, "VRTRasterBand", dataType="UInt16", band="1")
        SubElement(band, "NoDataValue").text = "0"
        simple = SubElement(band, "SimpleSource")
        # The prefix makes GDAL read it as a TIFF again, and as nothing else.
        SubElement(simple, "SourceFilename", relativeToVRT="0").text = f"GTIFF_DIR:1:{source.name}"
        SubElement(simple, "SourceBand").text = "1"
        return self._source(tostring(root, encoding="unicode"), ("VRT",))

    def _align(self, bent: WarpedVRT) -> WarpedVRT:
        aligned = WarpedVRT(
            bent,
            crs=self.crs.to_wkt(),
            transform=self.transform,
            width=self.width,
            height=self.height,
            resampling=Resampling.cubic,
        )
        self._open.append(aligned)
        return aligned

    def _read(self, tile: Tile, bands: list[WarpedVRT]) -> Pixels:
        return np.stack(
            [read_window(band, tile.column, tile.row, tile.size, tile.size) for band in bands]
        ).astype(np.float32)

    def read(self, tile: Tile) -> Pixels:
        return self._read(tile, self._warped)

    def look(self, tile: Tile) -> Pixels:
        return self._read(tile, self._warped[: len(self.bands)])

    def complete(self, tile: Tile, seen: Pixels) -> Pixels:
        if not self.has_earlier:
            return seen
        return np.concatenate([seen, self._read(tile, self._warped[len(self.bands) :])])


def open_scene(
    product: Product,
    earlier: Product | None = None,
    bands: Sequence[str] | None = None,
    move: Sequence[float] = (0, 0),
) -> Scene:
    """`bands` are those to read, in this order. Without them, the usual ones are read. `move` is
    how far the image lies from where its files say, in metres to the east and to the north."""
    scene = _opened(product, earlier, bands)
    if any(move):
        scene.move(*move)
    return scene


def _opened(product: Product, earlier: Product | None, bands: Sequence[str] | None) -> Scene:
    if product.satellite == Satellite.SENTINEL_1:
        if earlier is not None:
            if earlier.satellite != Satellite.SENTINEL_1:
                raise ProductError("The earlier image must also be from Sentinel-1.")
            if earlier.orbit_direction != product.orbit_direction:
                raise ProductError("The earlier image was taken in the other orbit direction.")
            if earlier.time >= product.time:
                raise ProductError("The earlier image is not older than the image to process.")
        return Sentinel1Scene(product, earlier, bands)
    if product.satellite == Satellite.SENTINEL_2:
        return Sentinel2Scene(product, bands)
    return LandsatScene(product, bands)


def footprint(product: Product) -> dict:
    """The outline of the image as a GeoJSON polygon, read without loading pixels."""
    path = product.bands[
        {Satellite.SENTINEL_1: "VV", Satellite.SENTINEL_2: "B04"}.get(product.satellite, "B8")
    ]
    try:
        with open_raster(path) as source:
            return outline(source, product.name)
    except RasterioIOError as error:
        raise ProductError(f"{product.name} cannot be read. Copy the product again.") from error


def outline(source: rasterio.DatasetReader, name: str) -> dict:
    """Where an open image lies, as a GeoJSON polygon."""
    points, crs = source.gcps
    if points and crs is not None:
        spots = {(p.row, p.col): (p.x, p.y) for p in points}
        rows, columns = sorted({r for r, _ in spots}), sorted({c for _, c in spots})
        corners = [
            spots.get((r, c))
            for r, c in (
                (rows[0], columns[0]),
                (rows[0], columns[-1]),
                (rows[-1], columns[-1]),
                (rows[-1], columns[0]),
            )
        ]
        if None in corners:
            raise ProductError(f"{name} has an incomplete set of control points.")
        ring = [(x, y) for x, y in corners]
    else:
        if source.crs is None:
            raise ProductError(f"{name} has no map position.")
        crs, (left, bottom, right, top) = source.crs, source.bounds
        ring = [(left, top), (right, top), (right, bottom), (left, bottom)]
    to_degrees = Transformer.from_crs(crs, "EPSG:4326", always_xy=True)
    corners = [[round(v, 6) for v in to_degrees.transform(x, y)] for x, y in ring]
    if not all(abs(x) <= 360 and abs(y) <= 90 for x, y in corners):  # also if it is no number
        raise ProductError(f"{name} has no map position.")
    return {"type": "Polygon", "coordinates": [[*corners, corners[0]]]}
