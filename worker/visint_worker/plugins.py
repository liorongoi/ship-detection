"""Loads the algorithm of a plug-in. Only the worker does this, never the service.

An algorithm is an object with `find(tiles)`, which gives a list of finds for each tile. The app
brings three kinds of its own: a Python module, a model file, and a command. Whatever the kind,
the rest of the app sees only a `Runner`.
"""

from __future__ import annotations

import importlib.util
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import numpy as np
import torch
from numpy.typing import NDArray
from pyproj import CRS
from rasterio.transform import Affine
from visint_contracts.detector import RawDetection, Satellite
from visint_contracts.plugin import Command, Detector, Model, Plugin, read_plugin

from .products import Product
from .scenes import Scene
from .tiling import Tile


class ModelError(Exception):
    """The algorithm cannot run. The message is written for the operator."""


@dataclass(frozen=True)
class Piece:
    """One tile, as an algorithm gets it."""

    pixels: NDArray[np.float32]  # bands, rows, columns; 0 where there is no data
    tile: Tile
    transform: Affine  # from pixels of this tile to metres on the map
    crs: CRS


@dataclass(frozen=True)
class Learned:
    """What the operator's own training made of an algorithm (DET-9)."""

    folder: Path
    file: str
    sha256: str
    version: str


@dataclass(frozen=True)
class Check:
    """What an algorithm gets to check and measure its finds with, before they are saved."""

    scene: Scene
    product: Product
    land: Path | None  # the coastline, for `visint_worker.land.LandMap`
    say: Callable[[dict], None]  # `{"stage": "..."}` tells the operator what is under way
    paused: Callable[[], bool]


@dataclass(frozen=True)
class Setup:
    """What an algorithm may use on this computer."""

    folder: Path  # of the plug-in
    satellite: Satellite
    detector: Detector
    cutoff: float  # finds with this score or less are hidden from the operator
    device: torch.device
    threads: int | None = None  # the operator's limit; nothing: as many as help
    allow_graphics: bool = True  # Intel graphics
    scratch: Path | None = None  # for files that the job needs only while it runs
    learned: Learned | None = None  # only for a detector with `learns`


class Algorithm(Protocol):
    """What `load(setup)` of a Python plug-in gives. Everything but `find` may be left out."""

    # How many tiles it takes at once. The app halves a group that does not fit the card.
    at_once: int
    ran_on: str  # shown beside the result, such as the name of a graphics card

    def worth(self, pixels: NDArray[np.float32]) -> bool:
        """False if a quick look at the first bands shows that nothing can be here."""
        ...

    def find(self, tiles: Sequence[Piece]) -> Sequence[Sequence[RawDetection]]:
        """The finds in each tile, in pixels from its top left corner."""
        ...

    def finish(self, scene: Scene, found: list[RawDetection]) -> list[RawDetection]:
        """Changes or drops finds after the tiles are joined, in pixels of the image."""
        ...

    def check(self, job: Check, found: list[dict]) -> bool:
        """Adds to the finds as they will be saved. False if it was paused before the end."""
        ...


class Runner:
    """One algorithm, with what the app adds to it."""

    def __init__(
        self, plugin: Plugin, detector: Detector, algorithm: Algorithm, version: str | None = None
    ) -> None:
        self.plugin, self.detector, self.algorithm = plugin, detector, algorithm
        self.version = version or plugin.version
        self.at_once: int | None = getattr(algorithm, "at_once", None)

    @property
    def ran_on(self) -> str:
        return getattr(self.algorithm, "ran_on", "Processor")

    def worth(self, pixels: NDArray[np.float32]) -> bool:
        look = getattr(self.algorithm, "worth", None)
        return bool(look(pixels)) if look else True

    def find(self, tiles: Sequence[Piece]) -> list[list[RawDetection]]:
        found = [list(finds) for finds in self.algorithm.find(tiles)]
        if len(found) != len(tiles):
            raise ModelError(
                f"The algorithm {self.plugin.name} gave {len(found)} lists for {len(tiles)} tiles."
            )
        for find in (one for finds in found for one in finds):
            if find.kind is not None and find.kind not in self.plugin.classes:
                raise ModelError(
                    f"The algorithm {self.plugin.name} found a {find.kind}, "
                    "which is not one of its classes."
                )
            if self.plugin.shape == "area" and not find.outline:
                raise ModelError(f"The algorithm {self.plugin.name} gave an area without outline.")
        return found

    def finish(self, scene: Scene, found: list[RawDetection]) -> list[RawDetection]:
        last = getattr(self.algorithm, "finish", None)
        return list(last(scene, found)) if last else found

    def check(self, job: Check, found: list[dict]) -> bool:
        look = getattr(self.algorithm, "check", None)
        if look is None:
            return True
        done = look(job, found)
        for kind in {find["kind"] for find in found if find.get("kind")}:
            if kind not in self.plugin.classes:
                raise ModelError(
                    f"The algorithm {self.plugin.name} found a {kind}, "
                    "which is not one of its classes."
                )
        return done is not False


def module(folder: Path, file: str):
    """The plug-in's own module. Others in its folder can be imported from it."""
    path = folder / file
    if not path.is_file():
        raise ModelError(f"The file {file} of the plug-in {folder.name} is missing.")
    spec = importlib.util.spec_from_file_location(f"visint_plugin_{path.stem}", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    sys.path.append(str(folder))  # last, so that it cannot take the place of the app's own parts
    spec.loader.exec_module(module)
    return module


def load(
    folder: Path,
    satellite: Satellite,
    device: torch.device,
    threads: int | None = None,
    allow_graphics: bool = True,
    scratch: Path | None = None,
    cutoff: float | None = None,
    learned: Learned | None = None,
) -> Runner:
    """The plug-in in this folder, ready for images of one satellite."""
    plugin = read_plugin(folder)
    detector = plugin.detector(satellite)
    if detector is None:
        raise ModelError(f"The plug-in {plugin.name} cannot read images of this satellite.")
    if learned and not detector.learns:
        raise ModelError("The trained version does not belong to this detector.")
    setup = Setup(
        folder,
        satellite,
        detector,
        detector.cutoff if cutoff is None else cutoff,
        device,
        threads,
        allow_graphics,
        scratch,
        learned,
    )
    if isinstance(detector.run, Model):
        from .models import ModelFile

        return Runner(plugin, detector, ModelFile(setup, tuple(plugin.classes)))
    if isinstance(detector.run, Command):
        from .commands import CommandTool

        return Runner(plugin, detector, CommandTool(setup))
    return Runner(
        plugin,
        detector,
        module(folder, detector.run.file).load(setup),
        learned.version if learned else None,
    )
