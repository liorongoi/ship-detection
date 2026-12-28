"""What a plug-in is: a folder with `plugin.json`, and whatever its algorithm needs.

The app knows an algorithm only through this file. The service reads it without running
anything of the plug-in; only the worker loads the algorithm itself. docs/plugins.md tells
how to write one.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from .detector import Confidence, Satellite

ABOUT = "plugin.json"
NAME = r"^[a-z0-9][a-z0-9_-]{0,39}$"
BANDS = {
    Satellite.SENTINEL_1: ("VV", "VH"),
    Satellite.SENTINEL_2: ("B02", "B03", "B04", "B05", "B06", "B07", "B08", "B11", "B12"),
    Satellite.LANDSAT_8: tuple(f"B{n}" for n in range(1, 12)),
    Satellite.LANDSAT_9: tuple(f"B{n}" for n in range(1, 12)),
}
Feature = Literal["motion", "ais", "wakes"]
# Letters only, because it goes into the words of the page, its messages and the report.
Name = Annotated[str, Field(pattern=r"^[A-Za-zא-ת][A-Za-zא-ת -]{1,23}$")]
PART = "[A-Za-z0-9_-][A-Za-z0-9._-]{0,99}"
FileName = Annotated[str, Field(pattern=f"^{PART}$")]
FilePath = Annotated[str, Field(pattern=f"^({PART}/){{0,4}}{PART}$")]


class PluginError(Exception):
    """The plug-in cannot be used. The message is written for whoever installs it."""


class Part(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Words(Part):
    """The same in each language of the app."""

    en: str = Field(min_length=1, max_length=80)
    he: str = Field(min_length=1, max_length=80)


class Noun(Part):
    """What the app calls one of the things, in place of "target". See `named` below."""

    en: tuple[Name, Name] = ("target", "targets")  # one, several
    he: tuple[Name, Name, Name] = ("מטרה", "מטרות", "מטרת")  # one, several, one of something


class EarlierImage(Part):
    """The older radar image of the same place that an algorithm compares with (DET-5)."""

    ideal_age_days: int
    oldest_days: int
    newest_days: int


class Sure(Part):
    """How sure a score is, measured on reviewed targets. Without it, the score itself counts."""

    slope: float
    offset: float


class Python(Part):
    """A module with `load(setup)`, for any algorithm that Python can run."""

    kind: Literal["python"]
    file: FileName = "plugin.py"


class Model(Part):
    """An ONNX file, run by the app itself. The plug-in needs no code."""

    kind: Literal["model"]
    file: FileName
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")  # so that no other file is loaded (SEC-4)
    # boxes: outputs of N x 4 corners, N scores, and N class numbers if there are classes.
    # yolo: one output of 1 x (4 + classes) x N, middles and sizes.
    # mask: one output of 1 x classes x height x width.
    output: Literal["boxes", "yolo", "mask"]
    # Each band is made (value - subtract) / divide. One number counts for all bands.
    subtract: tuple[float, ...] = (0.0,)
    divide: tuple[float, ...] = (1.0,)
    most: float | None = None  # brighter pixels are cut to this first
    # For a mask: what makes its numbers a chance from 0 to 1, and which count as found.
    activation: Literal["none", "sigmoid", "softmax"] = "none"
    background: bool = False  # the first class is "nothing here"
    threshold: float = Field(0.5, gt=0, lt=1)


class Command(Part):
    """A program that reads a GeoTIFF and writes GeoJSON."""

    kind: Literal["command"]
    # `{input}` and `{output}` become paths, and `{python}` the app's own Python.
    command: tuple[str, ...] = Field(min_length=1)
    coordinates: Literal["degrees", "pixels"] = "degrees"
    longest_seconds: int = Field(1800, ge=1)

    @model_validator(mode="after")
    def _complete(self) -> Self:
        for needed in ("{input}", "{output}"):
            if not any(needed in part for part in self.command):
                raise ValueError(f"the command does not mention {needed}")
        return self


class Detector(Part):
    """The part of a plug-in for some of the satellites."""

    satellites: tuple[Satellite, ...] = Field(min_length=1)
    bands: tuple[str, ...] = Field(min_length=1)
    tile_size: int = Field(512, ge=32, le=8192)
    overlap: int = Field(64, ge=0)
    cutoff: float = Field(0.5, ge=0.05, lt=1)
    smallest_m: float = Field(0, ge=0)
    same_within_px: float = Field(10, gt=0)  # two finds this near are one target
    confidence: Sure | None = None
    confidence_alone: Sure | None = None  # without an earlier image
    earlier_image: EarlierImage | None = None
    # The network, and its version, that can be trained on reviewed targets. Needs `learn` in the
    # Python module. Trained versions belong to this name and are not used with another.
    learns: str | None = Field(None, min_length=1, max_length=60)
    run: Annotated[Python | Model | Command, Field(discriminator="kind")]

    @model_validator(mode="after")
    def _fits(self) -> Self:
        if self.overlap >= self.tile_size:
            raise ValueError("overlap must be smaller than tile_size")
        for satellite in self.satellites:
            if unknown := [b for b in self.bands if b not in BANDS[satellite]]:
                raise ValueError(f"{satellite.value} has no band {', '.join(unknown)}")
        if self.learns and not isinstance(self.run, Python):
            raise ValueError("only Python can learn")
        if self.earlier_image and self.satellites != (Satellite.SENTINEL_1,):
            raise ValueError("earlier_image works only for S1")
        if isinstance(self.run, Model):
            count = len(self.bands) * (2 if self.earlier_image else 1)
            for name in ("subtract", "divide"):
                if len(getattr(self.run, name)) not in (1, count):
                    raise ValueError(f"{name} needs 1 number, or {count}")
            if 0 in self.run.divide:
                raise ValueError("divide holds a 0")
        return self

    def sure(self, score: float, alone: bool = False) -> float:
        scale = (self.confidence_alone if alone else None) or self.confidence
        return Confidence(scale.slope, scale.offset)(score) if scale else round(score, 3)


class Plugin(Part):
    name: str = Field(pattern=NAME)
    title: Words
    noun: Noun = Noun()
    # What nobody can tell about one of them from an image. The chat assistant says so when asked.
    unknown: str = Field("owner, contents, name or purpose", min_length=1, max_length=200)
    version: str = Field(pattern=r"^[\w.+-]{1,20}$")
    where: Literal["sea", "land", "anywhere"] = "anywhere"
    shape: Literal["box", "area"] = "box"
    classes: dict[Annotated[str, Field(pattern=NAME)], Words] = {}
    features: tuple[Feature, ...] = ()
    # Big files that are not kept with the code, and their checksums. A build without them stops.
    files: dict[FilePath, Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]] = {}
    detectors: tuple[Detector, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _one_each(self) -> Self:
        every = [s for d in self.detectors for s in d.satellites]
        if len(set(every)) < len(every):
            raise ValueError("two detectors are for the same satellite")
        if any(len(name) > 24 for name in self.classes):
            raise ValueError("the name of a class is longer than 24 letters")
        for one in self.detectors:
            if isinstance(one.run, Model) and one.run.output == "mask" and self.shape != "area":
                raise ValueError('a mask needs "shape": "area"')
        return self

    def detector(self, satellite: str) -> Detector | None:
        return next((d for d in self.detectors if satellite in d.satellites), None)


def read_plugin(folder: Path) -> Plugin:
    try:
        plugin = Plugin.model_validate_json((folder / ABOUT).read_text("utf-8"))
    except (OSError, UnicodeDecodeError) as error:
        raise PluginError(f"The plug-in {folder.name} has no {ABOUT} that can be read.") from error
    except ValidationError as error:
        first = error.errors()[0]
        place = ".".join(str(part) for part in first["loc"])
        why = re.sub(r"^Value error, ", "", first["msg"])
        raise PluginError(f"The {ABOUT} of {folder.name} is not valid: {place}: {why}") from error
    if plugin.name != folder.name:
        raise PluginError(f"The folder {folder.name} must have the plug-in's name, {plugin.name}.")
    return plugin


def named(text: str, noun: Noun) -> str:
    """The app says "target" everywhere. This puts the plug-in's own word in its place.

    Not in names of files and the like, where the word is a part of something longer.
    """

    def english(found: re.Match) -> str:
        article, start, many = found.groups()
        word = noun.en[bool(many)]
        if article:
            article = f"{article[0]}{'n' if word[0].lower() in 'aeiou' else ''} "
        return f"{article or ''}{word[0].upper() if start == 'T' else word[0]}{word[1:]}"

    text = re.sub(r"(\b[Aa] )?(?<![\w/\\.-])([Tt])arget(s?)(?![\w/\\-]|\.\w)", english, text)
    # A prefix, such as the article, may stand before it.
    endings = dict(zip(("ה", "ות", "ת"), noun.he, strict=True))
    return re.sub(r"מטר(ות|ה|ת)(?![א-ת])", lambda found: endings[found[1]], text)


def find_plugins(folder: Path) -> tuple[dict[str, Plugin], list[str]]:
    """The plug-ins that can be used, by name, and what is wrong with the others."""
    found, problems = {}, []
    for file in sorted(folder.glob(f"*/{ABOUT}")):
        try:
            found[file.parent.name] = read_plugin(file.parent)
        except PluginError as error:
            problems.append(str(error))
    return found, problems
