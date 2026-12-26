"""The real worker program with a stand-in for the model, for tests without weights."""

import hashlib
import json
import sys
import time
from dataclasses import replace
from pathlib import Path

import torch
from shipdet_contracts.detector import RawDetection
from shipdet_worker import cli, job
from shipdet_worker.descriptions import describe

SLOWLY = 0.03  # seconds for each group, so that a test can interrupt it


class BrightSpots:
    """Every pixel brighter than 9000 in the first band is a ship."""

    fast = None

    def __init__(self, satellite, *_, learned=None, **__):
        self.description = describe(satellite)
        if learned:
            self.description = replace(self.description, version=learned.version)

    def prepare(self, pixels):
        return torch.from_numpy(pixels)

    def may_hold_ship(self, pixels):
        return True

    def predict(self, tiles):
        time.sleep(SLOWLY)
        return [
            [
                # The score depends on where the ship lies in the tile, as with a real model.
                RawDetection(x + 0.5, y + 0.5, 0.9 + (x + y) / 20000, (x - 1, y - 1, x + 2, y + 2))
                for y, x in torch.nonzero(t[0] > 9000).tolist()
            ]
            for t in tiles
        ]


def learn(folder):
    """What a training says and leaves, without the training."""
    order = json.loads((folder / "order.json").read_text())
    print(json.dumps({"stage": "Training", "done": 1, "total": 4}), flush=True)
    while (folder.parent / "wait").exists():
        time.sleep(0.02)
    if (folder.parent / "fail").exists():
        print(json.dumps({"problem": "Training needs an NVIDIA graphics card."}), flush=True)
        return 1
    apart = [len(image["ships"]) for image in order["images"] if image["check"]]
    (folder / "learned.safetensors").write_bytes(b"weights")
    result = {
        "sha256": hashlib.sha256(b"weights").hexdigest(),
        "learned_ships": sum(len(i["ships"]) for i in order["images"]) - sum(apart),
        "learned_others": 0,
        "lost_images": 0,
        "ships": sum(apart),
        "cutoff": 0.42,
        "before": {"found": 1, "false": 9},
        "after": {"found": 2, "false": 3},
    }
    (folder / "result.json").write_text(json.dumps(result))
    return 0


if __name__ == "__main__":
    if sys.argv[1] == "learn":
        sys.exit(learn(Path(sys.argv[2])))
    if sys.argv[1] == "job":
        sys.exit(job.main(Path(sys.argv[2]), "--finish-early" in sys.argv, BrightSpots))
    sys.exit(cli.main())
