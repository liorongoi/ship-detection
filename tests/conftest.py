"""Small made-up products with the same structure as the real ones."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
import rasterio
from rasterio.control import GroundControlPoint
from rasterio.transform import from_origin
from visint_contracts.plugin import read_plugin
from visint_service import language

PLUGINS = Path(__file__).with_name("plugins")


class Uses:
    """Stands in for `Plugins` where only the algorithm in use matters."""

    def __init__(self, name: str = "bright-test") -> None:
        self.now = read_plugin(PLUGINS / name)


@pytest.fixture(autouse=True)
def usual_words():
    """The noun of the algorithm in one test must not reach the next."""
    yield
    language.teach(None)


S2 = "S2B_MSIL1C_20241221T070219_N0511_R063_T39PVS_20241221T092226"
S1 = "S1A_IW_GRDH_1SDV_20241220T145100_20241220T145125_057000_070000_ABCD"
L9 = "LC09_L1TP_164050_20241218_20241218_02_T1"
OFFSET = "".join(f'<RADIO_ADD_OFFSET band_id="{n}">-1000</RADIO_ADD_OFFSET>' for n in range(13))


def save(path: Path, pixels: np.ndarray, size_m: float, left=400000, top=1700000, **more) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    place = {"crs": "EPSG:32639", "transform": from_origin(left, top, size_m, size_m)} | more
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        height=pixels.shape[0],
        width=pixels.shape[1],
        count=1,
        dtype="uint16",
        **{k: v for k, v in place.items() if v is not None},
    ) as file:
        file.write(pixels.astype("uint16"), 1)


def ramp(size: int, start: int) -> np.ndarray:
    return start + np.arange(size * size, dtype="uint16").reshape(size, size)


@pytest.fixture
def sentinel2(tmp_path: Path) -> Path:
    root = tmp_path / f"{S2}.SAFE"
    root.mkdir()
    (root / "MTD_MSIL1C.xml").write_text(
        f"""<n1:Level-1C_User_Product xmlns:n1="https://example/1C"><n1:General_Info>
        <PRODUCT_START_TIME>2024-12-21T07:02:19.024Z</PRODUCT_START_TIME>
        <PRODUCT_URI>{S2}.SAFE</PRODUCT_URI><PRODUCT_TYPE>S2MSI1C</PRODUCT_TYPE>{OFFSET}
        </n1:General_Info></n1:Level-1C_User_Product>"""
    )
    images = root / "GRANULE" / "L1C_T39PVS" / "IMG_DATA"
    for band, factor in {
        "B02": 1, "B03": 1, "B04": 1, "B08": 1, "B05": 2, "B06": 2, "B07": 2, "B11": 2, "B12": 2,
    }.items():  # fmt: skip
        # GDAL recognises files by content, so a GeoTIFF can stand in for JPEG 2000.
        save(images / f"T39PVS_20241221T070219_{band}.jp2", ramp(60 // factor, 1500), 10 * factor)
    return root


def landsat_metadata(satellite: str = "LANDSAT_9", level: str = "L1TP") -> str:
    return f"""GROUP = LANDSAT_METADATA_FILE
  SPACECRAFT_ID = "{satellite}"
  DATE_ACQUIRED = 2024-12-18
  SCENE_CENTER_TIME = "07:08:09.1234567Z"
  PROCESSING_LEVEL = "{level}"
END_GROUP = LANDSAT_METADATA_FILE
END
"""


@pytest.fixture
def landsat(tmp_path: Path) -> Path:
    root = tmp_path / L9
    root.mkdir()
    (root / f"{L9}_MTL.txt").write_text(landsat_metadata())
    for band in range(1, 12):
        if band == 8:
            save(root / f"{L9}_B8.TIF", ramp(59, 6000), 15, left=400007.5, top=1699992.5)
        else:
            save(root / f"{L9}_B{band}.TIF", ramp(30, 6000), 30)
    return root


def make_sentinel1(root: Path, start: str, direction: str = "DESCENDING") -> Path:
    root.mkdir()
    (root / "manifest.safe").write_text(
        f"""<xfdu:XFDU xmlns:xfdu="urn:x" xmlns:safe="urn:s" xmlns:s1="urn:1">
        <safe:familyName abbreviation="SAR">SENTINEL-1</safe:familyName><s1:mode>IW</s1:mode>
        <safe:startTime>{start}</safe:startTime><s1:pass>{direction}</s1:pass>
        <s1:productType>GRD</s1:productType></xfdu:XFDU>"""
    )
    # A slightly turned grid of control points, as in a real radar product.
    points = [
        GroundControlPoint(
            row=r, col=c, x=50.0 + c * 9.3e-5 + r * 1e-5, y=15.0 - r * 9.0e-5 + c * 1e-5, z=0
        )
        for r in range(0, 201, 50)
        for c in range(0, 201, 50)
    ]
    for polarisation, value in (("vv", 200), ("vh", 80)):
        pixels = np.full((201, 201), value)
        pixels[100, 100] = 2000
        save(
            root / "measurement" / f"s1a-iw-grd-{polarisation}-{start[:10]}-001.tiff",
            pixels,
            10,
            transform=None,
            crs="EPSG:4326",
            gcps=points,
        )
    return root


@pytest.fixture
def sentinel1(tmp_path: Path) -> Path:
    return make_sentinel1(tmp_path / f"{S1}.SAFE", "2024-12-20T14:51:00.123456")


TARGETS = [(100, 100), (470, 900), (1500, 1490), (2300, 60), (2399, 2399), (1200, 700)]


def large_sentinel2(root: Path, day: int = 21) -> Path:
    """An image of 2400 by 2400 pixels, 36 tiles, with a bright pixel for each target."""
    name = S2.replace("20241221T070219", f"202412{day}T070219")
    root = root / f"{name}.SAFE"
    root.mkdir(parents=True)
    (root / "MTD_MSIL1C.xml").write_text(
        f"""<n1:Level-1C_User_Product xmlns:n1="https://example/1C"><n1:General_Info>
        <PRODUCT_START_TIME>2024-12-{day}T07:02:19.024Z</PRODUCT_START_TIME>
        <PRODUCT_URI>{name}.SAFE</PRODUCT_URI><PRODUCT_TYPE>S2MSI1C</PRODUCT_TYPE>
        </n1:General_Info></n1:Level-1C_User_Product>"""
    )
    images = root / "GRANULE" / "L1C_T39PVS" / "IMG_DATA"
    for band in ("B02", "B03", "B04", "B08", "B05", "B06", "B07", "B11", "B12"):
        factor = 1 if band in ("B02", "B03", "B04", "B08") else 2
        pixels = np.full((2400 // factor, 2400 // factor), 500, "uint16")
        for x, y in TARGETS:
            pixels[y // factor, x // factor] = 10000
        save(
            images / f"T39PVS_202412{day}_{band}.jp2",
            pixels,
            10 * factor,
            tiled=True,
            compress="deflate",
        )
    return root


@pytest.fixture
def large_image(tmp_path: Path) -> Path:
    return large_sentinel2(tmp_path / "originals")
