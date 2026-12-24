"""Compares the speed of the detectors with that of the last release, on this computer (PER-14).

Both versions take turns, so that a busy or a slow computer does not matter. The last release is
the newest earlier commit with [installer] in its message. It fails if a detector is more than a
tenth slower.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ALLOWED = 1.1
SAMPLES = ROOT / "tools" / "test_kit" / "samples"
MEASURE = """
import json, sys, time
from pathlib import Path
import numpy as np, torch
from shipdet_worker.descriptions import describe
from shipdet_worker.detectors import load_detector
folder, samples, satellite = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
detector = load_detector(satellite, folder, torch.device("cpu"))
sample = np.load(samples / f"sample-{describe(satellite).name}.npz")["pixels"].astype(np.float32)
times = []
for _ in range(3):
    begin = time.perf_counter()
    detector.predict(detector.prepare(sample)[None])
    times.append(time.perf_counter() - begin)
print(json.dumps(min(times[1:])))  # the first one also warms up
"""


def seconds(tree: Path, models: Path, satellite: str) -> float:
    path = os.pathsep.join(str(tree / part) for part in ("contracts", "worker"))
    done = subprocess.run(
        [sys.executable, "-c", MEASURE, str(models), str(SAMPLES), satellite],
        env=os.environ | {"PYTHONPATH": path},
        stdout=subprocess.PIPE,
        text=True,
        check=True,
        cwd=tree,
    )
    return json.loads(done.stdout.splitlines()[-1])


def git(*words: str) -> str:
    return subprocess.run(
        ["git", "-C", str(ROOT), *words], stdout=subprocess.PIPE, text=True, check=True
    ).stdout.strip()


parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("models", type=Path)
parser.add_argument("--with", dest="other", help="a commit, instead of the last release")
args = parser.parse_args()
other = args.other or git(
    "log", "-1", "--format=%H", "--fixed-strings", "--grep=[installer]", "HEAD~1"
)
if not other:
    sys.exit("There is no earlier release to compare with.")

slower = False
with tempfile.TemporaryDirectory() as folder:
    old = Path(folder) / "old"
    git("worktree", "add", "--detach", str(old), other)
    try:
        for satellite in ("S1", "S2", "L8"):
            before, after = [], []
            for _ in range(2):
                before.append(seconds(old, args.models.resolve(), satellite))
                after.append(seconds(ROOT, args.models.resolve(), satellite))
            ratio = min(after) / min(before)
            slower |= ratio > ALLOWED
            print(
                f"{satellite}  {other[:7]} {min(before):.2f} s   now {min(after):.2f} s   "
                f"{'TOO SLOW' if ratio > ALLOWED else 'good'} ({ratio - 1:+.0%})",
                flush=True,
            )
    finally:
        git("worktree", "remove", "--force", str(old))
sys.exit(slower)
