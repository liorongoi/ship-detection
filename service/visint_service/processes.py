"""Starts the worker program. The service itself never opens an operator's file (SEC-3)."""

from __future__ import annotations

import json
import subprocess
import sys
import threading
from collections.abc import Sequence
from pathlib import Path

# -I: Python looks for modules only where they were installed.
WORKER = (sys.executable, "-I", "-m", "visint_worker.cli")
# No black window for every worker.
QUIET = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}
SECONDS_FOR_EACH = 120


class Stopped(Exception):
    """The app is closing."""


class Workers:
    """Workers that are still running can be ended from another thread, when the app closes."""

    def __init__(self, worker: Sequence[str] = WORKER) -> None:
        self.worker = tuple(worker)
        self._lock = threading.Lock()
        self._running: set[subprocess.Popen] = set()
        self._closed = False

    def close(self) -> None:
        with self._lock:
            self._closed = True
            for process in self._running:
                process.kill()

    def inspect(self, paths: Sequence[Path], command: str = "inspect") -> list[dict]:
        """What each path holds. A file that crashes or stalls the check is refused alone.

        The command `place` tells only where pictures lie that are no satellite product.
        """
        answers: list[dict] = []
        left = list(paths)
        while left:
            lines, stalled = self._ask(left, command)
            for line in lines:
                answers += json.loads(line)
            left = left[len(lines) :]
            if left:
                path = left.pop(0)
                why = "took too long to read" if stalled else "is damaged and could not be opened"
                answers.append({"path": str(path), "problem": f"{path.name} {why}. Copy it again."})
        return answers

    def _ask(self, paths: list[Path], command: str) -> tuple[list[str], bool]:
        question = "".join(json.dumps(str(p)) + "\n" for p in paths)
        with self._lock:
            if self._closed:
                raise Stopped
            process = subprocess.Popen(  # noqa: S603
                [*self.worker, command],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                **QUIET,
            )
            self._running.add(process)
        try:
            text, _ = process.communicate(question, timeout=SECONDS_FOR_EACH * len(paths))
            stalled = False
        except subprocess.TimeoutExpired:
            process.kill()
            text, _ = process.communicate()
            stalled = True
        finally:
            with self._lock:
                self._running.discard(process)
        if self._closed:  # what it did not answer is no fault of the file
            raise Stopped
        # The last line may be cut short.
        lines = [line for line in text.splitlines(keepends=True) if line.endswith("\n")]
        return lines[: len(paths)], stalled


def inspect(paths: Sequence[Path], worker: Sequence[str] = WORKER) -> list[dict]:
    return Workers(worker).inspect(paths)
