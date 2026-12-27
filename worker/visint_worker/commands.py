"""Runs a program of someone else on each tile: a GeoTIFF goes in, and GeoJSON comes out.

The app cannot see what such a program does. So only plug-ins that came with the installed app
are used, and never one from a library or a backup.
"""

from __future__ import annotations

import json
import math
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path

import rasterio
from pyproj import Transformer
from visint_contracts.detector import RawDetection
from visint_contracts.plugin import Command

from .plugins import ModelError, Piece, Setup
from .processes import QUIET
from .tiling import around, polygon

MOST_FINDS = 100_000  # in one tile


class CommandTool:
    at_once = 1
    ran_on = "Processor"

    def __init__(self, setup: Setup) -> None:
        self._setup = setup
        self._about: Command = setup.detector.run
        self._command = [self._program(), *self._about.command[1:]]

    def _program(self) -> str:
        """The app's own Python, a program in the plug-in's folder, or one that is installed."""
        name = self._about.command[0]
        if name == "{python}":
            return sys.executable
        inside = self._setup.folder / name
        if found := str(inside) if inside.is_file() else shutil.which(name):
            return found
        raise ModelError(f"The program {name} of the plug-in was not found.")

    def find(self, tiles: Sequence[Piece]) -> list[list[RawDetection]]:
        return [self._one(piece) for piece in tiles]

    def _one(self, piece: Piece) -> list[RawDetection]:
        with tempfile.TemporaryDirectory(
            prefix="tile-", dir=self._setup.scratch, ignore_cleanup_errors=True
        ) as folder:
            given, answer = Path(folder) / "input.tif", Path(folder) / "output.geojson"
            self._write(piece, given)
            paths = {"{input}": str(given), "{output}": str(answer), "{python}": sys.executable}
            self._run([_filled(part, paths) for part in self._command])
            try:
                content = json.loads(answer.read_text("utf-8"))
                return self._read(content, piece)
            except (OSError, ValueError, KeyError, TypeError, IndexError) as error:
                raise ModelError(
                    "The program of the plug-in ended without a GeoJSON file that can be read."
                ) from error

    def _write(self, piece: Piece, path: Path) -> None:
        count, height, width = piece.pixels.shape
        with rasterio.open(
            path,
            "w",
            driver="GTiff",
            count=count,
            height=height,
            width=width,
            dtype="float32",
            crs=piece.crs.to_wkt(),
            transform=piece.transform,
            nodata=0,
        ) as file:
            file.write(piece.pixels)
            bands = self._setup.detector.bands
            file.descriptions = [*bands, *(f"earlier {band}" for band in bands)][:count]

    def _run(self, command: list[str]) -> None:
        try:
            done = subprocess.run(  # noqa: S603
                command,
                cwd=self._setup.folder,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                timeout=self._about.longest_seconds,
                check=False,
                **QUIET,
            )
        except subprocess.TimeoutExpired as error:
            raise ModelError("The program of the plug-in took too long and was stopped.") from error
        except OSError as error:
            raise ModelError("The program of the plug-in could not be started.") from error
        if done.returncode:
            words = done.stdout.decode("utf-8", "replace").strip()
            print(words[-4000:], file=sys.stderr)  # into the log of the job
            raise ModelError(f"The program of the plug-in failed with code {done.returncode}.")

    def _read(self, content: dict, piece: Piece) -> list[RawDetection]:
        features = content["features"]
        if len(features) > MOST_FINDS:
            raise ModelError("The program of the plug-in found more than 100000 things in a tile.")
        place = _places(piece) if self._about.coordinates == "degrees" else _same
        return [find for one in features for find in _finds(one, place)]


def _filled(part: str, paths: dict[str, str]) -> str:
    for name, path in paths.items():
        part = part.replace(name, path)
    return part


def _same(x: float, y: float) -> tuple[float, float]:
    return float(x), float(y)


def _places(piece: Piece):
    """From degrees to pixels of the tile."""
    to_metres = Transformer.from_crs("EPSG:4326", piece.crs, always_xy=True)
    to_pixels = ~piece.transform

    def place(lon: float, lat: float) -> tuple[float, float]:
        return to_pixels * to_metres.transform(lon, lat)

    return place


def _finds(feature: dict, place) -> list[RawDetection]:
    """One for a point or a polygon, and one for each part of a multipolygon."""
    about, shape = feature.get("properties") or {}, feature["geometry"]
    score = float(about.get("score", 1.0))
    if not 0 <= score <= 1:
        raise ValueError("a score is from 0 to 1")

    def number(name: str) -> float | None:
        value = about.get(name)
        if value is not None and not math.isfinite(value := float(value)):
            raise ValueError(name)
        return value

    values = {name: number(name) for name in ("length_m", "width_m", "heading", "speed_kn")}
    values |= {"kind": about.get("class"), "moving": about.get("moving")}
    if shape["type"] == "Point":
        x, y = place(*shape["coordinates"][:2])
        if not (math.isfinite(x) and math.isfinite(y)):
            raise ValueError("a point that is not on the map")
        return [RawDetection(x, y, score, **values)]
    parts = {"Polygon": lambda c: [c], "MultiPolygon": lambda c: c}[shape["type"]](
        shape["coordinates"]
    )
    found = []
    for rings in parts:
        outline = tuple(tuple(place(*point[:2]) for point in ring) for ring in rings)
        if polygon(outline).area:
            found.append(around(RawDetection(0, 0, score, **values), outline))
    return found
