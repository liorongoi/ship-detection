"""Checks that our networks give the same numbers as the published code.

Builds each model twice, with the original rslearn classes and with ours, loads
the same published weights into both and compares every detection on the same
input. Needs rslearn, which the app itself does not use:

    pip install rslearn==<version>
    python tools/compare_with_reference.py --checkpoints DIR

DIR holds s1.ckpt, s2.ckpt, l8.ckpt and l8cls.ckpt (see docs/models.md).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import torch
from rslearn.models.faster_rcnn import FasterRCNN
from rslearn.models.fpn import Fpn
from rslearn.models.pooling_decoder import PoolingDecoder
from rslearn.models.simple_time_series import SimpleTimeSeries
from rslearn.models.swin import Swin
from rslearn.train.model_context import ModelContext, RasterImage
from shipdet_worker.convert import CLASSIFIER_KEYS, DETECTOR_KEYS, rename
from shipdet_worker.nets import ShipClassifier, ShipNet

LAYERS = [1, 3, 5, 7]


def read_state(path: Path) -> dict:
    return torch.load(path, weights_only=True, map_location="cpu")["state_dict"]


def parts(state: dict, prefix: str) -> dict:
    return {k.removeprefix(prefix): v for k, v in state.items() if k.startswith(prefix)}


def reference(state: dict, channels: int, dates: int, fpn: int):
    encoder = Swin(input_channels=channels, output_layers=LAYERS)
    if dates > 1:
        encoder = SimpleTimeSeries(encoder, groups=[[i] for i in range(dates)])
    width = [c * dates for c in (128, 256, 512, 1024)]
    pyramid = Fpn(width, fpn)
    head = FasterRCNN([4, 8, 16, 32], fpn, 2, [[32], [64], [128], [256]])
    encoder.load_state_dict(parts(state, "model.encoder.0."))
    pyramid.load_state_dict(parts(state, "model.encoder.1."))
    head.load_state_dict(parts(state, "model.decoders.detect.0."))
    for module in (encoder, pyramid, head):
        module.eval()

    def run(tiles: torch.Tensor):
        # rslearn images are channel, time, height, width.
        images = [t.reshape(dates, channels, *t.shape[1:]).transpose(0, 1) for t in tiles]
        context = ModelContext(
            inputs=[{"image": RasterImage(i)} for i in images], metadatas=[None] * len(images)
        )
        return head(pyramid(encoder(context), context), context).outputs

    return run


def fake_tiles(channels: int, seed: int) -> torch.Tensor:
    """Dark noisy sea with bright blobs, so that the detectors have work to do."""
    rng = torch.Generator().manual_seed(seed)
    tiles = torch.rand((2, channels, 512, 512), generator=rng) * 0.05 + 0.15
    for x, y in torch.randint(20, 480, (12, 2), generator=rng).tolist():
        tiles[:, :, y : y + 4, x : x + 14] += 0.6
    return tiles.clamp(0, 1)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--checkpoints", type=Path, required=True)
    parser.add_argument("--tiles", type=Path, help="folder of real tiles, <model>.pt")
    args = parser.parse_args()
    worst = 0.0
    for name, channels, dates, fpn in [("s1", 2, 2, 256), ("s2", 9, 1, 128), ("l8", 7, 1, 128)]:
        state = torch.load(
            args.checkpoints / f"{name}.ckpt", weights_only=True, map_location="cpu"
        )["state_dict"]
        net = ShipNet(channels, dates, fpn).eval()
        net.load_state_dict(rename(state, DETECTOR_KEYS))
        real = args.tiles / f"{name}.pt" if args.tiles else None
        tiles = torch.load(real) if real and real.exists() else fake_tiles(channels * dates, 1)
        with torch.inference_mode():
            ours, theirs = net(tiles), reference(state, channels, dates, fpn)(tiles)
        count = 0
        for a, b in zip(ours, theirs, strict=True):
            if len(a["scores"]) != len(b["scores"]):
                print(f"{name}: different number of detections")
                return 1
            count += len(a["scores"])
            for key in ("boxes", "scores"):
                if len(a[key]):
                    worst = max(worst, (a[key] - b[key]).abs().max().item())
        print(f"{name}: {count} detections, largest difference so far {worst:.2e}")

    state = torch.load(args.checkpoints / "l8cls.ckpt", weights_only=True, map_location="cpu")[
        "state_dict"
    ]
    net = ShipClassifier().eval()
    net.load_state_dict(rename(state, CLASSIFIER_KEYS))
    encoder = Swin(input_channels=7, output_layers=LAYERS).eval()
    encoder.load_state_dict(parts(state, "model.encoder.0."))
    pool = PoolingDecoder(1024, 2).eval()
    pool.load_state_dict(parts(state, "model.decoders.class.0."))
    crops = fake_tiles(7, 2)[:, :, :64, :64]
    context = ModelContext(
        inputs=[{"image": RasterImage(c[:, None])} for c in crops], metadatas=[None, None]
    )
    with torch.inference_mode():
        theirs = torch.softmax(pool(encoder(context), context).feature_vector, 1)[:, 0]
        worst = max(worst, (net(crops) - theirs).abs().max().item())
    print(f"largest difference overall: {worst:.2e}")
    return 0 if worst < 1e-3 else 1


if __name__ == "__main__":
    sys.exit(main())
