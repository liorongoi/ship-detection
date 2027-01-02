"""What lies in a folder of the operator, told by names and sizes. No file is opened here."""

from __future__ import annotations

import logging
import os
import stat
from pathlib import Path
from typing import Literal

from .jobs import JobProblem

log = logging.getLogger("visint.folders")

DEEPEST = 6  # folders in folders
ARCHIVES = (".zip", ".tar", ".tar.gz", ".tgz")
MOVIES = (".mp4", ".mov", ".avi", ".mkv", ".ts", ".mpg", ".mpeg", ".m4v", ".wmv")
PICTURES = (".tif", ".tiff", ".jpg", ".jpeg", ".png", ".jp2", ".ntf", ".nitf")
GONE = "The folder cannot be reached. Check the drive, or choose another one."

Kind = Literal["product", "movie", "picture"]


def products_in(folder: Path, closed: list[Path] | None = None) -> list[tuple[Path, Kind]]:
    """What lies in a folder and the folders in it, by its names alone.

    `closed` gets the folders inside that could not be read.
    """
    found = []

    def walk(place: Path, depth: int) -> None:
        with os.scandir(place) as entries:
            inside = sorted(entries, key=lambda entry: entry.name)
        if depth and is_product([entry.name.lower() for entry in inside]):
            found.append((place, "product"))
            return
        for entry in inside:
            name = entry.name.lower()
            if name.startswith((".", "~", "$")) or entry.is_symlink() or entry.is_junction():
                continue
            if entry.is_dir():
                if depth < DEEPEST:
                    try:
                        walk(Path(entry.path), depth + 1)
                    except OSError:  # one closed folder does not hide the others
                        log.warning("a folder inside a watched folder cannot be read")
                        if closed is not None:
                            closed.append(Path(entry.path))
            elif name.endswith(ARCHIVES):
                found.append((Path(entry.path), "product"))
            elif name.endswith(MOVIES):
                found.append((Path(entry.path), "movie"))
            elif name.endswith(PICTURES):
                found.append((Path(entry.path), "picture"))

    try:
        # A folder may be a product itself, but then there is nothing to watch.
        walk(folder, 0)
    except OSError as error:
        raise JobProblem(GONE) from error
    return found


def is_product(names: list[str]) -> bool:
    return any(
        name == "manifest.safe" or name.startswith("mtd_msil") or name.endswith("_mtl.txt")
        for name in names
    )


def signature(path: Path) -> str:
    """Changes while files are still being copied. Empty if there is nothing."""
    try:
        # A link is never followed: it may lead to a network, which learns who asks.
        files = [path, *path.rglob("*")]
        stats = [s for s in (file.lstat() for file in files) if stat.S_ISREG(s.st_mode)]
    except OSError:
        return ""
    if not stats:
        return ""
    newest = max(s.st_mtime_ns for s in stats)
    return f"{len(stats)} {sum(s.st_size for s in stats)} {newest}"
