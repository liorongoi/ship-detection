"""Makes worker/visint_worker/egm96.npz: the height of the sea, every half degree.

Get egm96-15.pgm from https://sourceforge.net/projects/geographiclib/files/geoids-distrib/ and run
    python tools/make_geoid.py egm96-15.pgm
"""

import sys
from pathlib import Path

import numpy as np

STEP = 2  # of the 15 minutes of the file


def main() -> None:
    raw = Path(sys.argv[1]).read_bytes()
    *head, size, _most = [line for line in raw[:4096].split(b"\n") if line][: _head(raw)]
    about = dict(line[2:].split(b" ", 1) for line in head if line.startswith(b"# "))
    width, height = map(int, size.split())
    values = np.frombuffer(raw[-2 * width * height :], ">u2").reshape(height, width)
    metres = values * float(about[b"Scale"]) + float(about[b"Offset"])
    path = Path(__file__).parents[1] / "worker/visint_worker/egm96.npz"
    np.savez_compressed(path, cm=np.round(metres[::STEP, ::STEP] * 100).astype("<i2"))


def _head(raw: bytes) -> int:
    """How many lines come before the values. The last one is 65535, the highest value."""
    return raw[:4096].split(b"\n").index(b"65535") + 1


if __name__ == "__main__":
    main()
