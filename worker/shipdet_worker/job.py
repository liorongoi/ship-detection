"""One detection job, run in its own process and saved as it goes.

The service starts this with a job folder and talks to it through its input and
output. `pause` on the input, or the input closing because the service is gone, ends
the work after the current group of tiles. Progress goes to the output, one JSON
object per line.

The folder holds:
  order.json    what to do, written by the service and never changed afterwards
  tiles.jsonl   one line per finished group of tiles; a new process carries on from it
  result.json   the ships, written when all tiles are done

Killing the process at any moment loses only the group it was working on.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import BinaryIO, TextIO

import torch
from shipdet_contracts.detector import RawDetection, Satellite, ShipDetection

from .area import inside, touches
from .attributes import describe_ships
from .clouds import Clouds, read_clouds
from .detect import finish, on_map, search
from .detectors import LearnedPart, ModelError, SkylightDetector, load_detector
from .device import DeviceChoice, choose_device
from .land import LandMap
from .priority import lower_priority
from .products import Product, ProductError, recognise
from .readers import DistantScene, how_many, more_readers
from .scenes import Scene, open_scene
from .sea import sea_flags
from .surf import SEEN_ABOVE, looks_like_wave
from .tiling import Tile, merge_duplicates, plan_tiles

ORDER, TILES, RESULT = "order.json", "tiles.jsonl", "result.json"
PAUSED = 3  # exit code
SAVE_SECONDS = 5.0
FILE_BLOCK = 1024  # pixels
DESCRIBED_ABOVE = 0.3  # score; the many doubtful ones below are hidden, and would cost minutes


@dataclass(frozen=True)
class Order:
    """Frozen when the job is made, so that a continued job gives the same result (JOB-5)."""

    product: str
    models: str
    earlier: str | None = None
    land: str | None = None
    area: list[tuple[float, float]] | None = None  # longitude and latitude
    cutoff: float | None = None
    threads: int | None = None
    allow_gpu: bool = True
    learned: dict | None = None  # the operator's own training of the detector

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
        ships = [
            RawDetection(x, y, score, tuple(box) if box else None)
            for x, y, score, box in entry["ships"]
        ]
        self.done += entry["tiles"]
        self.skipped += entry["skipped"]
        self.found += ships

    def start(self, about: dict) -> None:
        if self.about is None:
            self._write(about, sync=True)
            self.about = about

    def add(self, tiles: int, skipped: int, ships: list[RawDetection]) -> None:
        entry = {
            "tiles": tiles,
            "skipped": skipped,
            "ships": [[s.x, s.y, s.score, s.box] for s in ships],
        }
        self._write(entry, sync=time.monotonic() - self._saved > SAVE_SECONDS)
        self.done += tiles
        self.skipped += skipped
        self.found += ships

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


def _useful(scene: Scene, tiles: list[Tile], order: Order, clouds: Clouds | None) -> list[Tile]:
    """Leaves out tiles outside the drawn area, and with nothing but land or cloud (PER-11)."""
    if order.area:
        ring = [scene.pixel(lon, lat) for lon, lat in order.area]
        tiles = [
            t for t in tiles if touches(t.column, t.row, t.column + t.size, t.row + t.size, ring)
        ]
    if order.land:
        land = LandMap(Path(order.land))
        tiles = [t for t in tiles if not _on_land(scene, land, t)]
        land.close()
    if clouds:
        tiles = [
            t for t in tiles if not clouds.hide(t.column, t.row, t.column + t.size, t.row + t.size)
        ]
    return tiles


def _on_land(scene: Scene, land: LandMap, tile: Tile) -> bool:
    right, bottom = tile.column + tile.size, tile.row + tile.size
    corners = [scene.lonlat(x, y) for x in (tile.column, right) for y in (tile.row, bottom)]
    lons, lats = zip(*corners, strict=True)
    return land.only_land(min(lons), min(lats), max(lons), max(lats))


def _keep_inside(ships: list[ShipDetection], order: Order) -> list[ShipDetection]:
    return [s for s in ships if not order.area or inside(s.lon, s.lat, order.area)]


def _batch_size(device: torch.device) -> int:
    if device.type == "cpu":
        return 2
    free, _ = torch.cuda.mem_get_info(device)
    # On an RTX 4000 Ada more than 4 at once were slower. They take 1.3 GB at most, and the
    # group is halved during the job if that is too much.
    return 4 if free >= 4e9 else 2


def run_job(
    folder: Path,
    say: Callable[[dict], None],
    paused: threading.Event,
    load: Callable[..., SkylightDetector] = load_detector,
) -> bool:
    """Does the job, or the rest of it. False if it was paused before the end."""
    order = Order.read(folder)
    say({"stage": "Opening the image"})
    product = recognise(Path(order.product))
    earlier = recognise(Path(order.earlier)) if order.earlier else None
    if order.threads:
        torch.set_num_threads(order.threads)
    choice = choose_device(allow_gpu=order.allow_gpu)
    with open_scene(product, earlier) as scene:
        say({"stage": "Loading the detector"})
        detector = load(
            product.satellite,
            Path(order.models),
            choice.device,
            order.threads,
            allow_graphics=order.allow_gpu,
            learned=LearnedPart(**order.learned) if order.learned else None,
        )
        about = detector.description
        clouds = read_clouds(product, scene)
        plan = plan_tiles(scene.width, scene.height, about.tile_size, about.overlap)
        tiles = _useful(scene, plan, order, clouds)
        progress = Progress(folder)
        try:
            count = _helpers(product, order, choice)
            with more_readers(order.product, order.earlier, count) as helpers:
                if not _search(
                    scene, detector, order, tiles, progress, say, paused, choice, helpers
                ):
                    return False
            say({"stage": "Checking the ships"})
            found = finish(scene, detector, progress.found, _cutoff(detector, order), True)
            ships = _keep_inside(found, order)
            result = _result(ships, clouds, progress, len(tiles), _ran_on(detector, choice))
            _mark_waves(scene, order, result["ships"])
            _warn(scene, product, result["ships"])
            if not _describe(scene, product, order, choice.device, result["ships"], say, paused):
                return False
            write_whole(folder / RESULT, json.dumps(result))
            return True
        finally:
            progress.close()


def _helpers(product: Product, order: Order, choice: DeviceChoice) -> int:
    """How many processes read along with this one.

    Only a graphics card finds ships faster than one process reads a radar image. Sentinel-2
    images gain nothing: their files are already unpacked on all cores.
    """
    if not choice.is_gpu or product.satellite != Satellite.SENTINEL_1:
        return 0
    return how_many(order.threads) - 1


def _cutoff(detector: SkylightDetector, order: Order) -> float:
    return detector.description.score_cutoff if order.cutoff is None else order.cutoff


def _search(
    scene: Scene,
    detector: SkylightDetector,
    order: Order,
    tiles: list[Tile],
    progress: Progress,
    say: Callable[[dict], None],
    paused: threading.Event,
    choice: DeviceChoice,
    helpers: Sequence[DistantScene] = (),
) -> bool:
    """Runs the detector over the tiles that are left. False if it was paused before the end."""
    about = detector.description
    kind = {"detector": about.name, "version": about.version, "tiles": len(tiles)}
    if progress.about and {k: progress.about.get(k) for k in kind} != kind:
        raise JobError(
            "The detector or the coastline has changed since this job began. "
            "Stop the job and start it again."
        )
    # Groups of the same tiles give the same numbers, so the group size is kept too.
    progress.start(kind | {"group": _batch_size(choice.device)})
    group = progress.about["group"]
    cutoff = _cutoff(detector, order)

    def report() -> None:
        ships = [s for s in merge_duplicates(progress.found) if s.score > cutoff]
        say(
            {
                "stage": "Finding ships",
                "done": progress.done,
                "total": len(tiles),
                "ships": len(ships),
            }
        )

    report()
    for result in search(scene, detector, tiles[progress.done :], group, helpers):
        progress.add(result.tiles, result.skipped, result.ships)
        report()
        if paused.is_set() and progress.done < len(tiles):
            return False
    return True


def _mark_waves(scene: Scene, order: Order, ships: list[dict]) -> None:
    """Gives breaking waves near the shore their reason (FLT-7)."""
    if not order.land:
        return
    land = LandMap(Path(order.land))
    for ship in ships:
        if "reason" not in ship and ship["score"] >= SEEN_ABOVE:
            if looks_like_wave(scene, land, ship["column"], ship["row"], ship["score"]):
                ship["reason"] = "shore_wave"
    land.close()


def _warn(scene: Scene, product: Product, ships: list[dict]) -> None:
    """Flags ships in glint, dust or radar interference (FLT-3)."""
    ascending = product.orbit_direction and product.orbit_direction == "ASCENDING"
    for ship in _in_file_order(ship for ship in ships if ship["score"] >= DESCRIBED_ABOVE):
        if flags := sea_flags(scene, ship["column"], ship["row"], ascending):
            ship["flags"] = ship.get("flags", []) + flags


def _in_file_order(ships: Iterable[dict]) -> list[dict]:
    """Neighbours together, so that each piece of the file is unpacked only once."""
    return sorted(ships, key=lambda s: (s["row"] // FILE_BLOCK, s["column"] // FILE_BLOCK))


def _describe(
    scene: Scene,
    product: Product,
    order: Order,
    device: torch.device,
    ships: list[dict],
    say: Callable[[dict], None],
    paused: threading.Event,
) -> bool:
    """Adds length, course and movement to the ships. False if it was paused before the end."""
    worth = _in_file_order(ship for ship in ships if ship["score"] >= DESCRIBED_ABOVE)
    places = [(ship["column"], ship["row"]) for ship in worth]
    done = 0
    land = LandMap(Path(order.land)) if order.land else None
    for records in describe_ships(scene, product, Path(order.models), device, places, land):
        for ship, record in zip(worth[done:], records, strict=False):
            flags = ship.get("flags", []) + record.get("flags", [])
            ship |= record | ({"flags": flags} if flags else {})
        done += len(records)
        say({"stage": f"Measuring ships, {done} of {len(worth)}"})
        if paused.is_set() and done < len(worth):
            return False
    return True


def _ran_on(detector: SkylightDetector, choice: DeviceChoice) -> str:
    if choice.is_gpu:
        return torch.cuda.get_device_name(choice.device)
    fast = getattr(detector, "fast", None)
    return "Intel graphics" if fast is not None and fast.on_graphics else "Processor"


def _result(
    ships: list[ShipDetection],
    clouds: Clouds | None,
    progress: Progress,
    total: int,
    ran_on: str,
) -> dict:
    def about(ship: ShipDetection) -> dict:
        found = {"lon": ship.lon, "lat": ship.lat, "score": ship.score}
        found |= {"column": ship.column, "row": ship.row}
        if clouds and clouds.covers(ship.column, ship.row):
            return found | {"reason": "cloud"}
        if clouds and clouds.near(ship.column, ship.row):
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
        "ships": [about(ship) for ship in ships],
    }


def finish_early(folder: Path) -> bool:
    """Writes the ships of a job that was stopped half-way (JOB-6). Needs no detector."""
    order, progress = Order.read(folder), Progress(folder)
    product = recognise(Path(order.product))
    total = progress.about["tiles"] if progress.about else 0
    with open_scene(product) as scene:
        ships = _keep_inside([on_map(scene, s) for s in merge_duplicates(progress.found)], order)
        ships.sort(key=lambda s: (-s.score, s.column, s.row))
        clouds = read_clouds(product, scene)
        result = _result(ships, clouds, progress, total, "") | {"complete": False}
    write_whole(folder / RESULT, json.dumps(result))
    return True


def explain(error: Exception) -> dict | None:
    """What to tell the operator, or nothing if this is a fault of the program."""
    if isinstance(error, ProductError | ModelError | JobError):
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


def main(
    folder: Path, early: bool = False, load: Callable[..., SkylightDetector] = load_detector
) -> int:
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
            done = finish_early(folder) if early else run_job(folder, say, paused, load)
        return 0 if done else PAUSED
    except Exception as error:
        message = explain(error)
        if message is None:
            raise
        say(message)
    return 1
