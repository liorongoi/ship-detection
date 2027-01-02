"""Measures how far an image lies from its right place on the map (GEO-1 to GEO-4).

`plan` chooses places in the image that are worth a comparison: coasts first, because that is where
targets are. The service then fetches the map there, and the heights. `fit` looks for the one
shift at which the edges of the image and of the map agree best, and then checks it at places that
did not take part.

The comparison is the one of the georeg library: channel features of orientated gradients (CFOG,
Ye et al., IEEE TGRS 2019). Each pixel is described by how strong the edges are in nine directions,
whichever side is brighter, so that a radar image can be compared with a photo. One place may
show only a straight coast, which says nothing about a shift along itself. So the places are not
judged one by one: their scores are added up first.

A radar draws high ground nearer to the satellite. With heights, each pixel of the land is read
from where the radar put it, and only the shift is left. Without them, only the coast counts.
"""

from __future__ import annotations

import io
import json
import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np
import rasterio
import torch
import torch.nn.functional as F
from numpy.typing import NDArray
from PIL import Image
from pyproj import Transformer
from rasterio.enums import Resampling
from rasterio.errors import RasterioError
from rasterio.transform import Affine, from_origin
from rasterio.warp import reproject, transform_bounds
from visint_contracts.detector import Satellite

from .land import LandMap
from .priority import lower_priority
from .products import Product, ProductError, recognise
from .rasters import open_raster
from .scenes import Scene, open_scene
from .tiling import Tile

PIXEL = 10.0  # metres on the ground
SIDE = 256  # pixels of a place
REACH = 60  # pixels to each side in which the shift is looked for
MARGIN = 6  # pixels of water beside the coast that still count
MOST_PLACES, LEAST_CHECKS = 60, 5
LEAST_PLACES = 3 * LEAST_CHECKS  # as every third place is a check
WAYS = 9  # directions of an edge, over half a turn
SOFT = {Satellite.SENTINEL_1: 2.0}  # the blur before the comparison, in pixels, for the speckle
CLEAR = 8.0  # the peak of all places together, in standard deviations of the rest
RIVAL = 0.9  # a second peak at one place must stay below this share of the best
PICTURES, SQUARES = 3, 8
BAND = {Satellite.SENTINEL_1: "VV", Satellite.SENTINEL_2: "B04"}  # and B8 of Landsat
MAPS = ("GTiff", "JPEG", "PNG", "WEBP")
HEIGHTS = ("GTiff", "DTED", "SRTMHGT")
Box = tuple[float, float, float, float]


@dataclass(frozen=True)
class Place:
    """A square of the map grid of the image, by its upper left corner."""

    left: float
    top: float
    coast: bool

    def grid(self, more: int = 0) -> Affine:
        return from_origin(self.left - more * PIXEL, self.top + more * PIXEL, PIXEL, PIXEL)

    def bounds(self, more: int = 0) -> Box:
        far = more * PIXEL
        side = SIDE * PIXEL
        return (self.left - far, self.top - side - far, self.left + side + far, self.top + far)


def _open(product: Product) -> Scene:
    return open_scene(product, bands=(BAND.get(product.satellite, "B8"),))


# ---- where to compare ----


