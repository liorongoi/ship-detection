"""A small map server for tests: WMS, WMTS, map tiles, ArcGIS and WCS over files with a position."""

from __future__ import annotations

import base64
import contextlib
import io
import json
import math
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import numpy as np
import rasterio
from PIL import Image
from rasterio.enums import Resampling
from rasterio.io import MemoryFile
from rasterio.transform import from_bounds
from rasterio.warp import reproject

HALF = 20037508.342789244
XLINK = 'xmlns:xlink="http://www.w3.org/1999/xlink"'
UTM = {"left": 300000.0, "top": 2900040.0, "pixels": (40.0, 10.0)}  # a grid that is no web map


def drawn(paths, crs, box, width, height, count, kind, empty=0):
    """The files seen in this box, later ones only where the earlier ones have nothing."""
    out = np.full((count, height, width), empty, kind)
    place = from_bounds(*box, width, height)
    for path in paths:
        with rasterio.open(path) as file:
            one = np.full_like(out, empty)
            for band in range(count):
                reproject(
                    rasterio.band(file, min(band + 1, file.count)),
                    one[band],
                    dst_transform=place,
                    dst_crs=crs,
                    dst_nodata=empty,
                    resampling=Resampling.bilinear,
                )
        out = np.where((out == empty).all(axis=0), one, out)
    return out


