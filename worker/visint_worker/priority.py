"""Lets other programs go first, so that the computer stays usable (PER-12)."""

from __future__ import annotations

import sys

import psutil


def lower_priority() -> None:
    psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS if sys.platform == "win32" else 5)
