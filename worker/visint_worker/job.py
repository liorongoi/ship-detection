"""One detection job, run in its own process and saved as it goes.

The service starts this with a job folder and talks to it through its input and
output. `pause` on the input, or the input closing because the service is gone, ends
the work after the current group of tiles. Progress goes to the output, one JSON
object per line.

The folder holds:
  order.json    what to do, written by the service and never changed afterwards
  tiles.jsonl   one line per finished group of tiles; a new process carries on from it
  result.json   the targets, written when all tiles are done

Killing the process at any moment loses only the group it was working on.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import BinaryIO, TextIO

import torch
from visint_contracts.detector import RawDetection, Satellite, TargetDetection
from visint_contracts.plugin import PluginError, read_plugin

from .area import inside, touches
from .clouds import Clouds, read_clouds
from .detect import finish, in_order, join, search
from .device import DeviceChoice, choose_device
from .land import LandMap
from .plugins import Check, Learned, ModelError, Runner, load
from .priority import lower_priority
from .products import Product, ProductError, recognise
from .readers import DistantScene, how_many, more_readers
from .scenes import Scene, open_scene
from .shape import measured
from .tiling import Tile, plan_tiles

ORDER, TILES, RESULT = "order.json", "tiles.jsonl", "result.json"
PAUSED = 3  # exit code
SAVE_SECONDS = 5.0


@dataclass(frozen=True)
class Order:
    """Frozen when the job is made, so that a continued job gives the same result (JOB-5)."""

    product: str
    plugin: str  # the folder of the algorithm
    earlier: str | None = None
    land: str | None = None
    area: list[tuple[float, float]] | None = None  # longitude and latitude
    cutoff: float | None = None
    threads: int | None = None
    allow_gpu: bool = True
    learned: dict | None = None  # the operator's own training of the detector
    move: Sequence[float] = (0, 0)  # by geo-registration, metres to the east and to the north
    sea_level: bool = False  # see `Product`; not in orders from before the app knew it

    @classmethod
    def read(cls, folder: Path) -> Order:
        return cls(**json.loads((folder / ORDER).read_text("utf-8")))

    def write(self, folder: Path) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        write_whole(folder / ORDER, json.dumps(asdict(self)))


class JobError(Exception):
    """The job cannot go on. The message is written for the operator."""


def write_whole(path: Path, text: str) -> None:
    """Leaves either the old file or the complete new one, whatever happens."""
    new = path.with_name(path.name + ".new")
    with new.open("w", encoding="utf-8") as file:
        file.write(text)
        file.flush()
        os.fsync(file.fileno())
    os.replace(new, path)


@contextmanager
def only_one(folder: Path, wait_seconds: float = 60) -> Iterator[None]:
    """Keeps out a second worker: after a crash of the service, the old one may still be ending."""
    deadline = time.monotonic() + wait_seconds
    with (folder / "lock").open("a+b") as file:
        while not _lock(file):
            if time.monotonic() > deadline:
                raise JobError("This image is still being processed by an earlier run. Try again.")
            time.sleep(0.2)
        yield  # the system releases the lock when the process ends, however it ends


def _lock(file: BinaryIO) -> bool:
    try:
        if sys.platform == "win32":
            import msvcrt

            file.seek(0)
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    return True


def _find(kept: dict) -> RawDetection:
    if kept.get("box"):
        kept["box"] = tuple(kept["box"])
    if kept.get("outline"):
        kept["outline"] = tuple(tuple(tuple(p) for p in ring) for ring in kept["outline"])
    return RawDetection(**kept)


class Progress:
    """The finished groups of tiles, on disk."""

    def __init__(self, folder: Path) -> None:
        self.path = folder / TILES
        self.about: dict | None = None
        self.done = self.skipped = 0
        self.found: list[RawDetection] = []
        self._read()
        self._file: TextIO | None = None
        self._saved = time.monotonic()

    def _read(self) -> None:
        if not self.path.is_file():
            return
        good = 0
        with self.path.open("rb") as file:
            for line in file:
                try:
                    if not line.endswith(b"\n"):
                        break
                    self._take(json.loads(line))
                except (ValueError, KeyError, TypeError):
                    break  # cut short by a crash; everything before it is complete
                good += len(line)
        if good < self.path.stat().st_size:
            os.truncate(self.path, good)

    def _take(self, entry: dict) -> None:
        if self.about is None:
            self.about = entry
            return
        targets = [_find(one) for one in entry["targets"]]
        self.done += entry["tiles"]
        self.skipped += entry["skipped"]
        self.found += targets

    def start(self, about: dict) -> None:
        if self.about is None:
            self._write(about, sync=True)
            self.about = about

    def add(self, tiles: int, skipped: int, targets: list[RawDetection]) -> None:
        entry = {
            "tiles": tiles,
            "skipped": skipped,
            "targets": [{k: v for k, v in asdict(s).items() if v is not None} for s in targets],
        }
        self._write(entry, sync=time.monotonic() - self._saved > SAVE_SECONDS)
        self.done += tiles
        self.skipped += skipped
        self.found += targets

    def _write(self, entry: dict, sync: bool) -> None:
        if self._file is None:
            self._file = self.path.open("a", encoding="utf-8", newline="\n")
        self._file.write(json.dumps(entry) + "\n")
        self._file.flush()  # survives the end of this process
        if sync:
            os.fsync(self._file.fileno())  # survives a power cut
            self._saved = time.monotonic()

    def close(self) -> None:
        if self._file:
            self._file.flush()
            os.fsync(self._file.fileno())
            self._file.close()
            self._file = None


def _useful(
    scene: Scene, tiles: list[Tile], order: Order, clouds: Clouds | None, where: str
) -> list[Tile]:
    """Leaves out tiles outside the drawn area, and where nothing can be found (PER-11)."""
    if order.area:
        ring = [scene.pixel(lon, lat) for lon, lat in order.area]
        tiles = [
            t for t in tiles if touches(t.column, t.row, t.column + t.size, t.row + t.size, ring)
        ]
    if order.land and where != "anywhere":
        land = LandMap(Path(order.land))
        useless = land.only_land if where == "sea" else land.only_water
        tiles = [t for t in tiles if not useless(*_bounds(scene, t))]
        land.close()
    if clouds:
        tiles = [
            t for t in tiles if not clouds.hide(t.column, t.row, t.column + t.size, t.row + t.size)
        ]
    return tiles


def _bounds(scene: Scene, tile: Tile) -> tuple[float, float, float, float]:
    right, bottom = tile.column + tile.size, tile.row + tile.size
    corners = [scene.lonlat(x, y) for x in (tile.column, right) for y in (tile.row, bottom)]
    lons, lats = zip(*corners, strict=True)
    return min(lons), min(lats), max(lons), max(lats)


def _keep_inside(targets: list[TargetDetection], order: Order) -> list[TargetDetection]:
    return [s for s in targets if not order.area or inside(s.lon, s.lat, order.area)]


def _batch_size(device: torch.device) -> int:
    if device.type == "cpu":
        return 2
    free, _ = torch.cuda.mem_get_info(device)
    # On an RTX 4000 Ada more than 4 at once were slower. They take 1.3 GB at most, and the
    # group is halved during the job if that is too much.
    return 4 if free >= 4e9 else 2


def run_job(folder: Path, say: Callable[[dict], None], paused: threading.Event) -> bool:
    """Does the job, or the rest of it. False if it was paused before the end."""
    order = Order.read(folder)
    say({"stage": "Opening the image"})
    product = recognise(Path(order.product), order.sea_level)
    earlier = recognise(Path(order.earlier), order.sea_level) if order.earlier else None
    if order.threads:
        torch.set_num_threads(order.threads)
    choice = choose_device(allow_gpu=order.allow_gpu)
    say({"stage": "Loading the algorithm"})
    runner = load(
        Path(order.plugin),
        product.satellite,
        choice.device,
        order.threads,
        allow_graphics=order.allow_gpu,
        scratch=folder,
        cutoff=order.cutoff,
        learned=_learned(order),
    )
    about = runner.detector
    with open_scene(product, earlier, about.bands, order.move) as scene:
        clouds = read_clouds(product, scene)
        plan = plan_tiles(scene.width, scene.height, about.tile_size, about.overlap)
        tiles = _useful(scene, plan, order, clouds, runner.plugin.where)
        progress = Progress(folder)
        try:
            count = _helpers(product, order, choice)
            with more_readers(
                order.product, order.earlier, about.bands, count, order.sea_level
            ) as helpers:
                if not _search(scene, runner, order, tiles, progress, say, paused, choice, helpers):
                    return False
            say({"stage": "Checking the targets"})
            found = finish(scene, runner, progress.found, _cutoff(runner, order), True)
            targets = _keep_inside(found, order)
            result = _result(scene, targets, clouds, progress, len(tiles), runner.ran_on)
            land = Path(order.land) if order.land else None
            if not runner.check(Check(scene, product, land, say, paused.is_set), result["targets"]):
                return False
            write_whole(folder / RESULT, json.dumps(result))
            return True
        finally:
            progress.close()


def _learned(order: Order) -> Learned | None:
    if not order.learned:
        return None
    return Learned(**order.learned | {"folder": Path(order.learned["folder"])})


def _helpers(product: Product, order: Order, choice: DeviceChoice) -> int:
    """How many processes read along with this one.

    Only a graphics card finds targets faster than one process reads a radar image. Sentinel-2
    images gain nothing: their files are already unpacked on all cores.
    """
    if not choice.is_gpu or product.satellite != Satellite.SENTINEL_1:
        return 0
    return how_many(order.threads) - 1


def _cutoff(runner: Runner, order: Order) -> float:
    return runner.detector.cutoff if order.cutoff is None else order.cutoff


def _search(
    scene: Scene,
    runner: Runner,
    order: Order,
    tiles: list[Tile],
    progress: Progress,
    say: Callable[[dict], None],
    paused: threading.Event,
    choice: DeviceChoice,
    helpers: Sequence[DistantScene] = (),
) -> bool:
    """Runs the detector over the tiles that are left. False if it was paused before the end."""
    about = runner.plugin
    kind = {"detector": about.name, "version": runner.version, "tiles": len(tiles)}
    if progress.about and {k: progress.about.get(k) for k in kind} != kind:
        raise JobError(
            "The detector or the coastline has changed since this run began. "
            "Stop the run and start it again."
        )
    # Groups of the same tiles give the same numbers, so the group size is kept too.
    progress.start(kind | {"group": _batch_size(choice.device)})
    group = progress.about["group"]
    cutoff = _cutoff(runner, order)

    def report() -> None:
        found = [s for s in progress.found if s.score > cutoff]
        say(
            {
                "stage": "Finding targets",
                "done": progress.done,
                "total": len(tiles),
                "targets": len(join(about, runner.detector, found)),
            }
        )

    report()
    for result in search(scene, runner, tiles[progress.done :], group, helpers):
        progress.add(result.tiles, result.skipped, result.targets)
        report()
        if paused.is_set() and progress.done < len(tiles):
            return False
    return True


def _result(
    scene: Scene,
    targets: list[TargetDetection],
    clouds: Clouds | None,
    progress: Progress,
    total: int,
    ran_on: str,
) -> dict:
    def about(target: TargetDetection) -> dict:
        found = {"lon": target.lon, "lat": target.lat, "score": target.score}
        found |= {"column": target.column, "row": target.row} | measured(scene, target.raw)
        if clouds and clouds.covers(target.column, target.row):
            return found | {"reason": "cloud"}
        if clouds and clouds.near(target.column, target.row):
            return found | {"flags": ["near_cloud"]}
        return found

    hidden = {"share": round(clouds.share(), 4), "outline": clouds.outline()} if clouds else None
    return {
        "complete": progress.done == total,
        "detector": progress.about["detector"] if progress.about else "",
        "version": progress.about["version"] if progress.about else "",
        "tiles": total,
        "skipped": progress.skipped,
        "ran_on": ran_on,
        "hidden": hidden,
        "targets": [about(target) for target in targets],
    }


def finish_early(folder: Path) -> bool:
    """Writes the targets of a job that was stopped half-way (JOB-6). Needs no detector."""
    order, progress = Order.read(folder), Progress(folder)
    product, plugin = (
        recognise(Path(order.product), order.sea_level),
        read_plugin(Path(order.plugin)),
    )
    total = progress.about["tiles"] if progress.about else 0
    with open_scene(product, move=order.move) as scene:
        joined = join(plugin, plugin.detector(product.satellite), progress.found)
        targets = _keep_inside(in_order(scene, joined), order)
        clouds = read_clouds(product, scene)
        result = _result(scene, targets, clouds, progress, total, "") | {"complete": False}
    write_whole(folder / RESULT, json.dumps(result))
    return True


def explain(error: Exception) -> dict | None:
    """What to tell the operator, or nothing if this is a fault of the program."""
    if isinstance(error, ProductError | ModelError | PluginError | JobError):
        return {"problem": str(error)}
    if isinstance(error, torch.OutOfMemoryError):
        return {
            "problem": "The graphics card ran out of memory. Close other programs and try again."
        }
    if isinstance(error, MemoryError):
        return {"problem": "The computer ran out of memory. Close other programs and try again."}
    if isinstance(error, OSError):
        return {
            "problem": "A file could not be read or written. Check that the drive is connected "
            "and not full, then try again.",
            "details": str(error),
        }
    return None


def main(folder: Path, early: bool = False) -> int:
    paused = threading.Event()

    def listen() -> None:
        for line in sys.stdin:
            if line.strip() == "pause":
                break
        paused.set()

    def say(message: dict) -> None:
        try:
            print(json.dumps(message), flush=True)
        except OSError:
            paused.set()  # nobody is listening any more

    threading.Thread(target=listen, daemon=True).start()
    lower_priority()
    try:
        with only_one(folder):
            done = finish_early(folder) if early else run_job(folder, say, paused)
        return 0 if done else PAUSED
    except Exception as error:
        message = explain(error)
        if message is None:
            raise
        say(message)
    return 1
