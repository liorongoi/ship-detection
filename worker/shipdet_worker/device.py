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
    if not allow_gpu:
        return DeviceChoice(cpu, "Using the processor, as chosen in the settings.")
    if not torch.backends.cuda.is_built():
        return DeviceChoice(cpu, "Using the processor: this version has no graphics card support.")
    try:
        if not torch.cuda.is_available():
            return DeviceChoice(
                cpu,
                "Using the processor: no NVIDIA graphics card was found, or its driver is too old.",
            )
        name = torch.cuda.get_device_name(0)
        ones = torch.ones((64, 64), device="cuda")
        if (ones @ ones).sum().item() != 64**3:
            return DeviceChoice(cpu, f"Using the processor: {name} gave a wrong result in a test.")
    except (RuntimeError, AssertionError) as error:
        first_line = str(error).splitlines()[0] if str(error) else type(error).__name__
        return DeviceChoice(cpu, f"Using the processor: the graphics card failed ({first_line}).")
    return DeviceChoice(torch.device("cuda"), f"Using the graphics card {name}.")
