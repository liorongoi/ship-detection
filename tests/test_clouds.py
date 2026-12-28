"""Clouds that the product marks, for each kind of cloud map."""

import json
from pathlib import Path

import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin
from visint_contracts.detector import Satellite
from visint_worker import job
from visint_worker.clouds import _raster, read_clouds
from visint_worker.products import recognise
from visint_worker.scenes import open_scene

from .conftest import PLUGINS

GML = """<eop:Mask xmlns:eop="http://www.opengis.net/eop/2.0" xmlns:gml="http://www.opengis.net/gml/3.2">
<eop:maskMembers><eop:MaskFeature><eop:maskType>{kind}</eop:maskType><eop:extentOf><gml:Polygon>
<gml:exterior><gml:LinearRing><gml:posList srsDimension="2">{places}</gml:posList></gml:LinearRing>
</gml:exterior></gml:Polygon></eop:extentOf></eop:MaskFeature></eop:maskMembers></eop:Mask>"""


def add_clouds(product: Path, kind: str) -> None:
    """Thick cloud over the first 7.2 km of the image, down and across, but not on the edge."""
    folder = product / "GRANULE" / "L1C_T39PVS" / "QI_DATA"
    folder.mkdir()
    if kind == "gml":
        ring = [(400000, 1700000), (407200, 1700000), (407200, 1692800), (400000, 1692800)]
        places = " ".join(f"{x} {y}" for x, y in [*ring, ring[0]])
        (folder / "MSK_CLOUDS_B00.gml").write_text(GML.format(kind="OPAQUE", places=places))
        return
    layers = np.zeros((3, 400, 400), "uint8")
    layers[0, :120, :120] = 1
    with rasterio.open(
        folder / "MSK_CLASSI_B00.jp2",
        "w",
        driver="GTiff",
        width=400,
        height=400,
        count=3,
        dtype="uint8",
        crs="EPSG:32639",
        transform=from_origin(400000, 1700000, 60, 60),
    ) as file:
        file.write(layers)


@pytest.mark.parametrize("kind", ["jp2", "gml"])
def test_targets_under_clouds_are_marked(large_image, tmp_path, kind):
    add_clouds(large_image, kind)
    product = recognise(large_image)
    with open_scene(product) as scene:
        clouds = read_clouds(product, scene)
        assert clouds.share() == pytest.approx(0.09, abs=0.002)
        assert clouds.covers(100, 100) and not clouds.covers(1500, 1490)
        assert clouds.near(740, 500) and not clouds.near(1500, 1490)
        assert clouds.hide(0, 0, 640, 640) and not clouds.hide(0, 0, 800, 640)
        [[ring]] = clouds.outline()["coordinates"]
        lons, lats = zip(*ring, strict=True)
        assert max(lons) - min(lons) == pytest.approx(0.067, abs=0.006)
        assert max(lats) - min(lats) == pytest.approx(0.065, abs=0.006)

    folder = tmp_path / "job"
    job.Order(product=str(large_image), plugin=str(PLUGINS / "bright-test")).write(folder)
    assert job.main(folder) == 0
    result = json.loads((folder / "result.json").read_text())
    assert result["hidden"]["share"] == pytest.approx(0.09, abs=0.002)
    # The tile at the corner is all cloud, so the target there was not even looked for.
    places = {(round(s["column"] - 0.5), round(s["row"] - 0.5)): s for s in result["targets"]}
    assert places[1500, 1490].get("reason") is None
    assert all(s.get("reason") == "cloud" for (x, y), s in places.items() if x < 600 and y < 600)


def test_a_small_cloud_is_taken_for_the_target_itself(large_image):
    add_clouds(large_image, "jp2")
    path = next(large_image.rglob("MSK_CLASSI_B00.jp2"))
    with rasterio.open(path, "r+") as file:
        layers = np.zeros((3, 400, 400), "uint8")
        layers[0, 247:250, 248:252] = 1
        file.write(layers)
    product = recognise(large_image)
    with open_scene(product) as scene:
        clouds = read_clouds(product, scene)
        assert not clouds.covers(1500, 1490) and clouds.near(1500, 1490)


def test_landsat_quality_bits(tmp_path):
    bits = np.array([[1, 21824], [22280, 54596]], "uint16")  # outside, clear, cloud, cirrus
    with rasterio.open(
        tmp_path / "qa.tif", "w", driver="GTiff", width=2, height=2, count=1, dtype="uint16"
    ) as file:
        file.write(bits, 1)
    thick, thin = _raster(str(tmp_path / "qa.tif"), Satellite.LANDSAT_8, (2, 2))
    assert thick.tolist() == [[False, False], [True, False]]
    assert thin.tolist() == [[False, False], [False, True]]


def test_products_without_a_cloud_map_still_work(large_image):
    product = recognise(large_image)
    with open_scene(product) as scene:
        assert read_clouds(product, scene) is None