def choose(scene: Scene, land: LandMap, heights: bool) -> list[Place]:
    """Places with coast, and with land if that can be used, spread over the image."""
    side = SIDE * PIXEL
    grid = scene.transform
    wide, high = scene.width * grid.a, -scene.height * grid.e
    found: list[tuple[int, float, Place]] = []
    for row in range(int(high // side)):
        for column in range(int(wide // side)):
            left, top = grid.c + column * side, grid.f - row * side
            lon, lat = scene.to_degrees.transform(left + side / 2, top - side / 2)
            place = Place(left, top, False)
            west, _, east, _ = scene.to_degrees.transform_bounds(*place.bounds(REACH + 4))
            if west > east:
                continue  # over the date line, where no map goes on
            try:
                share = float(land.grid(lon, lat, side / 2, 80.0).mean())
            except KeyError:
                continue
            coast = 0.08 < share < 0.92
            if coast or (share >= 0.92 and heights):
                found.append((0 if coast else 1, abs(share - 0.5), replace(place, coast=coast)))
    # The best of each part of the image first, then the second best, and so on.
    parts: dict[tuple[int, int], list] = {}
    for one in sorted(found, key=lambda f: f[:2]):
        part = (int((one[2].left - grid.c) / wide * 8), int((grid.f - one[2].top) / high * 8))
        parts.setdefault(part, []).append(one)
    order = sorted(
        (kind, turn, part, place.left, place)
        for part, its in parts.items()
        for turn, (kind, _, place) in enumerate(its)
    )
    chosen = []
    for *_, place in order:
        if len(chosen) == MOST_PLACES:
            break
        if _filled(scene, place):
            chosen.append(place)
    return chosen


def _filled(scene: Scene, place: Place) -> bool:
    """Whether the image shows this place at all. The corners tell, as its edge is straight."""
    left, bottom, right, top = place.bounds()
    grid = scene.transform
    for x in (left, right):
        for y in (bottom, top):
            tile = Tile(int((x - grid.c) / grid.a) - 4, int((y - grid.f) / grid.e) - 4, 8)
            if not scene.read(tile).any():
                return False
    return True


# ---- what the image shows there ----


class Lean:
    """How a radar moves high ground: metres for each metre of height, towards the satellite."""

    def __init__(self, product: Product, scene: Scene) -> None:
        with open_raster(product.bands["VV"]) as source:
            points, crs = source.gcps
            width = source.width
        self._wide = width * PIXEL
        to_grid = Transformer.from_crs(crs, scene.crs, always_xy=True)
        x, y = to_grid.transform([p.x for p in points], [p.y for p in points])
        # Control points follow the land, but a plane through all of them hardly does.
        side = np.stack([x, y, np.ones(len(points))], axis=1).astype(float)
        self._middle = side.mean(axis=0) * (1, 1, 0)
        columns = np.array([p.col for p in points]) / width
        self._plane = np.linalg.lstsq(side - self._middle, columns, rcond=None)[0]
        across = self._plane[:2] / np.hypot(*self._plane[:2])
        self._east, self._north = float(-across[0]), float(-across[1])

    def at(self, x: float, y: float) -> tuple[float, float]:
        share = float(self._plane @ (np.array([x, y, 1.0]) - self._middle))
        metres = 1 / math.tan(incidence(min(1.0, max(0.0, share)), self._wide))
        return self._east * metres, self._north * metres


def incidence(share: float, wide: float) -> float:
    """The angle at which the radar looks down at a place, in radians.

    `share` is how far across the image the place is, from the side of the satellite, and `wide`
    how many metres the image is wide. It follows from the round earth and an orbit 700 km high,
    with 30.5 degrees at the near edge of an IW product.
    """
    earth, orbit = 6_371_000, 700_000
    angles = np.radians(np.linspace(25, 55, 301))
    turned = angles - np.arcsin(earth / (earth + orbit) * np.sin(angles))
    near = np.interp(math.radians(30.5), angles, turned)
    return float(np.interp(near + share * wide / earth, turned, angles))


def see(
    scene: Scene,
    place: Place,
    heights: NDArray | None = None,
    lean: tuple[float, float] = (0, 0),
    shift: tuple[float, float] = (0, 0),
) -> NDArray[np.float32]:
    """The image at a place on the map, if it lies `shift` metres from where it says."""
    half = PIXEL / 2
    ways = np.arange(SIDE) * PIXEL + half
    x = np.broadcast_to(place.left + ways, (SIDE, SIDE)) - shift[0]
    y = np.broadcast_to((place.top - ways)[:, None], (SIDE, SIDE)) - shift[1]
    if heights is not None:
        x, y = x + heights * lean[0], y + heights * lean[1]
    grid = scene.transform
    columns, rows = (x - grid.c) / grid.a - 0.5, (y - grid.f) / grid.e - 0.5
    left, top = math.floor(columns.min()) - 1, math.floor(rows.min()) - 1
    size = math.ceil(max(columns.max() - left, rows.max() - top)) + 2
    seen = torch.from_numpy(scene.read(Tile(left, top, size))[0])
    at = np.stack([(columns - left) * 2 / (size - 1) - 1, (rows - top) * 2 / (size - 1) - 1], -1)
    return F.grid_sample(
        seen[None, None], torch.from_numpy(at.astype(np.float32))[None], align_corners=True
    )[0, 0].numpy()


# ---- what the map shows there ----


class Pieces:
    """The pieces of a map or of heights, or whole files, put together for each place."""

    def __init__(self, about: dict, crs: object, bands: int) -> None:
        self._crs, self._bands = crs, bands
        self._formats = HEIGHTS if bands == 1 else MAPS
        self.found = False  # whether there was anything at any place
        self._pieces: list[tuple[dict, Box]] = []
        self._files: list[tuple[Path, Box]] = []
        for piece in about.get("pieces", []):
            box = self._box_of(piece)
            if box:
                self._pieces.append((piece, box))
        for path in about.get("files", []):
            try:
                with open_raster(path, self._formats, most_bands=16) as source:
                    picture = source.count > 1 or source.dtypes[0] == "uint8"
                    if source.crs and not (bands == 1 and picture):
                        box = transform_bounds(source.crs, "EPSG:4326", *source.bounds)
                        self._files.append((Path(path), box))
            except RasterioError:
                continue  # one bad file in a folder is only less to compare
        self._to_degrees = Transformer.from_crs(crs, "EPSG:4326", always_xy=True)

    @staticmethod
    def _box_of(piece: dict) -> Box | None:
        if not piece["width"]:  # the file says itself where it lies
            try:
                with open_raster(piece["path"], ("GTiff",)) as source:
                    return transform_bounds(source.crs, "EPSG:4326", *source.bounds)
            except RasterioError:
                return None
        left, top = piece["left"], piece["top"]
        right = left + piece["width"] * piece["pixel_x"]
        bottom = top - piece["height"] * piece["pixel_y"]
        return transform_bounds(piece["crs"], "EPSG:4326", left, bottom, right, top)

    def at(self, place: Place, more: int = 0) -> NDArray[np.float32]:
        """Bands, rows, columns. NaN where there is nothing."""
        side = SIDE + 2 * more
        result = np.full((self._bands, side, side), np.nan, np.float32)
        west, south, east, north = self._to_degrees.transform_bounds(*place.bounds(more))
        grid = place.grid(more)
        for about, box in [*self._files, *self._pieces]:
            if box[0] > east or box[2] < west or box[1] > north or box[3] < south:
                continue
            path = about if isinstance(about, Path) else about["path"]
            try:
                with open_raster(path, self._formats, most_bands=16) as source:
                    pixels, place_of, crs = self._part(
                        source, None if isinstance(about, Path) else about,
                        (west, south, east, north),
                    )  # fmt: skip
            except RasterioError:
                continue
            new = np.full_like(result, np.nan)
            finer = _metres(place_of, crs, (south + north) / 2) < PIXEL * 0.7
            reproject(
                pixels, new, src_transform=place_of, src_crs=crs, dst_transform=grid,
                dst_crs=self._crs, src_nodata=np.nan, dst_nodata=np.nan,
                resampling=Resampling.average if finer else Resampling.bilinear,
            )  # fmt: skip
            result = np.where(np.isnan(result), new, result)
        self.found |= bool(np.isfinite(result).any())
        return result

    def _part(
        self, source: rasterio.DatasetReader, piece: dict | None, box: Box
    ) -> tuple[NDArray[np.float32], Affine, object]:
        """What is needed of a file, no finer than is worth it."""
        place, crs = source.transform, source.crs
        if piece and piece["width"] and (crs is None or self._bands > 1):
            # Where it lies is known from the question. Pictures do not say it themselves.
            across = piece["width"] * piece["pixel_x"] / source.width
            down = piece["height"] * piece["pixel_y"] / source.height
            place, crs = from_origin(piece["left"], piece["top"], across, down), piece["crs"]
        if crs is None:
            raise RasterioError("no place on the map")
        left, bottom, right, top = transform_bounds("EPSG:4326", crs, *box)
        spare = 3 * max(abs(place.a), abs(place.e))
        window = rasterio.windows.from_bounds(
            left - spare, bottom - spare, right + spare, top + spare, place
        )
        window = window.round_offsets().round_lengths()
        window = window.intersection(rasterio.windows.Window(0, 0, source.width, source.height))
        shrink = max(1.0, 0.5 * PIXEL / _metres(place, crs, (box[1] + box[3]) / 2))
        shape = (max(1, round(window.height / shrink)), max(1, round(window.width / shrink)))
        colours = list(range(1, min(self._bands, source.count) + 1))
        if self._bands == 3 and source.count < 3:
            colours = [1]
        pixels = source.read(
            colours, window=window, out_shape=(len(colours), *shape),
            resampling=Resampling.average if shrink > 1 else Resampling.nearest,
        ).astype(np.float32)  # fmt: skip
        known = source.read_masks(1, window=window, out_shape=shape)
        if source.count in (2, 4) and self._bands == 3:
            known = np.minimum(known, source.read(source.count, window=window, out_shape=shape))
        pixels[:, known < 128] = np.nan
        if self._bands == 1:
            pixels[(pixels < -500) | (pixels > 9000)] = np.nan  # what some files use for "none"
        if len(pixels) < self._bands:
            pixels = np.repeat(pixels, self._bands, axis=0)
        inside = place @ Affine.translation(window.col_off, window.row_off)
        inside @= Affine.scale(window.width / shape[1], window.height / shape[0])
        return pixels, inside, crs


def _metres(place: Affine, crs: object, lat: float) -> float:
    """The size of a pixel on the ground."""
    crs = rasterio.crs.CRS.from_user_input(crs)
    if crs.is_geographic:
        return abs(place.a) * 111_320 * math.cos(math.radians(lat))
    wide = math.cos(math.radians(lat)) if crs.to_epsg() == 3857 else 1.0
    return abs(place.a) * crs.linear_units_factor[1] * wide


# ---- the comparison ----


def _gauss(sigma: float) -> torch.Tensor:
    ways = torch.arange(-math.ceil(3 * sigma), math.ceil(3 * sigma) + 1, dtype=torch.float32)
    values = torch.exp(-0.5 * (ways / sigma) ** 2)
    return values / values.sum()


def _blur(layers: torch.Tensor, sigma: float) -> torch.Tensor:
    line = _gauss(sigma)
    far, count = len(line) // 2, layers.shape[0]
    wide = F.pad(layers[None], (far,) * 4, mode="replicate")
    wide = F.conv2d(wide, line.view(1, 1, 1, -1).expand(count, 1, 1, -1), groups=count)
    return F.conv2d(wide, line.view(1, 1, -1, 1).expand(count, 1, -1, 1), groups=count)[0]


def edges(values: NDArray[np.float32], soft: float) -> torch.Tensor:
    """For each pixel how strong the edges are in each direction, whichever side is brighter."""
    seen = _blur(torch.from_numpy(np.nan_to_num(values)).float()[None], soft)
    line = torch.tensor([[-1.0, 0, 1], [-2, 0, 2], [-1, 0, 1]]) / 8
    rise = F.conv2d(
        F.pad(seen[None], (1,) * 4, mode="replicate"), torch.stack([line, line.T])[:, None]
    )[0]
    turn = torch.arange(WAYS) * (math.pi / WAYS)
    ways = (
        torch.cos(turn)[:, None, None] * rise[0] + torch.sin(turn)[:, None, None] * rise[1]
    ).abs()
    ways = _blur(ways, 0.8)
    ways = (ways.roll(1, 0) + 2 * ways + ways.roll(-1, 0)) / 4
    size = ways.square().sum(0).sqrt()
    # Open water and fields have weak edges only. Those count little, and not as much as a coast.
    return ways / (size + size.median() + 1e-6)


def scores(image: torch.Tensor, map_: torch.Tensor, counts: torch.Tensor) -> NDArray[np.float64]:
    """How well a place fits at each shift of the image: rows go south, columns go east."""
    part = (image - (image * counts).sum((1, 2), keepdim=True) / counts.sum()) * counts
    big = map_.shape[-1]
    far = torch.fft.rfft2(map_)
    near = torch.fft.rfft2(part, s=(big, big))
    sums = torch.fft.irfft2((far * near.conj()).sum(0), s=(big, big))
    weight = torch.fft.rfft2(counts, s=(big, big)).conj()
    power = torch.fft.irfft2(torch.fft.rfft2(map_.square().sum(0)) * weight, s=(big, big))
    count = counts.sum()
    mean = torch.fft.irfft2(far * weight, s=(big, big)) / count
    spread = (power - count * mean.square().sum(0)).clamp_min(1e-6)
    found = sums / (part.square().sum() * spread).sqrt().clamp_min(1e-6)
    return found[: 2 * REACH + 1, : 2 * REACH + 1].double().numpy()


def peak(total: NDArray[np.float64]) -> tuple[float, float]:
    """East and north, in metres, to a part of a pixel."""
    row, column = (int(v) for v in np.unravel_index(int(total.argmax()), total.shape))

    def finer(line: NDArray, at: int) -> float:
        if not 0 < at < len(line) - 1:
            return float(at)
        before, here, after = line[at - 1 : at + 2]
        bend = before - 2 * here + after
        return at + (0.5 * (before - after) / bend if bend < 0 else 0.0)

    return (
        (finer(total[row], column) - REACH) * PIXEL,
        -(finer(total[:, column], row) - REACH) * PIXEL,
    )


def unique(found: NDArray[np.float64]) -> bool:
    """Whether one place alone says where it belongs, which a straight coast does not."""
    row, column = (int(v) for v in np.unravel_index(int(found.argmax()), found.shape))
    if not (0 < row < len(found) - 1 and 0 < column < len(found) - 1):
        return False
    rows, columns = np.indices(found.shape)
    ring = np.maximum(abs(rows - row), abs(columns - column))
    top = found[row, column]
    # Nothing outside the nearest pixels may come close to it, be it a second peak or a ridge.
    return bool(top > 0 and found[ring > 4].max() < RIVAL * top)


@dataclass(frozen=True)
class Fit:
    good: bool
    note: str | None
    east_m: float = 0.0
    north_m: float = 0.0
    before_m: float | None = None
    check_m: float | None = None
    places: int = 0


def judge(stack: Sequence[NDArray[np.float64]], target_m: float) -> Fit:
    """The shift at which two thirds of the places agree best, checked at the others."""
    if len(stack) < LEAST_PLACES:
        return Fit(False, "The map and the image share too few places that can be compared.")
    fitted = [s for i, s in enumerate(stack) if i % 3 != 2]
    total = np.sum(fitted, axis=0)
    east, north = peak(total)
    row, column = np.unravel_index(int(total.argmax()), total.shape)
    rows, columns = np.indices(total.shape)
    rest = total[np.hypot(rows - row, columns - column) > 12]
    clear = (total[row, column] - rest.mean()) / max(1e-9, rest.std())
    if clear < CLEAR or max(abs(east), abs(north)) > (REACH - 2) * PIXEL:
        return Fit(False, "The image does not fit the map anywhere near. Choose another map.")
    alone = [peak(s) for s in stack[2::3] if unique(s)]
    if len(alone) < LEAST_CHECKS:
        return Fit(False, "Too few places could be checked, so the image was not moved.")
    after = _error([(e - east, n - north) for e, n in alone])
    before = _error(alone)
    if before <= after:  # it lies as well as can be measured
        return Fit(
            before <= target_m,
            None if before <= target_m else MISSED,
            0.0,
            0.0,
            before,
            before,
            len(alone),
        )
    good = after <= target_m
    return Fit(
        good,
        None if good else MISSED,
        round(float(east), 2),
        round(float(north), 2),
        before,
        after,
        len(alone),
    )


MISSED = "The error stays larger than you accept, so the image was not moved."


def _error(apart: Iterable[tuple[float, float]]) -> float:
    """The distance within which nine of ten places lie."""
    return round(float(np.percentile([math.hypot(*one) for one in apart], 90)), 1)


# ---- the two steps ----


def plan(folder: Path) -> None:
    order = json.loads((folder / "order.json").read_text("utf-8"))
    product = recognise(Path(order["product"]), order.get("sea_level", False))
    radar = product.satellite == Satellite.SENTINEL_1
    land = LandMap(Path(order["land"]))
    with _open(product) as scene:
        places = choose(scene, land, heights=not radar or order.get("with_heights", False))
        if len(places) < LEAST_PLACES:
            raise ProductError("This image shows too little coast and land to compare with a map.")
        boxes = [scene.to_degrees.transform_bounds(*place.bounds(REACH + 4)) for place in places]
    write = {
        "pixel_m": PIXEL,
        "heights": radar,
        "places": [
            {"box": box, "left": p.left, "top": p.top, "coast": p.coast}
            for box, p in zip(boxes, places, strict=True)
        ],
    }
    (folder / "plan.json").write_text(json.dumps(write), "utf-8")


def fit(folder: Path) -> Fit:
    order = json.loads((folder / "order.json").read_text("utf-8"))
    places = [
        Place(p["left"], p["top"], p["coast"])
        for p in json.loads((folder / "plan.json").read_text("utf-8"))["places"]
    ]
    product = recognise(Path(order["product"]), order.get("sea_level", False))
    radar = product.satellite == Satellite.SENTINEL_1
    land = LandMap(Path(order["land"]))
    with _open(product) as scene:
        map_ = Pieces(order["map"], scene.crs, 3)
        heights = Pieces(order["heights"], scene.crs, 1) if order.get("heights") else None
        lean = Lean(product, scene) if heights else None
        used, stack = [], []
        for place in places:
            if (found := _compare(scene, place, map_, heights, lean, land)) is not None:
                used.append(place)
                stack.append(found)
        result = judge(stack, order["target_m"])
        on_grid = (result.east_m, result.north_m)
        east, north = scene.true_metres(*on_grid) if any(on_grid) else on_grid
        result = replace(result, east_m=round(east, 2), north_m=round(north, 2))
        pictures = 0
        if result.check_m is not None:
            ranked = sorted(
                zip(used, stack, strict=True), key=lambda u: (not u[0].coast, -u[1].max())
            )
            for number, (place, _) in enumerate(ranked[:PICTURES]):
                photo = map_.at(place)
                for when, by in (("before", (0.0, 0.0)), ("after", on_grid)):
                    _chess(
                        photo, see(scene, place, shift=by), radar, folder / f"{when}-{number}.webp"
                    )
                pictures += 1
    about = {"pictures": pictures, "heights": heights is not None and heights.found}
    (folder / "result.json").write_text(json.dumps(vars(result) | about), "utf-8")
    return result


def _compare(
    scene: Scene,
    place: Place,
    map_: Pieces,
    heights: Pieces | None,
    lean: Lean | None,
    land: LandMap,
) -> NDArray[np.float64] | None:
    photo = map_.at(place, REACH)
    empty = np.isnan(photo).any(axis=0)
    if empty.mean() > 0.02:
        return None
    grey = photo.mean(axis=0)
    grey = np.where(empty, np.nanmean(grey), grey)
    if grey.std() < 1:
        return None
    high = heights.at(place)[0] if heights else None
    if high is not None:  # they often leave out the sea, which is at 0, but may lack all of it
        high = np.nan_to_num(high) if np.isfinite(high).any() else None
    middle = place.left + SIDE * PIXEL / 2, place.top - SIDE * PIXEL / 2
    seen = see(scene, place, high, lean.at(*middle) if lean and high is not None else (0, 0))
    if (seen <= 0).mean() > 0.02:
        return None
    lon, lat = scene.to_degrees.transform(*middle)
    try:
        ground = land.grid(lon, lat, SIDE * PIXEL / 2, PIXEL)[:SIDE, :SIDE].astype(np.float32)
    except KeyError:
        return None
    share = _blur(torch.from_numpy(ground)[None], MARGIN)[0]
    counts = (share > 0.02).float()
    if scene.satellite == Satellite.SENTINEL_1 and high is None:
        counts *= share < 0.98
    edge = 8  # the blur there knows only one side
    counts[:edge] = counts[-edge:] = counts[:, :edge] = counts[:, -edge:] = 0
    if counts.sum() < SIDE:
        return None
    soft = SOFT.get(scene.satellite, 1.0)
    return scores(edges(np.log1p(seen), soft), edges(np.log1p(grey), soft), counts)


def _chess(photo: NDArray, seen: NDArray, radar: bool, path: Path) -> None:
    """The map and the image in turn, like the squares of a chessboard."""

    def grey(values: NDArray) -> NDArray[np.uint8]:
        shown = np.sqrt(np.maximum(values, 0)) if radar else values
        low, high = np.nanpercentile(shown, (1, 99))
        return (np.clip((shown - low) / max(1e-6, high - low), 0, 1) * 255).astype(np.uint8)

    other = np.repeat(grey(seen)[..., None], 3, axis=2)
    colours = np.moveaxis(np.clip(np.nan_to_num(photo), 0, 255), 0, -1).astype(np.uint8)
    turn = np.add.outer(np.arange(SIDE) * SQUARES // SIDE, np.arange(SIDE) * SQUARES // SIDE) % 2
    picture = Image.fromarray(np.where(turn[..., None] == 1, other, colours))
    content = io.BytesIO()
    picture.resize((SIDE * 4,) * 2, Image.Resampling.BICUBIC).save(content, "WEBP", quality=88)
    path.write_bytes(content.getvalue())


def main(step: str, folder: Path) -> int:
    # More hardly helps, and two programs that each take all of them slow each other down.
    torch.set_num_threads(min(2, torch.get_num_threads()))
    lower_priority()
    try:
        plan(folder) if step == "plan" else fit(folder)
    except ProductError as error:
        print(json.dumps({"problem": str(error)}))
        return 1
    return 0
