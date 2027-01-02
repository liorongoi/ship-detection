"""Reads what a map or height service says that it offers (GEO-2).

It follows the connectors of georeg, the geo-registration project. Nothing here asks a service.
"""

from __future__ import annotations

import json
import re
import urllib.parse
from dataclasses import replace
from functools import lru_cache
from typing import Any

from defusedxml.ElementTree import fromstring
from pyproj import CRS, Transformer
from pyproj.exceptions import ProjError

from .map_addresses import unsigned, with_query
from .map_model import MERCATOR, Kept, Layer, Offer, north_first, unit_m
from .problems import JobProblem

OGC_PIXEL_M = 0.28e-3  # what a scale denominator of a WMTS refers to
ARCGIS = re.compile(r"/(MapServer|ImageServer)/?$")
NO_SERVICE = "This address did not answer as a map service. Check it, and try again."
REFUSED = "The service refused the question. Check the address and the user."
VERSIONS = {"wmts": "1.0.0", "wms": "1.3.0", "wcs": "2.0.1"}

MOST_GRIDS = 10_000  # of one layer. EPSG has fewer that a map would use


def kinds_of(one: Kept) -> tuple[str, ...]:
    """The kinds that a service may be, by its address. Each is asked until one answers."""
    path = urllib.parse.urlsplit(one.address).path
    if "{z}" in one.address:
        if one.purpose != "map":
            raise JobProblem("These are map tiles. Heights come from a WCS or ArcGIS service.")
        return ("xyz",)
    if match := ARCGIS.search(path):
        if one.purpose == "heights" and match[1] == "MapServer":
            raise JobProblem("A MapServer gives pictures, not heights. Use an ImageServer.")
        return ("arcgis",)
    kinds = ("wcs",) if one.purpose == "heights" else ("wmts", "wms")
    said = one.address.lower()
    return tuple(k for k in kinds if k in said) or kinds


def question(one: Kept, kind: str) -> str:
    """The address at which a service says what it offers."""
    if kind == "arcgis":
        return with_query(one.address, {"f": "json"})
    if one.address.lower().endswith(".xml"):  # it is the answer already, in a file
        return one.address
    query = {"service": kind.upper(), "request": "GetCapabilities", "version": VERSIONS[kind]}
    return with_query(one.address, query)


def read(one: Kept, kind: str, answer: bytes) -> tuple[Kept, Offer]:
    """The source with all that its requests need, and what can be chosen of it."""
    try:
        if kind == "arcgis":
            return read_arcgis(one, answer)
        reader = {"wms": read_wms, "wmts": read_wmts, "wcs": read_wcs}[kind]
        return reader(one, _root(kind, answer))
    except (ValueError, OverflowError, RecursionError) as error:
        raise JobProblem(NO_SERVICE) from error


def _root(kind: str, answer: bytes):
    try:
        root = fromstring(answer)
    except Exception as error:  # the parser has many kinds of them
        raise JobProblem(NO_SERVICE) from error
    name = _local(root.tag)
    if name in ("ServiceExceptionReport", "ExceptionReport"):
        raise JobProblem(REFUSED)
    right = ("WMS_Capabilities", "WMT_MS_Capabilities") if kind == "wms" else ("Capabilities",)
    if name not in right or (kind != "wms" and _first(root, "Contents") is None):
        raise JobProblem(NO_SERVICE)
    return root


def read_arcgis(one: Kept, answer: bytes) -> tuple[Kept, Offer]:
    server = ARCGIS.search(urllib.parse.urlsplit(one.address).path)[1]  # type: ignore[index]
    try:
        found = json.loads(answer)
    except ValueError as error:
        raise JobProblem(NO_SERVICE) from error
    if not isinstance(found, dict) or "error" in found:
        raise JobProblem(REFUSED)
    most = found.get("maxImageWidth")
    side = min(most, 2048) if isinstance(most, int) and most > 0 else 2048
    title = str(found.get("mapName") or found.get("name") or "")[:200]
    return (
        replace(
            one,
            kind="arcgis",
            about=one.about | {"server": server, "side": max(256, side)},
            credit=str(found.get("copyrightText") or "")[:300],
        ),
        Offer(title, []),
    )


