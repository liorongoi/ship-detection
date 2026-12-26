"""Trains a detector further on the operator's own reviewed ships (DET-9).

Only its last parts learn: the pyramid that joins the feature maps, and the two small networks
that point at ships in them. The backbone before them stays as it was published. It knows
satellite images already, and the few hundred ships of one library would teach it less than they
would make it forget.

The service starts this with a folder that holds `order.json`, and may end it at any moment.
When it is done, the folder also holds the trained part and `result.json`, which compares it
with the published detector on images that it did not learn from.
"""

from __future__ import annotations

import hashlib
import json
import math
import random
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from itertools import batched
from pathlib import Path

import numpy as np
import torch
from safetensors.torch import save
from shipdet_contracts.detector import Satellite
from torch import Tensor

from .detectors import LEARNED, ModelError, SkylightDetector, load_detector
from .device import DeviceChoice, choose_device
from .job import explain, write_whole
from .priority import lower_priority
from .products import ProductError, recognise
from .scenes import Scene, open_scene
from .tiling import Tile, plan_tiles

ORDER, RESULT, WEIGHTS = "order.json", "result.json", "learned.safetensors"
TILES = ("learn.bin", "check.bin")  # prepared pixels, so that each image is read once
MOST_TILES = 3000  # 14 GB on the disk for Sentinel-2
ROUNDS, SEEN = 3, 1200  # each tile at least so often, and at least so many tiles in all
GROUP = 4  # tiles
SPEED = 1e-4  # learning rate at the start, slowing down to nothing at the end
REACH = 15  # half the side of the boxes that the published detectors learned from, in pixels
SAME_SHIP = 10  # pixels between a detection and the ship it stands for
LOWEST_CUTOFF, HIGHEST_CUTOFF = 0.3, 0.95
BLANK = 16  # pixels around something that nobody reviewed


@dataclass
class Example:
    """One tile, with what the operator said about it, in pixels from its corner."""

    ships: list[tuple[float, float]] = field(default_factory=list)
    others: list[tuple[float, float]] = field(default_factory=list)  # reviewed, and not ships
    unknown: list[tuple[float, float]] = field(default_factory=list)


@dataclass
class Score:
    """How a detector does on reviewed tiles. The lists hold the scores of its detections."""

    ships: int = 0
    found: list[float] = field(default_factory=list)
    false: list[float] = field(default_factory=list)

    def above(self, cutoff: float) -> dict[str, int]:
        return {
            "found": sum(score > cutoff for score in self.found),
            "false": sum(score > cutoff for score in self.false),
        }

    def cutoff_for(self, found: int) -> float:
        """The highest cut-off with which it still finds so many ships."""
        if not found or not self.found:
            return HIGHEST_CUTOFF
        weakest = sorted(self.found, reverse=True)[:found][-1]
        return min(max(math.floor(weakest * 100 - 1e-6) / 100, LOWEST_CUTOFF), HIGHEST_CUTOFF)


class Tiles:
    """Prepared tiles in a file, because they may not fit in memory."""

    def __init__(self, path: Path, bands: int, side: int) -> None:
        self.shape, self.examples = (bands, side, side), []
        self._bytes = 2 * bands * side * side
        self._path = path
        path.write_bytes(b"")

    def add(self, pixels: Tensor, example: Example) -> None:
        with self._path.open("ab") as file:
            file.write(pixels.half().numpy().tobytes())
        self.examples.append(example)

    def __getitem__(self, numbers: Sequence[int]) -> Tensor:
        tiles = []
        with self._path.open("rb") as file:
            for number in numbers:
                file.seek(number * self._bytes)
                tile = np.frombuffer(file.read(self._bytes), np.float16)
                tiles.append(torch.from_numpy(tile.astype(np.float32)).reshape(self.shape))
        return torch.stack(tiles)


def examples(scene: Scene, ships: list[dict], side: int) -> Iterator[tuple[Tile, Example]]:
    """The tiles of an image where something was reviewed."""
    places = [(*scene.pixel(ship["lon"], ship["lat"]), ship["label"]) for ship in ships]
    unknown = [(x, y) for x, y, label in places if label == "unknown"]
    places = [
        (x, y, label)
        for x, y, label in places
        if not any(abs(x - u) < BLANK and abs(y - v) < BLANK for u, v in unknown)
    ]
    for tile in plan_tiles(scene.width, scene.height, side, 0):

        def inside(x: float, y: float, tile: Tile = tile) -> bool:
            return 0 <= x - tile.column < side and 0 <= y - tile.row < side

        example = Example()
        for x, y, label in places:
            if inside(x, y):
                kind = example.ships if label == "ship" else example.others
                kind.append((x - tile.column, y - tile.row))
        if example.ships or example.others:
            example.unknown = [(x - tile.column, y - tile.row) for x, y in unknown if inside(x, y)]
            yield tile, example


