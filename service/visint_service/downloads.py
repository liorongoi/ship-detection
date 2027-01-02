"""Fetches chosen images one by one, and carries on after an interruption (SRC-7 to SRC-9)."""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import re
import shutil
import threading
import time
import urllib.error
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from visint_contracts.api import Download

from . import search
from .internet import OFF, Internet, NoAnswer
from .jobs import JobProblem
from .library import Library
from .search import RemoteFile

CONNECTIONS = 4  # the most that providers allow at once
WAITS = (2, 10, 30, 60)  # seconds between attempts
SPARE_BYTES = 5 * 10**9
log = logging.getLogger(__name__)


class Stopped(Exception):
    """The operator took it off the list, or the app closes."""


class Downloads:
    def __init__(
        self, folder: Path, internet: Internet, library: Library, changed: Callable[[], None]
    ) -> None:
        self.folder, self.internet, self.library = folder, internet, library
        self._changed = changed
        self._work = threading.Condition()
        self._list: dict[str, Download] = {}  # in the order of the queue
        self._bytes: dict[str, int] = {}
        self._closing = False
        folder.mkdir(parents=True, exist_ok=True)
        for note in sorted(folder.glob("*.json"), key=lambda p: p.stat().st_mtime):
            number = note.stem
            self._list[number] = Download(
                id=number, name=number, state="queued", progress=0, megabytes=None, error=None
            )
        self._thread = threading.Thread(target=self._loop, name="downloads", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def close(self) -> None:
        with self._work:
            self._closing = True
            self._work.notify_all()
        if self._thread.is_alive():
            self._thread.join(timeout=10)

    def all(self) -> list[Download]:
        with self._work:
            return [item.model_copy() for item in self._list.values()]

    def add(self, numbers: list[str]) -> list[str]:
        """Gives those that were not on the list yet."""
        if not self.internet.on:
            raise JobProblem(OFF)
        if not all(re.fullmatch(r"S[12]\w{18,118}", n) for n in numbers):
            raise JobProblem("This image is not known.")
        begun = []
        with self._work:
            for number in numbers:
                item = self._list.get(number)
                if item and item.state != "failed":
                    continue
                begun.append(number)
                (self.folder / f"{number}.json").write_text("{}", "utf-8")
                self._list.pop(number, None)
                self._list[number] = Download(
                    id=number, name=number, state="queued", progress=0, megabytes=None, error=None
                )
            self._work.notify_all()
        self._changed()
        return begun

    def remove(self, number: str) -> None:
        with self._work:
            item = self._list.pop(number, None)
            if item is None:
                return
            (self.folder / f"{number}.json").unlink(missing_ok=True)
            if item.state != "running":  # else the loop clears it when it has stopped
                shutil.rmtree(self.folder / number, ignore_errors=True)
        self._changed()

    # ---- the work ----

    def _loop(self) -> None:
        while True:
            with self._work:
                while not self._closing and not (self.internet.on and self._next()):
                    self._work.wait(timeout=5)  # the switch may have been turned on
                if self._closing:
                    return
                item = self._next()
                assert item is not None  # noqa: S101
                item.state = "running"
            self._changed()
            try:
                self._one(item)
            except Stopped:
                if self._closing:
                    return
                self._set_aside(item)
            except (JobProblem, OSError) as error:
                if not self.internet.on:
                    self._set_aside(item)
                    continue
                log.warning("%s: %s", item.id, error)
                item.error = str(error) if isinstance(error, JobProblem) else "It could not be "
                if not isinstance(error, JobProblem):
                    item.error += "saved. Check that the disk is not full."
                item.state = "failed"
            except Exception:
                log.exception("%s", item.id)
                item.error, item.state = "The provider gave an unexpected answer.", "failed"
            else:
                with self._work:
                    self._list.pop(item.id, None)
                    (self.folder / f"{item.id}.json").unlink(missing_ok=True)
                shutil.rmtree(self.folder / item.id, ignore_errors=True)
            self._changed()

    def _set_aside(self, item: Download) -> None:
        """After an interruption: waits for the switch, or clears what was taken off the list."""
        with self._work:
            waits = self._list.get(item.id) is item
            if waits:
                item.state = "queued"
        if not waits:
            shutil.rmtree(self.folder / item.id, ignore_errors=True)
        self._changed()

    def _next(self) -> Download | None:
        return next((item for item in self._list.values() if item.state == "queued"), None)

    def _go_on(self, item: Download) -> None:
        if self._closing or self._list.get(item.id) is not item or not self.internet.on:
            raise Stopped

    def _one(self, item: Download) -> None:
        note = self.folder / f"{item.id}.json"
        plan = json.loads(note.read_text("utf-8"))
        if not plan:
            name, wanted = search.files(self.internet, item.id)
            plan = {"name": name, "files": [vars(file) for file in wanted]}
            for file in wanted:
                if not _safe(file.name) or not _safe(name):
                    raise JobProblem("The provider gave a file name that is not safe to use.")
            self._go_on(item)
            note.write_text(json.dumps(plan), "utf-8")
        files = [RemoteFile(**file) for file in plan["files"]]
        total = sum(file.size for file in files)
        product = self.folder / item.id / plan["name"]
        item.name, item.megabytes = plan["name"].removesuffix(".SAFE"), round(total / 1e6, 1)
        if total + SPARE_BYTES > shutil.disk_usage(self.folder).free + _size(product):
            raise JobProblem("There is not enough free disk space for this image.")
        progress = _Progress(item, total, _size(product), self._changed)
        ticket = _Ticket(self.internet) if item.id.startswith("S1") else None
        with ThreadPoolExecutor(CONNECTIONS) as pool:
            tasks = [
                pool.submit(self._fetch, item, file, product, progress, ticket) for file in files
            ]
            for task in tasks:
                task.result()
        [answer] = self.library.take([product])
        if answer.problem:
            raise JobProblem(answer.problem)

    def _fetch(
        self,
        item: Download,
        file: RemoteFile,
        product: Path,
        progress: _Progress,
        ticket: _Ticket | None,
    ) -> None:
        target = product / file.name
        target.parent.mkdir(parents=True, exist_ok=True)
        for wait in (*WAITS, None):
            self._go_on(item)
            try:
                self._receive(item, file, target, progress, ticket)
            except urllib.error.HTTPError as error:
                if error.code in (401, 403) and ticket:
                    ticket.renew()  # it is only good for about an hour
                elif error.code < 500 and error.code != 429:
                    raise JobProblem("The provider refused to send this image.") from error
            except OSError as error:
                if not isinstance(error, (urllib.error.URLError, ConnectionError, TimeoutError)):
                    raise  # the disk, not the line
            if target.is_file() and target.stat().st_size == file.size:
                if file.md5 and _md5(target) != file.md5:
                    progress.add(-file.size)
                    target.unlink()
                else:
                    return
            if wait is None:
                raise NoAnswer("The download broke off. Try again; it goes on where it stopped.")
            for _ in range(wait * 4):
                self._go_on(item)
                time.sleep(0.25)

    def _receive(
        self,
        item: Download,
        file: RemoteFile,
        target: Path,
        progress: _Progress,
        ticket: _Ticket | None,
    ) -> None:
        have = target.stat().st_size if target.is_file() else 0
        if have > file.size:
            progress.add(-have)
            target.unlink()
            have = 0
        if have == file.size and target.is_file():
            return
        url = f"{file.url}?{ticket.text()}" if ticket else file.url
        with self.internet.open(url, start=have) as answer:
            if have and answer.status != 206:  # the provider begins from the start again
                progress.add(-have)
                have = 0
            with target.open("ab" if have else "wb") as saved:
                while have < file.size and (part := answer.read(1 << 18)):
                    self._go_on(item)
                    saved.write(part)
                    have += len(part)
                    progress.add(len(part))


class _Progress:
    """Adds up what all connections received, and tells the interface about twice a second."""

    def __init__(self, item: Download, total: int, have: int, changed: Callable[[], None]) -> None:
        self._item, self._total, self._have, self._changed = item, max(1, total), have, changed
        self._lock = threading.Lock()
        self._told = 0.0

    def add(self, count: int) -> None:
        with self._lock:
            self._have += count
            self._item.progress = min(1.0, max(0.0, self._have / self._total))
            tell = time.monotonic() - self._told > 0.5
            if tell:
                self._told = time.monotonic()
        if tell:
            self._changed()


class _Ticket:
    """The provider's permission to read, shared by all connections of one download."""

    def __init__(self, internet: Internet) -> None:
        self._internet, self._lock, self._text = internet, threading.Lock(), ""

    def text(self) -> str:
        with self._lock:
            if not self._text:
                self._text = search.signature(self._internet)
            return self._text

    def renew(self) -> None:
        with self._lock:
            self._text = ""


def _safe(name: str) -> bool:
    return all(re.fullmatch(r"[\w+.\-]+", p) and p.strip(".") for p in name.split("/"))


def _size(folder: Path) -> int:
    return sum(p.stat().st_size for p in folder.rglob("*") if p.is_file())


def _md5(path: Path) -> str:
    with path.open("rb") as file:
        found = hashlib.file_digest(file, lambda: hashlib.md5(usedforsecurity=False))
    return base64.b64encode(found.digest()).decode()
