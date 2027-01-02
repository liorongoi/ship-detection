"""Starts the worker program. The service itself never opens an operator's file (SEC-3)."""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

# -I: Python looks for modules only where they were installed.
WORKER = (sys.executable, "-I", "-m", "visint_worker.cli")
# No black window for every worker.
QUIET = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}
SECONDS_FOR_EACH = 120


def inspect(
    paths: Sequence[Path], worker: Sequence[str] = WORKER, command: str = "inspect"
) -> list[dict]:
    """What each path holds. A file that crashes or stalls the check is refused alone.

    The command `place` tells only where pictures lie that are no satellite product.
    """
    answers: list[dict] = []
    left = list(paths)
    while left:
        lines, stalled = _ask(left, worker, command)
        for line in lines:
            answers += json.loads(line)
        left = left[len(lines) :]
        if left:
            path = left.pop(0)
            why = "took too long to read" if stalled else "is damaged and could not be opened"
            answers.append({"path": str(path), "problem": f"{path.name} {why}. Copy it again."})
    return answers


def _ask(paths: list[Path], worker: Sequence[str], command: str) -> tuple[list[str], bool]:
    question = "".join(json.dumps(str(p)) + "\n" for p in paths)
    try:
        done = subprocess.run(  # noqa: S603
            [*worker, command],
            input=question,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            timeout=SECONDS_FOR_EACH * len(paths),
            check=False,
            **QUIET,
        )
        return done.stdout.splitlines()[: len(paths)], False
    except subprocess.TimeoutExpired as error:
        seen = error.stdout or b""
        text = seen.decode("utf-8", "replace") if isinstance(seen, bytes) else seen
        # The last line may be cut short.
        return [line for line in text.splitlines(keepends=True) if line.endswith("\n")], True
