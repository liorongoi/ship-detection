"""Checks that this computer finds the right targets, how fast, and with how much memory.

Runs without a network and changes nothing (REL-4). The result is one page of
text with no user name, computer name or folder in it, so that it can be carried
out of an air-gapped system after a quick look.
"""

from __future__ import annotations

import platform
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path

import numpy as np
import psutil
import torch
from pyproj import CRS
from rasterio.transform import from_origin
from visint_contracts.detector import RawDetection, Satellite
from visint_contracts.plugin import Plugin, find_plugins

from .device import DeviceChoice, choose_device
from .plugins import ModelError, Piece, Runner, load
from .products import recognise
from .scenes import open_scene
from .tiling import Tile

# Pixels of a typical full image, to say how long one takes.
TYPICAL_PIXELS = {"S1": 29_000 * 21_000, "S2": 10_980**2, "L8": 15_500**2, "L9": 15_500**2}
POSITION_TOLERANCE = 1.0  # pixels
SCORE_TOLERANCE = 0.02
SECONDS_PER_SIZE = 4.0


class SampleError(Exception):
    """The sample file is not usable. The message is written for the operator."""


@dataclass(frozen=True)
class Sample:
    """A tile of a real image, with the targets that the plug-in must find in it."""

    pixels: np.ndarray
    targets: np.ndarray  # rows of column, row, score
    place: np.ndarray  # west and north edge and pixel size in metres, and the number of the grid

    @property
    def piece(self) -> Piece:
        west, north, size, grid = self.place.tolist()
        tile = Tile(0, 0, self.pixels.shape[1])
        crs = CRS.from_epsg(int(grid))
        return Piece(self.pixels, tile, from_origin(west, north, size, size), crs)


def sample_file(plugin: Path, satellite: str) -> Path:
    return plugin / f"sample-{satellite}.npz"


def _test_image(folder: Path, plugin: Plugin, satellite: str) -> Path:
    """Its own, or that of another satellite with the same detector."""
    its = sample_file(folder, satellite)
    others = (sample_file(folder, s) for s in plugin.detector(satellite).satellites)
    return next((file for file in (its, *others) if file.is_file()), its)


