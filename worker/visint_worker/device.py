"""Chooses between the graphics card and the processor (ENV-3 to ENV-5)."""

from __future__ import annotations

from dataclasses import dataclass

import torch


@dataclass(frozen=True)
class DeviceChoice:
    device: torch.device
    # What to tell the operator, in one sentence.
    reason: str

    @property
    def is_gpu(self) -> bool:
        return self.device.type == "cuda"


def choose_device(allow_gpu: bool = True) -> DeviceChoice:
    """Uses the graphics card only after a small calculation on it has worked."""
    cpu = torch.device("cpu")

    def without(why: str) -> DeviceChoice:
        return DeviceChoice(cpu, f"Not using an NVIDIA graphics card: {why}.")

    if not allow_gpu:
        return DeviceChoice(cpu, "Not using a graphics card, as chosen in the settings.")
    if not torch.backends.cuda.is_built():
        return without("this version has no support for one")
    try:
        if not torch.cuda.is_available():
            return without("none was found, or its driver is too old")
        name = torch.cuda.get_device_name(0)
        ones = torch.ones((64, 64), device="cuda")
        if (ones @ ones).sum().item() != 64**3:
            return without(f"{name} gave a wrong result in a test")
    except (RuntimeError, AssertionError) as error:
        first_line = str(error).splitlines()[0] if str(error) else type(error).__name__
        return without(f"the graphics card failed ({first_line})")
    return DeviceChoice(torch.device("cuda"), f"Using the graphics card {name}.")