class MapServer:
    """`maps` and `heights` are files. Every question is kept in `asked`."""

    def __init__(self, maps=(), heights=(), user=None, utm=32639, grid=UTM):
        self.maps, self.heights, self.user = list(maps), list(heights), user
        self.utm, self.grid, self.asked = utm, grid, []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                outer.asked.append(self.path)
                given = self.headers.get("authorization", "")
                inside = "/" + (user or "").replace(":", "/") + "/"
                if user and self.path.startswith(inside):
                    self.path = self.path[len(inside) - 1 :]
                elif user and given != "Basic " + base64.b64encode(user.encode()).decode():
                    self.path = "/refused"
                if self.path == "/refused":
                    status, kind, body = 401, "text/plain", b"no"
                else:
                    try:
                        status, kind, body = outer.answer(self.path)
                    except KeyError:
                        status, kind, body = 400, "text/plain", b"bad"
                with contextlib.suppress(BrokenPipeError, ConnectionResetError):
                    self.send_response(status)
                    self.send_header("content-type", kind)
                    self.send_header("content-length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)

            def log_message(self, *_):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.address = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    # ---- answers ----

    def answer(self, path):
        parts = urllib.parse.urlsplit(path)
        pairs = urllib.parse.parse_qsl(parts.query)
        asked = {k.lower(): v for k, v in pairs}
        where = [p for p in parts.path.split("/") if p]
        if where[0] in ("wms", "wmts", "wcs") and asked.get("request") == "GetCapabilities":
            if asked["service"].lower() != where[0]:
                return 400, "text/plain", b"bad"
            return 200, "text/xml", getattr(self, f"_{where[0]}")().encode()
        if where[0] == "wms":
            box = [float(v) for v in asked["bbox"].split(",")]
            if asked["crs"] == "EPSG:4326":  # north comes first in this version
                box = [box[1], box[0], box[3], box[2]]
            return self._picture(asked["crs"], box, int(asked["width"]), int(asked["height"]))
        if where[0] == "wmts":
            size = self.grid["pixels"][int(asked["tilematrix"])] * 256
            left = self.grid["left"] + int(asked["tilecol"]) * size
            top = self.grid["top"] - int(asked["tilerow"]) * size
            return self._picture(f"EPSG:{self.utm}", (left, top - size, left + size, top), 256, 256)
        if where[0] == "tiles":
            z, x, y = (int(v.split(".")[0]) for v in where[1:])
            size = 2 * HALF / 2**z
            left, top = x * size - HALF, HALF - y * size
            return self._picture("EPSG:3857", (left, top - size, left + size, top), 256, 256)
        if where[0] == "arcgis":
            return self._arcgis(where, asked)
        if where[0] == "wcs" and asked["request"] == "DescribeCoverage":
            return 200, "text/xml", self._grid_of_heights().encode()
        if where[0] == "wcs":
            sides = {}
            for k, v in pairs:
                if k == "subset":
                    name, rest = v[:-1].split("(")
                    sides[name] = [float(n) for n in rest.split(",")]
            (west, east), (south, north) = sides["E"], sides["N"]
            size = [max(2, math.ceil((b - a) / 30)) for a, b in (sides["E"], sides["N"])]
            return self._heights("EPSG:32639", (west, south, east, north), *size)
        return 404, "text/plain", b"nothing"

    def _picture(self, crs, box, width, height):
        seen = drawn(self.maps, crs, box, width, height, 3, "uint8")
        file = io.BytesIO()
        Image.fromarray(np.moveaxis(seen, 0, 2)).save(file, "JPEG", quality=100, subsampling=0)
        return 200, "image/jpeg", file.getvalue()

    def _heights(self, crs, box, width, height):
        seen = drawn(self.heights, crs, box, width, height, 1, "float32")
        with MemoryFile() as memory:
            about = {"crs": crs, "transform": from_bounds(*box, width, height)}
            with memory.open(
                driver="GTiff", width=width, height=height, count=1, dtype="float32", **about
            ) as file:
                file.write(seen)
            return 200, "image/tiff", memory.read()

    def _arcgis(self, where, asked):
        heights = where[-1] == "ImageServer" or where[-2] == "ImageServer"
        if where[-1].endswith("Server"):
            about = {"name": "Heights"} if heights else {"mapName": "Base map"}
            return 200, "application/json", json.dumps(about | {"maxImageWidth": 1024}).encode()
        box = [float(v) for v in asked["bbox"].split(",")]
        width, height = (int(v) for v in asked["size"].split(","))
        draw = self._heights if heights else self._picture
        return draw("EPSG:3857", box, width, height)

    def _wms(self):
        return """<?xml version="1.0"?><WMS_Capabilities version="1.3.0"
        xmlns="http://www.opengis.net/wms"><Service><Title>Test maps</Title></Service>
        <Capability><Request><GetMap><Format>image/png</Format><Format>image/jpeg</Format></GetMap>
        </Request><Layer><Title>All</Title><CRS>EPSG:4326</CRS>
        <Layer><Name>photo</Name><Title>Photo map</Title><CRS>EPSG:3857</CRS></Layer>
        <Layer><Name>degrees</Name><Title>In degrees</Title></Layer>
        </Layer></Capability></WMS_Capabilities>"""

    def _wmts(self):
        levels = "".join(
            f"""<TileMatrix><ows:Identifier>{n}</ows:Identifier>
            <ScaleDenominator>{pixel / 0.00028}</ScaleDenominator>
            <TopLeftCorner>{self.grid["left"]} {self.grid["top"]}</TopLeftCorner>
            <TileWidth>256</TileWidth><TileHeight>256</TileHeight>
            <MatrixWidth>{math.ceil(220000 / pixel / 256)}</MatrixWidth>
            <MatrixHeight>{math.ceil(220000 / pixel / 256)}</MatrixHeight></TileMatrix>"""
            for n, pixel in enumerate(self.grid["pixels"])
        )
        return f"""<?xml version="1.0"?><Capabilities version="1.0.0" {XLINK}
        xmlns="http://www.opengis.net/wmts/1.0" xmlns:ows="http://www.opengis.net/ows/1.1">
        <ows:ServiceIdentification><ows:Title>Test tiles</ows:Title></ows:ServiceIdentification>
        <ows:OperationsMetadata><ows:Operation name="GetTile"><ows:DCP><ows:HTTP>
        <ows:Get xlink:href="{self.address}/wmts?"/></ows:HTTP></ows:DCP></ows:Operation>
        </ows:OperationsMetadata><Contents><Layer><ows:Title>Photo map</ows:Title>
        <ows:Identifier>photo</ows:Identifier><Style isDefault="true">
        <ows:Identifier>default</ows:Identifier></Style><Format>image/jpeg</Format>
        <TileMatrixSetLink><TileMatrixSet>utm</TileMatrixSet></TileMatrixSetLink></Layer>
        <TileMatrixSet><ows:Identifier>utm</ows:Identifier>
        <ows:SupportedCRS>urn:ogc:def:crs:EPSG::{self.utm}</ows:SupportedCRS>{levels}
        </TileMatrixSet></Contents></Capabilities>"""

    def _grid_of_heights(self):
        return """<?xml version="1.0"?><wcs:CoverageDescriptions
        xmlns:wcs="http://www.opengis.net/wcs/2.0" xmlns:gml="http://www.opengis.net/gml/3.2">
        <wcs:CoverageDescription><gml:boundedBy>
        <gml:Envelope srsName="http://www.opengis.net/def/crs/EPSG/0/32639" axisLabels="E N">
        <gml:lowerCorner>399000 1676000</gml:lowerCorner>
        <gml:upperCorner>425000 1701000</gml:upperCorner></gml:Envelope></gml:boundedBy>
        </wcs:CoverageDescription></wcs:CoverageDescriptions>"""

    def _wcs(self):
        return """<?xml version="1.0"?><wcs:Capabilities version="2.0.1"
        xmlns:wcs="http://www.opengis.net/wcs/2.0" xmlns:ows="http://www.opengis.net/ows/2.0">
        <ows:ServiceIdentification><ows:Title>Test heights</ows:Title></ows:ServiceIdentification>
        <wcs:Contents><wcs:CoverageSummary><wcs:CoverageId>dem</wcs:CoverageId>
        </wcs:CoverageSummary></wcs:Contents></wcs:Capabilities>"""
