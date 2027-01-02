"""Reads one image in several processes at once.

Bending a Sentinel-1 image to the map takes much longer than finding its targets on a graphics
card. Inside one process GDAL makes the threads wait for each other, so each further reader is
a process with its own open image. The pixels are the same as those of a single reader.

A reader ends when its input closes, so none outlives the job, however the job ends.
"""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Iterator, Sequence
from contextlib import contextmanager, suppress
from pathlib import Path

import numpy as np
import psutil
import rasterio

from .limits import limit_memory
from .processes import QUIET
from .products import recognise
from .scenes import Pixels, open_scene
from .tiling import Tile

READER = (sys.executable, "-I", "-m", "visint_worker.cli", "read")
MOST = 6
CACHE = 256 * 1024**2  # bytes for each; GDAL would take a twentieth of all memory


def how_many(threads: int | None) -> int:
    """One core stays free for the detector. `threads` is the operator's limit (PER-12)."""
    cores = (psutil.cpu_count(logical=False) or 2) - 1
    return max(1, min(MOST, cores, threads or MOST))


class DistantScene:
    """The part of a scene that the search needs, read by another process."""

    def __init__(
        self, product: str, earlier: str | None, bands: Sequence[str], sea_level: bool = True
    ) -> None:
        self._process = subprocess.Popen(  # noqa: S603
            READER,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            **QUIET,
        )
        self._send([product, earlier, list(bands), sea_level])

    def _send(self, message: list) -> None:
        self._process.stdin.write(json.dumps(message).encode() + b"\n")
        self._process.stdin.flush()

    def _ask(self, what: str, tile: Tile) -> Pixels:
        self._send([what, *tile])
        header = self._process.stdout.readline()
        if not header:
            raise OSError("A reader of the image ended early.")
        shape = json.loads(header)
        pixels = np.empty(shape, np.float32)
        if pixels.size and self._process.stdout.readinto(memoryview(pixels).cast("B")) < (
            pixels.nbytes
        ):
            raise OSError("A reader of the image ended early.")
        return pixels

    def look(self, tile: Tile) -> Pixels:
        return self._ask("look", tile)

    def complete(self, tile: Tile, seen: Pixels) -> Pixels:
        rest = self._ask("rest", tile)
        return np.concatenate([seen, rest]) if len(rest) else seen

    def close(self) -> None:
        self._process.kill()  # it only reads, so nothing can be lost
        self._process.wait()
        self._process.stdout.close()
        with suppress(OSError):  # a request may still wait to be sent
            self._process.stdin.close()


@contextmanager
def more_readers(
    product: str, earlier: str | None, bands: Sequence[str], count: int, sea_level: bool = True
) -> Iterator[list]:
    readers: list[DistantScene] = []
    try:
        for _ in range(count):
            readers.append(DistantScene(product, earlier, bands, sea_level))
        yield readers
    finally:
        for reader in readers:
            reader.close()


def serve() -> None:
    """The reader's side: a line with what to open, then one line for each request."""
    limit_memory()
    lines, out = sys.stdin.buffer, sys.stdout.buffer
    *paths, bands, sea_level = json.loads(lines.readline())
    products = [recognise(Path(path), sea_level) if path else None for path in paths]
    with rasterio.Env(GDAL_CACHEMAX=CACHE), open_scene(*products, bands) as scene:
        seen = np.empty(0, np.float32)
        for line in lines:
            what, *place = json.loads(line)
            tile = Tile(*place)
            if what == "look":
                answer = seen = scene.look(tile)
            else:
                answer = scene.complete(tile, seen)[len(seen) :]
            out.write(json.dumps(answer.shape).encode() + b"\n")
            out.write(np.ascontiguousarray(answer, np.float32).data)
            out.flush()
