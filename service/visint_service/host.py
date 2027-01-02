"""Changes between algorithms while the app is open.

Each algorithm has a library of its own, in `libraries/<name>`. Only one is open at a time. The
page is loaded again after a change, and the address stays the same.
"""

from __future__ import annotations

import asyncio
import re
import shutil
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from pathlib import Path

from fastapi import FastAPI
from visint_contracts.plugin import NAME, find_plugins

from .app import Service, create_app
from .checkup import REPORT
from .plugins import usual
from .problems import JobProblem
from .shared import Shared

LIBRARIES, CHOSEN = "libraries", "algorithm"
# What the operator chose for the app, and not for one library.
SETTINGS = ("language", "online", "processor", "sources.json", REPORT)


class Host:
    """The web app of the library that is open."""

    def __init__(
        self,
        folder: Path,
        plugins: Path,
        make: Callable[[Path, str], Service],
        secret: str,
        port: int,
        interface: Path | None = None,
        shared: Shared | None = None,
    ) -> None:
        self.folder, self.plugins, self._make = folder, plugins, make
        self._secret, self._port, self._interface = secret, port, interface
        self._shared = shared
        self._close: Callable[[], None] = lambda: None
        self._changing = asyncio.Lock()
        self._life: AbstractAsyncContextManager | None = None
        self._open(self._chosen())

    def _chosen(self) -> str:
        try:
            name = (self.folder / CHOSEN).read_text("ascii")
            if re.fullmatch(NAME, name) and self._library(name).is_dir():
                return name
        except (OSError, ValueError):
            pass
        return usual(find_plugins(self.plugins)[0])

    def _library(self, name: str) -> Path:
        return self.folder / LIBRARIES / name

    def _open(self, name: str) -> None:
        self.service = self._make(self._library(name), name)
        self.app: FastAPI = create_app(
            self.service, self._secret, self._port, self._interface, self.change, self._shared
        )
        self.app.state.close = self._close

    @property
    def state(self):
        return self.app.state

    def on_close(self, close: Callable[[], None]) -> None:
        self._close = self.app.state.close = close

    async def change(self, name: str) -> None:
        """Closes this library and opens that of another algorithm."""
        async with self._changing:
            old = self.service
            if old.plugins.now and name == old.plugins.now.name:
                return
            if name not in old.plugins.installed:
                raise JobProblem("This algorithm is not installed.")
            if old.busy:
                raise JobProblem(
                    "Work is still under way in this library. Wait for its end, or pause it."
                )
            before = self._library(old.folder.name)
            await asyncio.to_thread(self._take_settings, before, self._library(name))
            self.app.state.ending = True  # open pages let go, and load the new one
            await self._life.__aexit__(None, None, None)
            try:
                await asyncio.to_thread(self._open, name)
                (self.folder / CHOSEN).write_text(name, "ascii")
            except BaseException:  # the library is damaged, so the one before stays
                await asyncio.to_thread(self._open, before.name)
                raise
            finally:
                await self._begin()

    @staticmethod
    def _take_settings(old: Path, new: Path) -> None:
        new.mkdir(parents=True, exist_ok=True)
        for name in SETTINGS:
            if (old / name).is_file():
                shutil.copy2(old / name, new / name)  # with who may read it
            else:
                (new / name).unlink(missing_ok=True)

    async def _begin(self) -> None:
        self._life = self.app.router.lifespan_context(self.app)
        await self._life.__aenter__()

    async def __call__(self, scope: dict, receive: Callable, send: Callable) -> None:
        if scope["type"] != "lifespan":
            await self.app(scope, receive, send)
            return
        await receive()
        await self._begin()
        await send({"type": "lifespan.startup.complete"})
        await receive()
        await self._life.__aexit__(None, None, None)
        await send({"type": "lifespan.shutdown.complete"})
