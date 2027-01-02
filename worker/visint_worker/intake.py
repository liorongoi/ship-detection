"""Checks what the operator adds, in a process of its own (IMP-1 to IMP-5, SEC-3)."""

from __future__ import annotations

import hashlib
from pathlib import Path

from pyproj.exceptions import ProjError
from rasterio.errors import CRSError, RasterioError
from rasterio.windows import Window

from .products import NotRecognised, Product, ProductError, recognise
from .rasters import open_raster
from .scenes import footprint, outline

MOST_PRODUCTS = 1000
MOST_BANDS = 20  # of a picture that is only listed


def fingerprint(path: Path) -> str:
    """Tells products apart by their file names and sizes, without reading gigabytes."""
    files = (
        [path]
        if path.is_file()
        else sorted(p for p in path.rglob("*") if not p.is_symlink() and p.is_file())
    )
    root = path.parent if path.is_file() else path
    listing = "\n".join(f"{f.relative_to(root).as_posix()} {f.stat().st_size}" for f in files)
    return hashlib.sha256(listing.encode()).hexdigest()


def _check_bands(product: Product) -> None:
    """Reads the last pixels of every band, which are missing if a copy was cut short."""
    for band, path in product.bands.items():
        try:
            with open_raster(path) as source:
                side = min(16, source.width, source.height)
                source.read(1, window=Window(source.width - side, source.height - side, side, side))
        except RasterioError as error:
            raise ProductError(
                f"{product.name}: band {band} is damaged or incomplete. Copy the product again."
            ) from error


def _product(path: Path) -> dict:
    product = recognise(path)
    if not 1970 <= product.time.year <= 2100:
        raise ProductError(f"{product.name} has no usable date.")
    outline = footprint(product)
    _check_bands(product)
    return {
        "path": str(path),
        "name": product.name,
        "satellite": product.satellite,
        "product_type": product.product_type,
        "time_utc": product.time.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "orbit_direction": product.orbit_direction,
        "footprint": outline,
        "cloud": product.cloud,
        "checksum": fingerprint(path),
    }


def _candidates(folder: Path) -> list[Path]:
    """The products directly inside a folder."""
    archives = (".zip", ".tar", ".gz", ".tgz")
    return [
        p
        for p in sorted(folder.iterdir())
        if (p.is_dir() or p.suffix.lower() in archives)
        and not p.name.startswith(".")
        and not p.is_symlink()  # it could lead out of the folders that a server offers
    ][:MOST_PRODUCTS]


def _one(path: Path) -> dict:
    try:
        if not path.exists():
            raise ProductError(f"{path.name} was not found. Check that the drive is connected.")
        return _product(path)
    except NotRecognised as error:
        return {"path": str(path), "problem": str(error), "unknown": True}
    except ProductError as error:
        return {"path": str(path), "problem": str(error)}
    except OSError:
        return {"path": str(path), "problem": f"{path.name} cannot be read. Copy it again."}


def _is_product(folder: Path) -> bool:
    """Whether the folder is itself a product, and not a folder that holds some."""
    names = [p.name.lower() for p in folder.iterdir()]
    return any(
        name == "manifest.safe" or name.startswith("mtd_msil") or name.endswith("_mtl.txt")
        for name in names
    )


def inspect(path: Path) -> list[dict]:
    """What was found at a path: one product, or every product in a folder of them."""
    try:
        several = path.is_dir() and not _is_product(path)
        inside = [_one(p) for p in _candidates(path)] if several else []
    except OSError:
        inside = []
    # Other things may lie in the folder too. They only matter if there is no product.
    products = [answer for answer in inside if not answer.pop("unknown", False)]
    if products:
        return products
    found = _one(path)
    found.pop("unknown", None)
    return [found]


def place(path: Path) -> list[dict]:
    """Where a picture lies that is no satellite product, if it says so itself."""
    try:
        with open_raster(path, most_bands=MOST_BANDS) as source:
            ring = outline(source, path.name)["coordinates"][0]
    except (ProductError, RasterioError, CRSError, ProjError, ValueError, OSError):
        ring = []
    # It runs from west to east, unless the date line lies inside it.
    if ring and ring[1][0] < ring[0][0] - 180:
        ring = [[x + 360 if x < 0 else x, y] for x, y in ring]
    on_earth = ring and all(-180 <= x <= 540 and -90 <= y <= 90 for x, y in ring)
    footprint = {"type": "Polygon", "coordinates": [ring]} if on_earth else None
    return [{"path": str(path), "footprint": footprint}]
