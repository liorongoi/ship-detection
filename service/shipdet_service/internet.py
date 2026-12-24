"""The only place that contacts anything outside this computer (SEC-2).

It is off until the operator switches it on, and the choice is kept in the library folder.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from .jobs import JobProblem

AGENT = "ship-finder/0.1"
OFF = "Internet functions are switched off in Settings."


class NoAnswer(JobProblem):
    """The other side cannot be reached now, so it is worth trying again later."""


class Internet:
    def __init__(self, folder: Path, locked: bool = False) -> None:
        self._file, self.locked = folder / "online", locked
        # A file that exists or not cannot be half written.
        self._on = self._file.exists() and not locked

    @property
    def on(self) -> bool:
        return self._on

    def switch(self, on: bool) -> None:
        if on and self.locked:
            raise JobProblem("This copy of the app was installed without internet functions.")
        if on:
            self._file.touch()
        else:
            self._file.unlink(missing_ok=True)
        self._on = on

    def open(self, url: str, body: Any = None, start: int = 0, method: str | None = None):
        """An open answer, to be used in a `with` block."""
        if not self._on:
            raise JobProblem(OFF)
        if not url.startswith("https://"):
            raise JobProblem("An address that is not safe was refused.")
        headers = {"user-agent": AGENT}
        if start:
            headers["range"] = f"bytes={start}-"
        if body is not None:
            headers["content-type"] = "application/json"
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(url, data, headers, method=method)  # noqa: S310
        return urllib.request.urlopen(request, timeout=60)  # noqa: S310

    def json(self, url: str, body: Any = None) -> Any:
        try:
            with self.open(url, body) as answer:
                return json.load(answer)
        except (OSError, ValueError) as error:
            raise NoAnswer(
                "The image provider does not answer. Check the internet connection."
            ) from error