def make_sample(plugin: Path, product: Path, lon: float, lat: float) -> int:
    """Saves the tile around a place with what the plug-in finds there now."""
    image = recognise(product)
    runner = load(plugin, image.satellite, torch.device("cpu"), allow_graphics=False)
    size = runner.detector.tile_size
    with open_scene(image, None, runner.detector.bands) as scene:
        column, row = (int(v) - size // 2 for v in scene.pixel(lon, lat))
        pixels = scene.read(Tile(column, row, size))
        if runner.detector.earlier_image:
            pixels = np.concatenate([pixels, np.zeros_like(pixels)])
        west, north = scene.transform * (column, row)
        place = np.array([west, north, scene.transform.a, scene.crs.to_epsg()])
    return save_sample(sample_file(plugin, image.satellite), runner, pixels, place)


def save_sample(path: Path, runner: Runner, pixels: np.ndarray, place: np.ndarray) -> int:
    sample = Sample(pixels.astype(np.float32), np.empty((0, 3)), place)
    [found] = runner.find([sample.piece])
    targets = np.array([[f.x, f.y, f.score] for f in found if f.score > runner.detector.cutoff])
    np.savez_compressed(path, pixels=pixels, targets=targets.reshape(-1, 3), place=place)
    return len(targets)


def load_sample(path: Path) -> Sample:
    if not path.is_file():
        raise SampleError(f"The test image {path.name} is missing.")
    try:
        # allow_pickle=False refuses anything but plain numbers (SEC-3).
        with np.load(path, allow_pickle=False) as file:
            return Sample(
                file["pixels"].astype(np.float32),
                file["targets"].astype(np.float64),
                file["place"].astype(np.float64),
            )
    except (OSError, ValueError, KeyError, EOFError) as error:
        raise SampleError(f"The test image {path.name} is damaged.") from error


def differences(found: list[RawDetection], expected: np.ndarray, cutoff: float) -> list[str]:
    """Says how the found targets differ from the expected ones. Empty means the same."""
    left = [target for target in found if target.score > cutoff - SCORE_TOLERANCE]
    problems = []
    for x, y, score in expected:
        near = [s for s in left if np.hypot(s.x - x, s.y - y) <= POSITION_TOLERANCE]
        if not near:
            problems.append(f"missed the target at {x:.0f}, {y:.0f}")
            continue
        best = min(near, key=lambda s: np.hypot(s.x - x, s.y - y))
        left.remove(best)
        if abs(best.score - score) > SCORE_TOLERANCE:
            problems.append(f"score {best.score:.2f} in place of {score:.2f} at {x:.0f}, {y:.0f}")
    # A target just below the cut-off is not extra, only close to it.
    extra = [s for s in left if s.score > cutoff + SCORE_TOLERANCE]
    problems += [f"extra target at {s.x:.0f}, {s.y:.0f}" for s in extra]
    return problems


def _finished(device: torch.device) -> None:
    if device.type == "cuda":
        torch.cuda.synchronize()


def tiles_per_second(runner: Runner, piece: Piece, size: int, device: torch.device) -> float:
    group = [piece] * size
    runner.find(group)  # the first run also prepares the device, so it is not timed
    _finished(device)
    started = time.perf_counter()
    runs = 0
    while time.perf_counter() - started < SECONDS_PER_SIZE or runs < 2:
        runner.find(group)
        runs += 1
    _finished(device)
    return runs * size / (time.perf_counter() - started)


def _gb(amount: float) -> str:
    return f"{amount / 1e9:.1f} GB"


def _computer(choice: DeviceChoice) -> list[str]:
    memory = psutil.virtual_memory()
    lines = [
        f"System                    {platform.system()} {platform.release()}, {platform.version()}",
        f"Processor                 {platform.processor() or platform.machine()}",
        f"Cores                     {psutil.cpu_count(logical=False)} "
        f"({psutil.cpu_count()} threads)",
        f"Memory                    {_gb(memory.total)}, {_gb(memory.available)} free",
        f"PyTorch                   {torch.__version__}",
        f"NVIDIA graphics card      {choice.reason}",
    ]
    battery = psutil.sensors_battery() if hasattr(psutil, "sensors_battery") else None
    if battery is not None and not battery.power_plugged:
        lines.append("Note                      On battery, so speeds may be lower than normal")
    if choice.is_gpu:
        card = torch.cuda.get_device_properties(0)
        lines.append(f"Graphics memory           {_gb(card.total_memory)}")
        lines.append(f"CUDA in this version      {torch.version.cuda}")
    return lines


def _check(
    plugin: Plugin,
    satellite: Satellite,
    folder: Path,
    device: torch.device,
    allow_graphics: bool,
    say: Callable[[str], None],
) -> bool:
    try:
        sample = load_sample(_test_image(folder, plugin, satellite))
        runner = load(folder, satellite, device, allow_graphics=allow_graphics)
        [found] = runner.find([sample.piece])
    except (ModelError, SampleError) as error:
        say(f"  FAILED  {error}")
        return False
    detector = runner.detector
    problems = differences(found, sample.targets, detector.cutoff)
    if problems:
        say(f"  FAILED  {'; '.join(problems[:5])}")
    else:
        say(f"  Passed  found the same {len(sample.targets)} targets as before")
    say(f"  Calculated on: {runner.ran_on}")

    best = 0.0
    sizes = (1, 2, 4, 8) if device.type == "cuda" else (1, 2)
    for size in (n for n in sizes if n <= (runner.at_once or n)):
        if device.type == "cuda":
            torch.cuda.reset_peak_memory_stats()
        try:
            speed = tiles_per_second(runner, sample.piece, size, device)
        except torch.OutOfMemoryError:
            torch.cuda.empty_cache()
            say(f"  {size:>2} tiles at once: not enough graphics memory")
            break
        used = (
            f", {_gb(torch.cuda.max_memory_allocated())} graphics memory"
            if device.type == "cuda"
            else ""
        )
        say(f"  {size:>2} tiles at once: {speed:.2f} tiles a second{used}")
        best = max(best, speed)
    if best:
        tiles = TYPICAL_PIXELS[satellite] / (detector.tile_size - detector.overlap) ** 2
        minutes = tiles / best / 60
        say(f"  About {minutes:.1f} minutes for a full image, without reading the file")
    say(f"  Memory used by this program: {_gb(psutil.Process().memory_info().rss)}")
    return not problems


def run(
    plugins: Path, allow_gpu: bool = True, echo: Callable[[str], None] = print
) -> tuple[bool, str]:
    """Returns whether everything passed, and the report."""
    lines: list[str] = []

    def say(line: str) -> None:
        lines.append(line)
        echo(line)

    choice = choose_device(allow_gpu)
    say(f"Navalytics Plus self-test, version {version('navalytics-plus')}")
    say(f"{datetime.now(UTC):%Y-%m-%d %H:%M} UTC")
    say("")
    for line in _computer(choice):
        say(line)
    devices = [choice.device]
    if choice.is_gpu:
        # The processor is the fallback, so it must also work here.
        devices.append(torch.device("cpu"))
    found, wrong = find_plugins(plugins)
    passed = not wrong
    for problem in wrong:
        say(f"\nFAILED  {problem}")
    for device in devices:
        where = "on the graphics card" if device.type == "cuda" else "without NVIDIA"
        for plugin in found.values():
            for satellite in (s for d in plugin.detectors for s in d.satellites):
                say("")
                say(f"{plugin.name} {plugin.version}, {satellite.value}, {where}")
                folder = plugins / plugin.name
                if not _test_image(folder, plugin, satellite).is_file():
                    say("  Not tested, because the plug-in has no test image for this satellite")
                    continue
                passed = _check(plugin, satellite, folder, device, allow_gpu, say) and passed
                if device.type == "cuda":
                    torch.cuda.empty_cache()
    say("")
    say("RESULT: everything passed" if passed else "RESULT: something failed, see above")
    return passed, "\n".join(lines) + "\n"
