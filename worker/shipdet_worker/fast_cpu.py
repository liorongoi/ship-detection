"""Runs the heavy part of a network with OpenVINO, which is much faster on a processor.

The files are made once by `tools/make_fast_models.py`. The results are the same as
those of PyTorch except for rounding.
"""

from __future__ import annotations

import openvino
import torch
from torch import Tensor


class FastFeatures:
    """Stands in for `ShipNet.features` on the processor."""

    def __init__(self, model: bytes, weights: bytes, threads: int | None = None) -> None:
        settings: dict[str, str | int] = {
            "PERFORMANCE_HINT": "LATENCY",
            # Some server processors would otherwise round more, which moves ships by a pixel.
            "INFERENCE_PRECISION_HINT": "f32",
        }
        if threads:
            settings["INFERENCE_NUM_THREADS"] = threads
        core = openvino.Core()
        self._run = core.compile_model(core.read_model(model, weights), "CPU", settings)

    def __call__(self, tiles: Tensor) -> tuple[Tensor, ...]:
        # One tile at a time: it already uses the whole processor.
        parts = []
        for tile in tiles:
            found = self._run(tile[None].numpy())
            parts.append([torch.from_numpy(found[i].copy()) for i in range(len(found))])
        return tuple(torch.cat(level) for level in zip(*parts, strict=True))
