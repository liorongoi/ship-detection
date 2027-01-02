"""Files of a shared server that its people may use, and files on their way to or from them.

In the app of one operator a path comes from a window of the system, and the operator may open
whatever Windows lets them open. On a server the page is somewhere else. So there a path may only
be in a folder that the administrator named, or in the person's own folder of the exchange, where
uploads arrive and where files wait to be fetched.
"""

from __future__ import annotations

import logging
import os
import secrets
import shutil
import threading
import time
import uuid
import zipfile
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from visint_contracts.api import ServerEntry, ServerFolder

from .people import PERSON
from .problems import JobProblem
from .store import safe_parts

log = logging.getLogger(__name__)

MOST_ENTRIES = 2000
KEPT_S = 24 * 3600  # what nobody fetched
TICKET_S = 300
FREE = 5 * 10**9  # bytes that an upload must leave, or the library could not be written any more
ELSEWHERE = "This folder may not be used. Choose one that the server offers."
NAMES = {
    "new_backup": "{day}.plusbackup",
    "new_log": "Navalytics Plus log {day}.zip",
    "new_pdf": "Area report {day}.pdf",
    "new_training": "Training data {day}",
}


@dataclass(frozen=True)
class Ticket:
    """Lets the browser fetch one file without our header, which a download cannot carry."""

    path: Path
    to_read: bool
    end: float


class Exchange:
    def __init__(self, folder: Path, roots: Sequence[Path]) -> None:
        self.folder, self.roots = folder, tuple(root.resolve() for root in roots)
        self._lock = threading.Lock()
        self._tickets: dict[str, Ticket] = {}
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.tidy()

    # ---- which files may be used ----

    def _own(self) -> Path:
        person = PERSON.get()
        if person is None:  # every request of a shared server has one
            raise JobProblem(ELSEWHERE)
        return self.folder.resolve() / person.id

    def given(self, text: str) -> Path:
        """A file or folder to read, or a folder of the server to watch."""
        return self._inside(text, (*self.roots, self._own()))

    def on_server(self, text: str) -> Path:
        """One that stays, so no upload."""
        return self._inside(text, self.roots)

    def fresh(self, text: str) -> Path:
        """A place to write. Only one that `new` gave, so that no file is ever written over."""
        return self._inside(text, (self._own(),))

    @staticmethod
    def _inside(text: str, roots: Iterable[Path]) -> Path:
        try:
            path = Path(text)
            real = path.resolve()  # a link must not lead out
        except (OSError, ValueError, RuntimeError) as error:
            raise JobProblem(ELSEWHERE) from error
        if not path.is_absolute() or not any(real.is_relative_to(root) for root in roots):
            raise JobProblem(ELSEWHERE)
        return real

    def offers(self, text: str) -> bool:
        """Whether people may use this file of the server."""
        try:
            self.on_server(text)
        except JobProblem:
            return False
        return True

    def look(self, text: str | None) -> ServerFolder:
        """What lies in a folder, for choosing."""
        if text is None:
            return ServerFolder(
                path=None,
                parent=None,
                entries=[
                    ServerEntry(name=str(root), path=str(root), folder=True, bytes=None)
                    for root in self.roots
                ],
                more=0,
            )
        path = self.on_server(text)
        found = []
        try:
            with os.scandir(path) as entries:
                for entry in entries:
                    if entry.name.startswith(".") or entry.is_symlink():
                        continue
                    folder = entry.is_dir(follow_symlinks=False)
                    if not folder and not entry.is_file(follow_symlinks=False):
                        continue
                    size = None if folder else entry.stat(follow_symlinks=False).st_size
                    found.append(
                        ServerEntry(name=entry.name, path=entry.path, folder=folder, bytes=size)
                    )
        except OSError as error:
            raise JobProblem("This folder cannot be opened by the server.") from error
        found.sort(key=lambda one: (not one.folder, one.name.casefold()))
        return ServerFolder(
            path=str(path),
            parent=None if path in self.roots else str(path.parent),
            entries=found[:MOST_ENTRIES],
            more=max(0, len(found) - MOST_ENTRIES),
        )

    # ---- files on their way ----

    def new(self, kind: str) -> Path:
        return self.place(NAMES[kind].format(day=date.today()))

    def place(self, name: str) -> Path:
        """An empty folder of its own, for a file with this name."""
        self.tidy()
        if safe_parts(name) != (name,) or len(name) > 200:
            raise JobProblem("This file has a name that is not safe to use.")
        self.check_room()
        folder = self._own() / uuid.uuid4().hex
        folder.mkdir(parents=True, mode=0o700)
        return folder / name

    def check_room(self) -> None:
        if shutil.disk_usage(self.folder).free < FREE:
            raise JobProblem("The disk of the server is full. Tell your administrator.")

    def pack(self, name: str, files: Iterable[tuple[Path, str]]) -> Path:
        """One zip with these files under these names."""
        target = self.place(name)
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as packed:
            for path, inside in files:
                packed.write(path, inside)
        return target

    def packed(self, path: Path) -> Path:
        """A folder as a zip. A file stays as it is."""
        if not path.is_dir():
            return path
        files = (one for one in sorted(path.rglob("*")) if one.is_file() and not one.is_symlink())
        return self.pack(
            f"{path.name}.zip", ((one, str(one.relative_to(path.parent))) for one in files)
        )

    def ticket(self, path: Path, to_read: bool = False) -> str:
        if not path.is_file():
            raise JobProblem("This file is not there any more.")
        number, now = secrets.token_urlsafe(32), time.monotonic()
        with self._lock:
            self._tickets = {k: t for k, t in self._tickets.items() if t.end > now}
            self._tickets[number] = Ticket(path, to_read, now + TICKET_S)
        return number

    def take(self, number: str) -> Ticket | None:
        with self._lock:
            ticket = self._tickets.get(number)
        if ticket and ticket.end > time.monotonic() and ticket.path.is_file():
            return ticket
        return None

    def tidy(self) -> None:
        """Takes away what nobody fetched within a day."""
        end = time.time() - KEPT_S
        for place in self.folder.glob("*/*"):
            try:
                if place.stat().st_mtime < end:
                    shutil.rmtree(place)
            except OSError as error:
                log.warning("an old file of the exchange stays: %s", type(error).__name__)
