"""Images that try to make the app contact an address. A small server here must hear nothing."""

import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import numpy as np
import pytest
import rasterio
from rasterio.control import GroundControlPoint
from rasterio.errors import RasterioIOError
from shipdet_worker.intake import inspect
from shipdet_worker.orthophoto import make_orthophoto
from shipdet_worker.products import ProductError, recognise
from shipdet_worker.rasters import open_raster
from shipdet_worker.scenes import open_scene

from .conftest import large_sentinel2, make_sentinel1, save


@pytest.fixture
def server(monkeypatch):
    for name in ("GDAL_HTTP_PROXY", "GDAL_HTTPS_PROXY", "http_proxy", "https_proxy"):
        monkeypatch.delenv(name, raising=False)  # the second barrier must not hide the first
    monkeypatch.delenv("CPL_VSIL_CURL_ALLOWED_EXTENSIONS")
    heard = []

    class Listen(BaseHTTPRequestHandler):
        def do_GET(self):
            heard.append(self.path)
            self.send_error(404)

        do_HEAD = do_GET

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Listen)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}", heard
    server.shutdown()
    server.server_close()


def vrt(address):
    return (
        '<VRTDataset rasterXSize="60" rasterYSize="60"><SRS>EPSG:32639</SRS>'
        "<GeoTransform>400000,10,0,1700000,0,-10</GeoTransform>"
        '<VRTRasterBand dataType="UInt16" band="1"><SimpleSource><SourceFilename>'
        f"/vsicurl/{address}/a.tif</SourceFilename><SourceBand>1</SourceBand></SimpleSource>"
        "</VRTRasterBand></VRTDataset>"
    )


def wms(address):
    return (
        f'<GDAL_WMS><Service name="TMS"><ServerUrl>{address}/${{z}}/${{x}}/${{y}}.png</ServerUrl>'
        "</Service><DataWindow><UpperLeftX>-20037508</UpperLeftX><UpperLeftY>20037508</UpperLeftY>"
        "<LowerRightX>20037508</LowerRightX><LowerRightY>-20037508</LowerRightY>"
        "<TileLevel>1</TileLevel><TileCountX>1</TileCountX><TileCountY>1</TileCountY></DataWindow>"
        "<Projection>EPSG:3857</Projection><BlockSizeX>256</BlockSizeX>"
        "<BlockSizeY>256</BlockSizeY><BandsCount>3</BandsCount></GDAL_WMS>"
    )


def large_picture(path: Path) -> Path:
    save(path, np.random.default_rng(1).integers(0, 9999, (2600, 2600), "uint16"), 10)
    return path


def test_the_server_is_heard_when_nothing_protects(server, tmp_path):
    address, heard = server
    (tmp_path / "a.tif").write_text(vrt(address))
    with pytest.raises(RasterioIOError), rasterio.open(tmp_path / "a.tif") as source:
        source.read()
    assert heard


@pytest.mark.parametrize("text", (vrt, wms))
@pytest.mark.parametrize("packed", (False, True))
def test_a_product_with_an_address_for_a_band(server, tmp_path, text, packed):
    address, heard = server
    product = large_sentinel2(tmp_path / "o")
    for band in product.rglob("*_B04.jp2"):
        band.write_text(text(address))
    if packed:
        archive = tmp_path / "x.zip"
        with zipfile.ZipFile(archive, "w") as file:
            for part in product.rglob("*"):
                file.write(part, part.relative_to(product.parent))
        product = archive
    [answer] = inspect(product)
    assert "Copy the product again" in answer["problem"]
    assert not heard


@pytest.mark.parametrize("beside", (".aux.xml", ".ovr", ".msk"))
def test_files_beside_an_orthophoto_are_not_opened(server, tmp_path, beside):
    address, heard = server
    picture = large_picture(tmp_path / "photo.tif")
    note = (
        '<PAMDataset><Metadata domain="OVERVIEWS"><MDI key="OVERVIEW_FILE">'
        f"/vsicurl/{address}/o.tif</MDI></Metadata></PAMDataset>"
    )
    Path(f"{picture}{beside}").write_text(note if beside == ".aux.xml" else vrt(address))
    (tmp_path / "out").mkdir()
    make_orthophoto(picture, tmp_path / "out")
    assert not heard


@pytest.mark.parametrize("band", (0, 1))
def test_a_tag_that_names_another_file_is_refused(server, tmp_path, band):
    address, heard = server
    picture = large_picture(tmp_path / "photo.tif")
    with rasterio.open(picture, "r+") as file:
        file.update_tags(band, ns="OVERVIEWS", OVERVIEW_FILE=f"/vsicurl/{address}/o.tif")
    with pytest.raises(RasterioIOError, match="another file"):
        open_raster(picture)
    with pytest.raises(ProductError):
        make_orthophoto(picture, tmp_path)
    assert not heard


def test_impossible_sizes_are_refused(tmp_path):
    options = {"driver": "GTiff", "count": 1, "dtype": "uint16", "SPARSE_OK": True}
    huge = tmp_path / "huge.tif"
    with rasterio.open(huge, "w", width=200_000, height=200_000, tiled=True, **options):
        pass
    one = tmp_path / "one.tif"
    with rasterio.open(
        one, "w", width=9600, height=9600, blockysize=9600, compress="deflate", **options
    ):
        pass
    # Together the bands are too much for the memory, although each is small.
    many = tmp_path / "many.tif"
    together = options | {"count": 16, "interleave": "pixel", "compress": "deflate"}
    with rasterio.open(many, "w", width=3000, height=3000, blockysize=3000, **together):
        pass
    for path in (huge, one, many):
        with pytest.raises(RasterioIOError):
            open_raster(path, most_bands=16)
    with pytest.raises(RasterioIOError, match="bands"):
        open_raster(many)


def test_a_small_radar_image_of_a_large_area_is_refused(tmp_path):
    """Bent to the map it would have far more pixels than the file holds."""
    root = make_sentinel1(
        tmp_path / "S1A_IW_GRDH_1SDV_20241220T145100_20241220T145125_057000_070000_ABCD.SAFE",
        "2024-12-20T14:51:00.123456",
    )
    points = [
        GroundControlPoint(row=r, col=c, x=50 + c * 0.005, y=15 - r * 0.005, z=0)
        for r in (0, 100, 200)
        for c in (0, 100, 200)
    ]
    for path in root.rglob("*.tiff"):
        path.unlink()
        save(path, np.ones((201, 201), "uint16"), 10, transform=None, crs="EPSG:4326", gcps=points)
    with pytest.raises(ProductError, match="covers more"):
        open_scene(recognise(root))
