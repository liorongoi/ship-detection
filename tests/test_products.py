import shutil
import tarfile
import zipfile
from pathlib import Path

import pytest
from shipdet_worker.products import NotRecognised, ProductError, recognise

from .conftest import L9, S1, S2, landsat_metadata


def zipped(folder: Path) -> Path:
    path = folder.parent / "renamed.zip"
    with zipfile.ZipFile(path, "w") as archive:
        for file in folder.rglob("*"):
            archive.write(file, file.relative_to(folder.parent))
    return path


def test_sentinel2_is_recognised_from_its_metadata(sentinel2):
    product = recognise(sentinel2)
    assert (product.satellite, product.product_type, product.name) == ("S2", "MSIL1C", S2)
    assert product.time.isoformat() == "2024-12-21T07:02:19.024000+00:00"
    assert product.offset == -1000


def test_a_renamed_zip_keeps_the_real_name(sentinel2):
    product = recognise(zipped(sentinel2))
    assert product.name == S2
    assert product.bands["B04"].startswith("/vsizip/")


def test_sentinel1(sentinel1):
    product = recognise(sentinel1)
    assert (product.satellite, product.name) == ("S1", S1)
    assert product.orbit_direction == "DESCENDING"
    assert set(product.bands) == {"VV", "VH"}


@pytest.mark.parametrize("folder_inside", [True, False])
def test_landsat_tar(landsat, folder_inside):
    path = landsat.parent / "download.tar"
    with tarfile.open(path, "w") as archive:
        for file in landsat.iterdir():
            archive.add(file, f"{L9}/{file.name}" if folder_inside else file.name)
    product = recognise(path)
    assert (product.satellite, product.product_type, product.name) == ("L9", "L1TP", L9)
    assert product.time.isoformat() == "2024-12-18T07:08:09.123456+00:00"


@pytest.mark.parametrize(
    ("satellite", "level", "reason"),
    [("LANDSAT_7", "L1TP", "Only Landsat 8 and 9"), ("LANDSAT_9", "L2SP", "needs Level-1")],
)
def test_unsupported_landsat_says_why(landsat, satellite, level, reason):
    (landsat / f"{L9}_MTL.txt").write_text(landsat_metadata(satellite, level))
    with pytest.raises(ProductError, match=reason):
        recognise(landsat)


def test_missing_band_is_named(sentinel2):
    next(sentinel2.rglob("*_B11.jp2")).unlink()
    with pytest.raises(ProductError, match="B11 missing"):
        recognise(sentinel2)


def test_unknown_files_are_not_guessed(sentinel2, tmp_path):
    (sentinel2 / "MTD_MSIL1C.xml").unlink()
    with pytest.raises(NotRecognised):
        recognise(sentinel2)
    text = tmp_path / "notes.zip"
    text.write_text("not an archive")
    with pytest.raises(NotRecognised):
        recognise(text)


def test_damaged_zip_is_refused(sentinel2):
    path = zipped(sentinel2)
    path.write_bytes(path.read_bytes()[: path.stat().st_size // 2])
    with pytest.raises(ProductError):
        recognise(path)


@pytest.mark.parametrize("name", ["../outside/MTD_MSIL1C.xml", "/etc/MTD_MSIL1C.xml", "C:/x.xml"])
def test_names_that_leave_the_product_are_refused(tmp_path, name):
    path = tmp_path / "hostile.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(name, "<a/>")
    with pytest.raises(ProductError, match="unsafe file name"):
        recognise(path)


def test_xml_entities_are_refused(sentinel2):
    (sentinel2 / "MTD_MSIL1C.xml").write_text(
        '<!DOCTYPE a [<!ENTITY x SYSTEM "file:///etc/passwd">]><a>&x;</a>'
    )
    with pytest.raises(ProductError, match="unsafe"):
        recognise(sentinel2)


def test_original_is_not_changed(sentinel2):
    copy = shutil.copytree(sentinel2, sentinel2.parent / "copy")
    recognise(sentinel2)
    for file in copy.rglob("*.*"):
        if file.is_file():
            assert file.read_bytes() == (sentinel2 / file.relative_to(copy)).read_bytes()
