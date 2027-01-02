"""Saves reviewed targets with the pixels around them, to improve the detectors with (OUT-9)."""

from __future__ import annotations

import csv
import uuid
from collections.abc import Iterable
from pathlib import Path

import rasterio
from rasterio.transform import Affine
from rasterio.windows import Window
from rasterio.windows import transform as shifted
from visint_contracts.detector import Satellite

from .products import ProductError, recognise
from .scenes import open_scene
from .tiling import Tile

SIDE = 128  # pixels, enough for a target and what is around it
KEPT = (
    "id", "label", "source", "lon", "lat", "length_m", "width_m", "heading_deg", "target_type",
    "motion", "motion_by", "score",
)  # fmt: skip
COLUMNS = ("file", "image", "satellite", "column", "row", *KEPT)


def export(images: Iterable[dict], folder: Path) -> tuple[int, int]:
    """One GeoTIFF for each target, and a table. Returns how many targets were saved, and left out.

    The pixel values are those that the detectors get, before they are scaled.
    """
    (folder / "crops").mkdir(parents=True)
    saved = left_out = 0
    with (folder / "targets.csv").open("w", encoding="utf-8", newline="") as file:
        table = csv.DictWriter(file, COLUMNS, extrasaction="ignore")
        table.writeheader()
        for image in images:
            try:
                sea_level = image.get("sea_level", False)
                product = recognise(Path(image["path"]), sea_level)
                earlier = recognise(Path(image["earlier"]), sea_level) if image["earlier"] else None
                with open_scene(product, earlier, move=image.get("move", (0, 0))) as scene:
                    bands = [*scene.bands, *(f"earlier {band}" for band in scene.bands)]
                    for target in image["targets"]:
                        column, row = scene.pixel(target["lon"], target["lat"])
                        corner = int(column) - SIDE // 2, int(row) - SIDE // 2
                        pixels = scene.read(Tile(*corner, SIDE))
                        name = f"crops/{uuid.UUID(target['id'])}.tif"  # and never a path
                        place = shifted(Window(*corner, SIDE, SIDE), scene.transform)
                        _save(folder / name, pixels, scene.crs.to_wkt(), place, bands)
                        table.writerow(
                            target
                            | {
                                "file": name,
                                "image": _plain(product.name),
                                "satellite": Satellite(product.satellite).value,
                                "column": round(column - corner[0], 1),
                                "row": round(row - corner[1], 1),
                            }
                        )
                        saved += 1
            except (ProductError, OSError):  # its files were moved, or the disk is away
                left_out += len(image["targets"])
    return saved, left_out


def _plain(text: str) -> str:
    """Keeps a spreadsheet from taking a name for a formula."""
    return f"'{text}" if text[:1] in tuple("=+-@\t\r") else text


def _save(path: Path, pixels, crs: str, place: Affine, bands: tuple[str, ...]) -> None:
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        width=SIDE,
        height=SIDE,
        count=len(pixels),
        dtype="uint16",
        crs=crs,
        transform=place,
        compress="deflate",
    ) as file:
        file.write(pixels.clip(0, 65535).round().astype("uint16"))
        file.descriptions = bands[: len(pixels)]