def _hide(pixels: Tensor, places: list[tuple[float, float]]) -> Tensor:
    """Blanks what nobody reviewed, so that a ship there does not teach that it is none."""
    for x, y in places:
        top, left = max(0, int(y) - BLANK), max(0, int(x) - BLANK)
        pixels[:, top : int(y) + BLANK + 1, left : int(x) + BLANK + 1] = 0
    return pixels


def _read(
    images: list[dict], detector: SkylightDetector, folder: Path, say: Callable[[dict], None]
) -> tuple[Tiles, Tiles, int]:
    """The tiles to learn from, those to check with, and how many images could not be read."""
    side = detector.description.tile_size
    bands = detector.net.channels * detector.net.dates
    ours, others = (Tiles(folder / name, bands, side) for name in TILES)
    lost = 0
    for number, image in enumerate(images):
        say({"stage": "Reading the images", "done": number, "total": len(images)})
        tiles = others if image["check"] else ours
        prepared = _prepared(image, detector, MOST_TILES // len(images) + 1)
        while True:
            try:
                piece = next(prepared, None)
            except (ProductError, OSError):  # its files were moved, or the disk is away
                lost += 1
                break
            if piece is None:
                break
            # Outside the `try`: half a tile, from a full disk, would shift all that follow.
            tiles.add(*piece)
    return ours, others, lost


def _prepared(
    image: dict, detector: SkylightDetector, most: int
) -> Iterator[tuple[Tensor, Example]]:
    product = recognise(Path(image["path"]))
    earlier = recognise(Path(image["earlier"])) if image["earlier"] else None
    with open_scene(product, earlier) as scene:
        wanted = list(examples(scene, image["ships"], detector.description.tile_size))
        if len(wanted) > most:
            wanted = random.Random(0).sample(wanted, most)  # noqa: S311
        for tile, example in wanted:
            pixels = detector.prepare(scene.read(tile))
            yield _hide(pixels, example.unknown), example


def _views(detector: SkylightDetector, tiles: Tensor) -> list[Tensor]:
    """The backbone, which does not learn. Half the precision gives the same ships in half the
    time."""
    with torch.no_grad(), torch.autocast(detector.device.type, dtype=torch.bfloat16):
        maps = detector.net.views(tiles.to(detector.device))
    return [m.float() for m in maps]


def _near(x: float, y: float, places: list[tuple[float, float]], reach: float) -> int | None:
    """The nearest of the places, if it is near enough."""
    far = [((x - a) ** 2 + (y - b) ** 2, i) for i, (a, b) in enumerate(places)]
    best = min(far, default=(np.inf, 0))
    return best[1] if best[0] <= reach**2 else None


def compare(found: list[tuple[float, float, float]], example: Example, score: Score) -> None:
    """Sorts the detections of one tile, given as place and score, with the best first."""
    left = list(example.ships)
    score.ships += len(left)
    for x, y, sure in found:
        ship = _near(x, y, left, SAME_SHIP)
        if ship is not None:
            left.pop(ship)
            score.found.append(sure)
        elif _near(x, y, example.ships, SAME_SHIP) is None:
            if _near(x, y, example.unknown, 2 * BLANK) is None:
                score.false.append(sure)


def check(detector: SkylightDetector, tiles: Tiles, say: Callable[[int], None]) -> Score:
    score = Score()
    for numbers in batched(range(len(tiles.examples)), GROUP):
        pixels = tiles[numbers]
        with torch.inference_mode():
            maps = detector.net.pyramid(_views(detector, pixels))
            results = detector.net.ships(pixels, maps)
        for number, result in zip(numbers, results, strict=True):
            boxes, scores = result["boxes"].cpu().tolist(), result["scores"].cpu().tolist()
            found = [
                ((x1 + x2) / 2, (y1 + y2) / 2, sure)
                for (x1, y1, x2, y2), sure in zip(boxes, scores, strict=True)
            ]
            compare(found, tiles.examples[number], score)
        say(numbers[-1] + 1)
    return score


def _turned(pixels: Tensor, example: Example, across: bool, down: bool) -> tuple[Tensor, list]:
    """A mirrored tile is another sea to learn from."""
    side = pixels.shape[-1]
    sides = [d for d, wanted in ((-1, across), (-2, down)) if wanted]
    places = [(side - x if across else x, side - y if down else y) for x, y in example.ships]
    return pixels.flip(sides) if sides else pixels, places


def learn(detector: SkylightDetector, tiles: Tiles, say: Callable[[int, int], None]) -> None:
    net, device = detector.net, detector.device
    side = detector.description.tile_size
    net.requires_grad_(False)
    parts = [net.fpn, net.rpn, net.roi_heads]
    values = [value for part in parts for value in part.requires_grad_(True).parameters()]
    for part in parts:
        part.train()
    steps = torch.optim.AdamW(values, lr=SPEED, weight_decay=1e-4)
    chance = random.Random(0)  # noqa: S311
    torch.manual_seed(0)
    order = list(range(len(tiles.examples)))
    rounds = max(ROUNDS, math.ceil(SEEN / len(order)))
    done, total = 0, rounds * len(order)
    slower = torch.optim.lr_scheduler.CosineAnnealingLR(
        steps, math.ceil(len(order) / GROUP) * rounds
    )
    for _ in range(rounds):
        chance.shuffle(order)
        for numbers in batched(order, GROUP):
            turned = [
                _turned(pixels, tiles.examples[n], chance.random() < 0.5, chance.random() < 0.5)
                for n, pixels in zip(numbers, tiles[numbers], strict=True)
            ]
            pixels = torch.stack([one for one, _ in turned])
            wanted = []
            for _, places in turned:
                middle = torch.tensor(places, device=device, dtype=torch.float32).reshape(-1, 2)
                boxes = torch.cat([middle - REACH, middle + REACH], 1).clamp(0, side)
                wanted.append(
                    {"boxes": boxes, "labels": torch.ones(len(boxes), device=device).long()}
                )
            loss = net.loss(pixels, net.pyramid(_views(detector, pixels)), wanted)
            if not torch.isfinite(loss):
                raise ModelError("The training went wrong and was stopped. Nothing was changed.")
            steps.zero_grad()
            loss.backward()
            torch.nn.utils.clip_grad_norm_(values, 10)
            steps.step()
            slower.step()
            done += len(numbers)
            say(done, total)
    net.eval()


def run(folder: Path, say: Callable[[dict], None], choice: DeviceChoice) -> None:
    order = json.loads((folder / ORDER).read_text("utf-8"))
    if not choice.is_gpu and not order.get("without_card"):
        raise ModelError(f"Training needs an NVIDIA graphics card. {choice.reason}")
    say({"stage": "Loading the detector"})
    # Always from the published detector, so that mistakes do not add up over the versions.
    detector = load_detector(
        Satellite(order["satellite"]), Path(order["models"]), choice.device, fast=False
    )
    tiles, others, lost = _read(order["images"], detector, folder, say)
    if not tiles.examples or not others.examples:
        raise ModelError(
            "Too few of the reviewed images can be read. Check that their files are still there."
        )

    def step(stage: str) -> Callable[[int], None]:
        return lambda done: say({"stage": stage, "done": done, "total": len(others.examples)})

    before = check(detector, others, step("Checking the published detector"))
    learn(detector, tiles, lambda d, t: say({"stage": "Training", "done": d, "total": t}))
    after = check(detector, others, step("Checking the trained detector"))
    # Training moves all scores, so the usual cut-off would mean something else. With this one the
    # two find the same number of ships, and the false ones tell which is better.
    usual = before.above(detector.description.score_cutoff)
    cutoff = after.cutoff_for(usual["found"])
    learned = {k: v.cpu() for k, v in detector.net.state_dict().items() if k.startswith(LEARNED)}
    data = save(learned)
    (folder / WEIGHTS).write_bytes(data)
    result = {
        "sha256": hashlib.sha256(data).hexdigest(),
        "learned_ships": sum(len(e.ships) for e in tiles.examples),
        "learned_others": sum(len(e.others) for e in tiles.examples),
        "lost_images": lost,
        "ships": before.ships,
        "cutoff": cutoff,
        "before": usual,
        "after": after.above(cutoff),
    }
    write_whole(folder / RESULT, json.dumps(result))


def main(folder: Path) -> int:
    def say(message: dict) -> None:
        print(json.dumps(message), flush=True)

    lower_priority()
    try:
        run(folder, say, choose_device())
        return 0
    except Exception as error:
        message = explain(error)
        if message is None:
            raise
        say(message)
        return 1
    finally:
        for name in TILES:
            (folder / name).unlink(missing_ok=True)
