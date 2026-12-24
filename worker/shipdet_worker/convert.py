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
HEAD_PARTS = {
    "0.conv_layers.0.0.": "look.",
    "0.fc_layers.0.0.": "think.0.",
    "0.fc_layers.1.0.": "think.2.",
    "0.output_layer.": "answer.",
}
QUESTIONS = ("length", "width", "speed", "heading_x", "heading_y", "ship_type")
DESCRIBER_KEYS = {
    "model.encoder.0.model.features.": "backbone.",  # Sentinel-1
    "model.encoder.0.model.backbone.backbone.features.": "backbone.",  # Sentinel-2
    "model.encoder.0.model.fpn.fpn.inner_blocks.3.0.": "neck.0.",
    "model.encoder.0.model.fpn.fpn.layer_blocks.3.0.": "neck.1.",
} | {
    f"model.decoders.{question}.{old}": f"answers.{question}.{new}"
    for question in QUESTIONS
    for old, new in HEAD_PARTS.items()
}
KEYS = {"detector": DETECTOR_KEYS, "classifier": CLASSIFIER_KEYS, "describer": DESCRIBER_KEYS}
# The ImageNet classification head is in the checkpoints but is never used, and the describer
# uses only the coarsest level of its feature pyramid.
UNUSED = (".model.norm.", ".model.head.", ".backbone.norm.", ".backbone.head.", ".upsample.")
UNUSED += (".fpn.fpn.",)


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


def convert(checkpoint: Path, output: Path, kind: str = "detector") -> None:
    # weights_only refuses anything in the pickle except plain tensors and containers.
    state = torch.load(checkpoint, map_location="cpu", weights_only=True)["state_dict"]
    weights = rename(state, KEYS[kind])
    if kind == "describer":
        # Half the size, and the answers change by less than a hundredth of a metre or knot.
        weights = {
            name: value.half() if value.is_floating_point() else value
            for name, value in weights.items()
        }
    save_file(weights, output)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkpoint", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--kind", choices=KEYS, default="detector")
    args = parser.parse_args()
    convert(args.checkpoint, args.output, args.kind)


if __name__ == "__main__":
    main()
