"""Checks that this computer finds the right ships, how fast, and with how much memory.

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
from shipdet_contracts.detector import DetectorDescription, RawDetection, Satellite

from .descriptions import DESCRIPTIONS
from .detectors import ModelError, SkylightDetector, load_detector
from .device import DeviceChoice, choose_device

# Tiles with a 64-pixel overlap in a typical full image.
TYPICAL_TILES = {"skylight-s1": 2100, "skylight-s2": 625, "skylight-landsat": 1225}
POSITION_TOLERANCE = 1.0  # pixels
SCORE_TOLERANCE = 0.02
SECONDS_PER_SIZE = 4.0


class SampleError(Exception):
    """The sample file is not usable. The message is written for the operator."""


@dataclass(frozen=True)
class Sample:
    """A piece of a real image, with the ships the detector must find in it."""

    pixels: np.ndarray
    ships: np.ndarray  # rows of column, row, score


def load_sample(path: Path) -> Sample:
    if not path.is_file():
        raise SampleError(f"The test image {path.name} is missing.")
    try:
        # allow_pickle=False refuses anything but plain numbers (SEC-3).
        with np.load(path, allow_pickle=False) as file:
            return Sample(file["pixels"].astype(np.float32), file["ships"].astype(np.float64))
    except (OSError, ValueError, KeyError, EOFError) as error:
        raise SampleError(f"The test image {path.name} is damaged.") from error


def differences(found: list[RawDetection], expected: np.ndarray, cutoff: float) -> list[str]:
    """Says how the found ships differ from the expected ones. Empty means the same."""
    left = [ship for ship in found if ship.score > cutoff - SCORE_TOLERANCE]
    problems = []
    for x, y, score in expected:
        near = [s for s in left if np.hypot(s.x - x, s.y - y) <= POSITION_TOLERANCE]
        if not near:
            problems.append(f"missed the ship at {x:.0f}, {y:.0f}")
            continue
        best = min(near, key=lambda s: np.hypot(s.x - x, s.y - y))
        left.remove(best)
        if abs(best.score - score) > SCORE_TOLERANCE:
            problems.append(f"score {best.score:.2f} in place of {score:.2f} at {x:.0f}, {y:.0f}")
    # A ship just below the cut-off is not extra, only close to it.
    extra = [s for s in left if s.score > cutoff + SCORE_TOLERANCE]
    problems += [f"extra ship at {s.x:.0f}, {s.y:.0f}" for s in extra]
    return problems


def _finished(device: torch.device) -> None:
    if device.type == "cuda":
        torch.cuda.synchronize()


def tiles_per_second(detector: SkylightDetector, tile: torch.Tensor, size: int) -> float:
    group = tile.expand(size, -1, -1, -1)
    detector.predict(group)  # the first run also prepares the device, so it is not timed
    _finished(detector.device)
    started = time.perf_counter()
    runs = 0
    while time.perf_counter() - started < SECONDS_PER_SIZE or runs < 2:
        detector.predict(group)
        runs += 1
    _finished(detector.device)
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


def _check_model(
    about: DetectorDescription,
    models: Path,
    device: torch.device,
    allow_graphics: bool,
    say: Callable[[str], None],
) -> bool:
    try:
        sample = load_sample(models / f"sample-{about.name}.npz")
        detector = load_detector(
            Satellite(about.satellites[0]), models, device, allow_graphics=allow_graphics
        )
    except (ModelError, SampleError) as error:
        say(f"  FAILED  {error}")
        return False
    tile = detector.prepare(sample.pixels)[None]
    problems = differences(detector.predict(tile)[0], sample.ships, about.score_cutoff)
    if problems:
        say(f"  FAILED  {'; '.join(problems[:5])}")
    else:
        say(f"  Passed  found the same {len(sample.ships)} ships as the reference")
    if device.type == "cpu":
        if detector.fast is None:
            say("  Calculated with PyTorch, the slow way")
        else:
            where = "Intel graphics" if detector.fast.on_graphics else "the processor"
            say(f"  Calculated with OpenVINO on {where}")

    best = 0.0
    for size in (1, 2, 4, 8, 16) if device.type == "cuda" else (1, 2):
        if device.type == "cuda":
            torch.cuda.reset_peak_memory_stats()
        try:
            speed = tiles_per_second(detector, tile, size)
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
    minutes = TYPICAL_TILES[about.name] / best / 60
    say(f"  About {minutes:.1f} minutes for a full image, without reading the file")
    say(f"  Memory used by this program: {_gb(psutil.Process().memory_info().rss)}")
    return not problems


def run(
    models: Path, allow_gpu: bool = True, echo: Callable[[str], None] = print
) -> tuple[bool, str]:
    """Returns whether everything passed, and the report."""
    lines: list[str] = []

    def say(line: str) -> None:
        lines.append(line)
        echo(line)

    choice = choose_device(allow_gpu)
    say(f"Ship detection self-test, version {version('ship-detection')}")
    say(f"{datetime.now(UTC):%Y-%m-%d %H:%M} UTC")
    say("")
    for line in _computer(choice):
        say(line)
    devices = [choice.device]
    if choice.is_gpu:
        # The processor is the fallback, so it must also work here.
        devices.append(torch.device("cpu"))
    passed = True
    for device in devices:
        for about in DESCRIPTIONS:
            say("")
            where = "on the graphics card" if device.type == "cuda" else "without NVIDIA"
            say(f"{about.name} {about.version} {where}")
            passed = _check_model(about, models, device, allow_gpu, say) and passed
            if device.type == "cuda":
                torch.cuda.empty_cache()
    say("")
    say("RESULT: everything passed" if passed else "RESULT: something failed, see above")
    return passed, "\n".join(lines) + "\n"
