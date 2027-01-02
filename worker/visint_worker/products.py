"""Recognises a satellite product from its own metadata (IMP-2 to IMP-5, DET-2).

Products are read where they are, as a folder, .zip or .tar, and never unpacked.
Every file is treated as hostile (SEC-3): names that point outside the product
are refused, metadata is limited in size, and XML may not define entities.
"""

from __future__ import annotations

import re
import tarfile
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from xml.etree.ElementTree import Element, ParseError

from defusedxml import DefusedXmlException
from defusedxml.ElementTree import fromstring
from visint_contracts.detector import Satellite

MAX_METADATA_BYTES = 64 * 1024 * 1024
MAX_ENTRIES = 20_000
S2_BANDS = ("B02", "B03", "B04", "B05", "B06", "B07", "B08", "B11", "B12")
LANDSAT_BANDS = tuple(f"B{n}" for n in range(1, 12))


class ProductError(Exception):
    """The product cannot be used. The message is written for the operator."""


class NotRecognised(ProductError):
    """No known satellite. The app asks the operator and does not guess (IMP-4)."""


@dataclass(frozen=True)
class Product:
    satellite: Satellite
    product_type: str
    name: str
    time: datetime
    # Path that GDAL opens, for each band.
    bands: dict[str, str]
    # Sentinel-2: value added to every pixel by newer processing, 0 or -1000.
    offset: int = 0
    # Sentinel-1: ASCENDING or DESCENDING.
    orbit_direction: str | None = None
    # Sentinel-1: the sea is taken where it is, and not at height 0 of the product (`geoid.py`).
    # False for images from before the app knew this, so that they stay as they were shown.
    sea_level: bool = True
    path: Path = Path()
    # Path that GDAL opens for the product's own map of clouds, if it has one.
    clouds: str | None = None
    # Percent of the image under clouds, as its maker states it.
    cloud: float | None = None