def read_wms(one: Kept, root) -> tuple[Kept, Offer]:
    layers: list[Layer] = []
    formats = [
        (f.text or "").strip()
        for get in _all(root, "GetMap")
        for f in get
        if _local(f.tag) == "Format"
    ]
    form = next((f for f in ("image/png", "image/jpeg") if f in formats), "image/png")

    def walk(node, above: dict[str, str]) -> None:
        # Only numbers of EPSG are taken. Any other text could name a file for PROJ to open.
        said = [(c.text or "").strip() for c in node if _local(c.tag) in ("CRS", "SRS")]
        known = above | {code: c for c in reversed(said[:MOST_GRIDS]) if (code := code_of(c))}
        name = _text(node, "Name")
        if name:
            best = next((c for c in (MERCATOR, "EPSG:4326", "OGC:CRS84", *known) if c in known), "")
            if best:
                about = {
                    "crs": best,
                    "called": known[best],  # some services know it only by its older name
                    "format": form,
                    "version": root.get("version", "1.3.0"),
                }
                layers.append(Layer(name, _text(node, "Title") or name, about))
        for child in node:
            if _local(child.tag) == "Layer":
                walk(child, known)

    capability = _first(root, "Capability")
    for node in capability if capability is not None else ():
        if _local(node.tag) == "Layer":
            walk(node, {})
    if not layers:
        raise JobProblem("The service offers no layer that can be used here.")
    return replace(one, kind="wms"), Offer(_title(root), layers)


def read_wmts(one: Kept, root) -> tuple[Kept, Offer]:
    contents = _first(root, "Contents")
    sets = {}
    for node in contents:
        if _local(node.tag) == "TileMatrixSet" and (found := _matrices(node)):
            sets[_text(node, "Identifier")] = found
    kvp = next(
        (
            href
            for operation in _all(root, "Operation")
            if operation.get("name") == "GetTile"
            for get in _all(operation, "Get")
            if (href := next((v for k, v in get.attrib.items() if _local(k) == "href"), ""))
        ),
        "",
    )
    kvp = unsigned(kvp, one)
    layers = []
    for node in contents:
        if _local(node.tag) != "Layer":
            continue
        links = [_text(x, "TileMatrixSet") for x in node if _local(x.tag) == "TileMatrixSetLink"]
        # The grid of most web maps comes first, because such a map can also be shown.
        usable = sorted((s for s in links if s in sets), key=lambda s: sets[s]["crs"] != MERCATOR)
        formats = [(f.text or "") for f in node if _local(f.tag) == "Format"]
        form = next((f for f in ("image/jpeg", "image/png") if f in formats), None)
        if not usable or not form:
            continue
        address = next(
            (
                r.get("template", "")
                for r in node
                if _local(r.tag) == "ResourceURL"
                and r.get("resourceType") == "tile"
                and r.get("format") == form
            ),
            "",
        )
        styles = [s for s in node if _local(s.tag) == "Style"]
        chosen = next((s for s in styles if s.get("isDefault") == "true"), *styles[:1] or [None])
        about = {
            "format": form,
            "style": _text(chosen, "Identifier") if chosen is not None else "default",
            "set": usable[0],
            "template": unsigned(address, one),
            "kvp": kvp,
        } | sets[usable[0]]
        name = _text(node, "Identifier")
        layers.append(Layer(name, _text(node, "Title") or name, about))
    if not layers:
        raise JobProblem("The service offers no layer that can be used here.")
    return replace(one, kind="wmts"), Offer(_title(root), layers)


def read_wcs(one: Kept, root) -> tuple[Kept, Offer]:
    layers = [
        Layer(name, _text(node, "Title") or name, {})
        for node in _all(root, "CoverageSummary")
        if (name := _text(node, "CoverageId"))
    ]
    if not layers:
        raise JobProblem("The service offers no layer that can be used here.")
    return replace(one, kind="wcs"), Offer(_title(root), layers)


