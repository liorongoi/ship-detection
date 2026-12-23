"""Turns a published training checkpoint into weights the app can load.

Checkpoints are pickle files, which can hide a program. This runs once, when a
model package is made, and never on an operator's computer. The result is a
safetensors file, a format that holds numbers only (SEC-4).
"""

from __future__ import annotations

import argparse
from pathlib import Path

import torch
from safetensors.torch import save_file
from torch import Tensor

DETECTOR_KEYS = {
    "model.encoder.0.encoder.model.features.": "backbone.",  # Sentinel-1
    "model.encoder.0.model.features.": "backbone.",  # Sentinel-2 and Landsat
    "model.encoder.1.fpn.": "fpn.",
    "model.decoders.detect.0.rpn.": "rpn.",
    "model.decoders.detect.0.roi_heads.": "roi_heads.",
}
CLASSIFIER_KEYS = {
    "model.encoder.0.model.features.": "backbone.",
    "model.decoders.class.0.output_layer.": "output.",
}
# The ImageNet classification head is in the checkpoints but is never used.
UNUSED = (".model.norm.", ".model.head.")


def rename(state: dict[str, Tensor], keys: dict[str, str]) -> dict[str, Tensor]:
    renamed: dict[str, Tensor] = {}
    for name, value in state.items():
        for old, new in keys.items():
            if name.startswith(old):
                renamed[new + name.removeprefix(old)] = value.contiguous().clone()
                break
        else:
            if not any(part in name for part in UNUSED):
                raise ValueError(f"unexpected weight in checkpoint: {name}")
    return renamed


def convert(checkpoint: Path, output: Path, classifier: bool = False) -> None:
    # weights_only refuses anything in the pickle except plain tensors and containers.
    state = torch.load(checkpoint, map_location="cpu", weights_only=True)["state_dict"]
    save_file(rename(state, CLASSIFIER_KEYS if classifier else DETECTOR_KEYS), output)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkpoint", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--classifier", action="store_true")
    args = parser.parse_args()
    convert(args.checkpoint, args.output, args.classifier)


if __name__ == "__main__":
    main()
