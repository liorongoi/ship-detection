"""Every pixel brighter than 9000 in the first band is a target. For tests of the app itself."""

import hashlib
import time

import numpy as np
from visint_contracts.detector import RawDetection
from visint_worker.plugins import ModelError

SLOWLY = 0.03  # seconds for each group, so that a test can interrupt it


class BrightTest:
    def find(self, tiles):
        time.sleep(SLOWLY)
        return [
            [
                # The score depends on where the target lies in the tile, as with a real model.
                RawDetection(
                    x + 0.5,
                    y + 0.5,
                    0.9 + (x + y) / 20000,
                    (x - 1, y - 1, x + 2, y + 2),
                    moving=False,
                )
                for y, x in np.argwhere(piece.pixels[0] > 9000).tolist()
            ]
            for piece in tiles
        ]


def load(setup):
    return BrightTest()


def learn(folder, order, say):
    """What a training says and leaves, without the training."""
    say({"stage": "Training", "done": 1, "total": 4})
    while (folder.parent / "wait").exists():
        time.sleep(0.02)
    if (folder.parent / "fail").exists():
        raise ModelError("Training needs an NVIDIA graphics card.")
    apart = [len(image["targets"]) for image in order["images"] if image["check"]]
    (folder / "learned.safetensors").write_bytes(b"weights")
    return {
        "sha256": hashlib.sha256(b"weights").hexdigest(),
        "learned_targets": sum(len(i["targets"]) for i in order["images"]) - sum(apart),
        "learned_others": 0,
        "lost_images": 0,
        "targets": sum(apart),
        "cutoff": 0.42,
        "before": {"found": 1, "false": 9},
        "after": {"found": 2, "false": 3},
    }