def describe(one: Kept) -> str:
    """The address at which a WCS says how the heights of its layer lie."""
    query = {"service": "WCS", "request": "DescribeCoverage", "version": VERSIONS["wcs"]}
    return with_query(one.address, query | {"coverageId": one.layer})


def read_coverage(one: Kept, answer: bytes) -> Kept:
    """The source with the grid of its heights, and the names that the service has for the axes."""
    try:
        envelope = _first(fromstring(answer), "Envelope")
        crs = code_of(envelope.get("srsName", ""))
        labels = envelope.get("axisLabels", "").split()[:2]
        low, high = ([float(v) for v in _text(envelope, n).split()[:2]]
                     for n in ("lowerCorner", "upperCorner"))  # fmt: skip
        if crs is None or not all(re.fullmatch(r"[\w.-]{1,40}", n) for n in labels):
            raise ValueError("a grid that is not known here")
        spot = [(a + b) / 2 for a, b in zip(low, high, strict=True)]
        if north_first(crs):
            labels, spot = labels[::-1], spot[::-1]
        across, up = labels
        lon, lat = Transformer.from_crs(crs, "OGC:CRS84", always_xy=True).transform(*spot)
        if not (-180 <= lon <= 180 and -90 <= lat <= 90):
            raise ValueError("a place that is not on the earth")
    except Exception as error:  # the parser has many kinds of them
        raise JobProblem(
            "The service does not say how its heights lie. Choose another layer."
        ) from error
    grid = {"crs": crs, "axes": [across, up], "middle": [lon, lat]}
    return replace(one, about=one.about | grid)


# ---- finding things in the answers ----


def _local(tag: Any) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _first(node, name: str):
    return next((c for c in node.iter() if _local(c.tag) == name), None)


def _all(node, name: str) -> list:
    return [c for c in node.iter() if _local(c.tag) == name]


def _text(node, name: str) -> str:
    """Of a child, and not of what lies deeper."""
    return next(((c.text or "").strip()[:500] for c in node if _local(c.tag) == name), "")


def _title(root) -> str:
    service = next((_first(root, n) for n in ("Service", "ServiceIdentification")
                    if _first(root, n) is not None), None)  # fmt: skip
    return _text(service, "Title") if service is not None else ""


@lru_cache(20_000)
def code_of(name: str) -> str | None:
    """EPSG:3857 for any of the ways to write it, or None if it is not known here."""
    if re.search(r"(CRS:?84|OGC:.*CRS84)$", name):
        return "OGC:CRS84"
    match = re.search(r"EPSG:(?:[\d.]*:)?(\d+)$", name) or re.search(r"EPSG/[\d.]+/(\d+)$", name)
    if not match:
        return None
    code = "3857" if match[1] in ("900913", "3785", "102100") else match[1]
    try:
        CRS.from_epsg(int(code))
    except ProjError:
        return None
    return f"EPSG:{code}"


def _matrices(node) -> dict[str, Any] | None:
    crs = code_of(_text(node, "SupportedCRS"))
    if crs is None:
        return None
    levels = []
    try:
        swap, unit = north_first(crs), unit_m(crs)
        for m in node:
            if _local(m.tag) != "TileMatrix":
                continue
            a, b = (float(v) for v in _text(m, "TopLeftCorner").split())
            left, top = (b, a) if swap else (a, b)
            levels.append(
                {
                    "name": _text(m, "Identifier"),
                    "pixel": float(_text(m, "ScaleDenominator")) * OGC_PIXEL_M / unit,
                    "left": left,
                    "top": top,
                    "side": [int(_text(m, "TileWidth")), int(_text(m, "TileHeight"))],
                    "count": [int(_text(m, "MatrixWidth")), int(_text(m, "MatrixHeight"))],
                }
            )
    except ValueError:
        return None
    good = [v for v in levels if v["pixel"] > 0 and all(0 < s <= 4096 for s in v["side"])]
    return {"crs": crs, "levels": good} if good else None
