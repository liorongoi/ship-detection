"""The limit on memory for processes that read files from outside."""

import subprocess
import sys

TRY = """
from shipdet_worker.limits import limit_memory
import numpy as np
limit_memory(1024**3)
np.ones(200_000_000, "uint8")
print("small", flush=True)
try:
    np.ones(2_000_000_000, "uint8")
except MemoryError:
    print("large refused")
"""


def test_only_too_much_memory_is_refused():
    done = subprocess.run([sys.executable, "-c", TRY], capture_output=True, text=True, timeout=60)
    assert done.stdout.split("\n")[:2] == ["small", "large refused"], done.stderr