class Container:
    """A product folder or archive, read in place."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._folder = path.is_dir()
        if self._folder:
            self._prefix = ""
            names = [
                p.relative_to(path).as_posix()
                for p in path.rglob("*")
                if not p.is_symlink() and p.is_file()
            ]
        else:
            names = self._archive_names()
        if len(names) > MAX_ENTRIES:
            raise ProductError(f"{path.name} holds too many files to be a satellite product.")
        for name in names:
            parts = PurePosixPath(name.replace("\\", "/"))
            if parts.is_absolute() or ".." in parts.parts or ":" in name:
                raise ProductError(f"{path.name} holds an unsafe file name and was not opened.")
        self.names = names

    def _archive_names(self) -> list[str]:
        try:
            if zipfile.is_zipfile(self.path):
                self._prefix = "/vsizip/"
                with zipfile.ZipFile(self.path) as archive:
                    return [i.filename for i in archive.infolist() if not i.is_dir()]
            if tarfile.is_tarfile(self.path):
                self._prefix = "/vsitar/"
                names = []
                with tarfile.open(self.path) as archive:
                    for member in archive:
                        if member.isfile():
                            names.append(member.name)
                        if len(names) > MAX_ENTRIES:
                            break
                    return names
        except (OSError, tarfile.TarError, zipfile.BadZipFile) as error:
            raise ProductError(f"{self.path.name} is damaged and cannot be read.") from error
        raise NotRecognised(f"{self.path.name} is not a product folder, .zip or .tar file.")

    def find(self, pattern: str) -> list[str]:
        """Files whose whole name matches, ignoring the folders above them."""
        return sorted(n for n in self.names if re.fullmatch(pattern, n.rsplit("/", 1)[-1]))

    def read(self, name: str) -> bytes:
        try:
            if self._folder:
                with (self.path / name).open("rb") as file:
                    data = file.read(MAX_METADATA_BYTES + 1)
            elif self._prefix == "/vsizip/":
                with zipfile.ZipFile(self.path) as archive, archive.open(name) as file:
                    data = file.read(MAX_METADATA_BYTES + 1)
            else:
                with tarfile.open(self.path) as archive:
                    member = archive.extractfile(name)
                    data = member.read(MAX_METADATA_BYTES + 1) if member else b""
        except (OSError, KeyError, RuntimeError, tarfile.TarError, zipfile.BadZipFile) as error:
            raise ProductError(f"{name} cannot be read. Copy the product again.") from error
        if len(data) > MAX_METADATA_BYTES:
            raise ProductError(f"{name} is too large to be product metadata.")
        return data

    def gdal_path(self, name: str) -> str:
        if self._folder:
            return str(self.path / name)
        return f"{self._prefix}{self.path.resolve().as_posix()}/{name}"


Outline = list[list[tuple[float, float]]]


def mask_outlines(container: Container, name: str) -> Iterator[tuple[str, str, Outline]]:
    """The id, the kind and the rings of each outline in a mask of an older Sentinel-2 product."""
    for feature in read_xml(container, name).iter("{http://www.opengis.net/eop/2.0}MaskFeature"):
        kind, rings = "", []
        for part in feature.iter():
            tag = part.tag.rsplit("}", 1)[-1]
            if tag == "maskType":
                kind = (part.text or "").strip()
            elif tag == "posList":
                values = [float(v) for v in (part.text or "").split()]
                step = int(part.get("srsDimension", "2"))
                rings.append([(values[i], values[i + 1]) for i in range(0, len(values), step)])
        if rings:
            yield feature.get("{http://www.opengis.net/gml/3.2}id", ""), kind, rings


def read_xml(container: Container, name: str) -> Element:
    try:
        return fromstring(container.read(name))
    except (ParseError, DefusedXmlException) as error:
        raise ProductError(f"{name} is damaged or unsafe and was not used.") from error


def _texts(root: Element, tag: str) -> list[str]:
    """Text of every element with this name, whatever its namespace."""
    return [
        (e.text or "").strip()
        for e in root.iter()
        if isinstance(e.tag, str) and e.tag.rsplit("}", 1)[-1] == tag
    ]


def _text(root: Element, tag: str) -> str:
    values = _texts(root, tag)
    return values[0] if values else ""


def _time(text: str) -> datetime:
    # Landsat gives 7 decimals and Python reads 6.
    text = re.sub(r"(\.\d{6})\d+", r"\1", text.strip().replace("Z", ""))
    try:
        return datetime.fromisoformat(text).replace(tzinfo=UTC)
    except ValueError as error:
        raise ProductError("The image time is missing from the product metadata.") from error


def _percent(text: str) -> float | None:
    try:
        value = float(text)
    except ValueError:
        return None
    return value if 0 <= value <= 100 else None  # Landsat writes -1 for unknown


def _require(bands: dict[str, str], needed: tuple[str, ...], name: str) -> None:
    missing = [b for b in needed if b not in bands]
    if missing:
        raise ProductError(
            f"{name} is incomplete: {', '.join(missing)} missing. Copy or download it again."
        )


def _sentinel1(container: Container, manifest: Element, name: str) -> Product:
    mode, kind = _text(manifest, "mode"), _text(manifest, "productType")
    if mode != "IW" or not kind.startswith("GRD"):
        raise ProductError(
            f"{name} is a Sentinel-1 {mode} {kind} product. The detector needs IW GRD."
        )
    # Newer products also hold cloud-optimised copies; the plain name is the original.
    bands = {}
    for file in container.find(r"(?i)(s1.-iw-grd-v[vh]-.*|iw-v[vh])\.tiff"):
        if "/measurement/" not in f"/{file}":
            continue
        polarisation = re.search(r"-(v[vh])[-.]", file.rsplit("/", 1)[-1].lower())
        if polarisation:
            bands.setdefault(polarisation[1].upper(), container.gdal_path(file))
    _require(bands, ("VV", "VH"), name)
    return Product(
        satellite=Satellite.SENTINEL_1,
        product_type="IW_GRDH",
        name=name,
        time=_time(_text(manifest, "startTime")),
        bands=bands,
        orbit_direction=_text(manifest, "pass").upper() or None,
    )


def _sentinel2(container: Container, metadata: Element, name: str) -> Product:
    kind = _text(metadata, "PRODUCT_TYPE")
    if kind != "S2MSI1C":
        raise ProductError(f"{name} is Sentinel-2 {kind}. The detector needs Level-1C.")
    bands = {}
    for file in container.find(r"(?i).*_B\d[\dA]\.jp2"):
        if "/IMG_DATA/" in f"/{file}":
            bands[file[-7:-4].upper()] = container.gdal_path(file)
    _require(bands, S2_BANDS, name)
    clouds = container.find(r"MSK_CLASSI_B00\.jp2") or container.find(r"MSK_CLOUDS_B00\.gml")
    offsets = {int(value) for value in _texts(metadata, "RADIO_ADD_OFFSET")}
    # The product time is the start of a pass that lasts up to half an hour. Matching targets with
    # AIS needs the moment at which this tile was seen.
    tile = container.find(r"MTD_TL\.xml")
    seen = _text(read_xml(container, tile[0]), "SENSING_TIME") if tile else ""
    if len(offsets) > 1:
        raise ProductError(f"{name} uses a different brightness offset per band.")
    return Product(
        satellite=Satellite.SENTINEL_2,
        product_type="MSIL1C",
        name=name,
        time=_time(seen or _text(metadata, "PRODUCT_START_TIME")),
        bands=bands,
        offset=offsets.pop() if offsets else 0,
        path=container.path,
        clouds=container.gdal_path(clouds[0]) if clouds else None,
        cloud=_percent(_text(metadata, "Cloud_Coverage_Assessment")),
    )


def _landsat(container: Container, metadata: str, name: str) -> Product:
    fields = dict(re.findall(r'^\s*(\w+)\s*=\s*"?([^"\r\n]*?)"?\s*$', metadata, re.MULTILINE))
    satellite = {"LANDSAT_8": Satellite.LANDSAT_8, "LANDSAT_9": Satellite.LANDSAT_9}.get(
        fields.get("SPACECRAFT_ID", "")
    )
    if satellite is None:
        raise ProductError(
            f"{name} is from {fields.get('SPACECRAFT_ID', 'an unknown satellite')}. "
            "Only Landsat 8 and 9 are supported."
        )
    level = fields.get("PROCESSING_LEVEL") or fields.get("DATA_TYPE", "")
    # Collection 2 files describe the Level-1 source too, so ask the product itself.
    if re.search(r"_L2(SP|SR)_", name) or not level.startswith("L1"):
        raise ProductError(f"{name} is Landsat {level or 'Level-2'}. The detector needs Level-1.")
    bands = {}
    for file in container.find(r"(?i).*_B\d{1,2}\.TIF"):
        band = re.search(r"_(B\d{1,2})\.TIF$", file, re.IGNORECASE)
        if band:
            bands[band[1].upper()] = container.gdal_path(file)
    _require(bands, LANDSAT_BANDS, name)
    clouds = container.find(r"(?i).*_QA_PIXEL\.TIF")
    return Product(
        satellite=satellite,
        product_type=level,
        name=name,
        time=_time(f"{fields.get('DATE_ACQUIRED', '')}T{fields.get('SCENE_CENTER_TIME', '')}"),
        bands=bands,
        path=container.path,
        clouds=container.gdal_path(clouds[0]) if clouds else None,
        cloud=_percent(fields.get("CLOUD_COVER", "")),
    )


def _product_name(container: Container, metadata_file: str) -> str:
    """The product's folder inside the archive, or the file name without its ending."""
    folder = metadata_file.rsplit("/", 1)[0] if "/" in metadata_file else ""
    name = folder.rsplit("/", 1)[-1] or container.path.name
    return re.sub(r"(?i)\.(SAFE|zip|tar|tar\.gz|tgz)$", "", name)


def recognise(path: Path, sea_level: bool = True) -> Product:
    """Opens a product folder, .zip or .tar and says what it is. For `sea_level` see `Product`."""
    return replace(_recognised(path), sea_level=sea_level)


def _recognised(path: Path) -> Product:
    container = Container(path)
    if found := container.find(r"MTD_MSIL\w+\.xml"):
        metadata = read_xml(container, found[0])
        # The product states its own name, which survives a renamed file.
        name = _text(metadata, "PRODUCT_URI").removesuffix(".SAFE")
        return _sentinel2(container, metadata, name or _product_name(container, found[0]))
    if found := container.find(r"manifest\.safe"):
        manifest = read_xml(container, found[0])
        if "SENTINEL-1" in _text(manifest, "familyName").upper():
            return _sentinel1(container, manifest, _product_name(container, found[0]))
    if found := container.find(r"(?i).*_MTL\.txt"):
        name = found[0].rsplit("/", 1)[-1][: -len("_MTL.txt")]
        return _landsat(container, container.read(found[0]).decode("utf-8", "replace"), name)
    raise NotRecognised(
        f"{path.name} was not recognised as a Sentinel-1, Sentinel-2 or Landsat product."
    )
