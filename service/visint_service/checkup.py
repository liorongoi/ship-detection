"""The self-test of this computer, and a file for support (REL-3, REL-4)."""

from __future__ import annotations

import csv
import io
import os
import re
import subprocess
import threading
import zipfile
from collections.abc import Callable, Iterable, Sequence
from importlib.metadata import version
from pathlib import Path

from .jobs import JobProblem
from .processes import QUIET, WORKER
from .store import Store

REPORT = "selftest.txt"
PASSED = "RESULT: everything passed"
LONGEST_S = 3600
# No names or places of images, because a name tells when and where it was taken.
JOBS = """SELECT job.created_utc, job.finished_utc, image.satellite, job.state, job.detector,
                 job.detector_version, job.ran_on, round(job.seconds_used) AS seconds, job.error
            FROM job JOIN image ON image.id = job.image_id ORDER BY job.created_utc"""


# A path in quotes, or without them up to the end of the line, because it may hold spaces.
LONGEST_LINE = 500
START = r"(?:[A-Za-z]:[\\/]|[\\/]{2}|/(?=\w))"
PATHS = re.compile(rf"""(["']){START}[^"'\n]*\1|(?<![\w:/<.]){START}[^"'\n]*""")


def _without_names(text: str, names: Iterable[str] = ()) -> str:
    """Takes out the given names, every path, and every word with a date as products have it."""
    for name in sorted(filter(None, names), key=len, reverse=True):
        text = text.replace(name, "(image)")
    # Cut, because the search takes very long in a line without an end.
    text = "\n".join(line[:LONGEST_LINE] for line in text.split("\n"))
    text = PATHS.sub(_program_file, text)
    return re.sub(r"[^\s\"']*\d{8}[^\s\"']*", "(image)", text)


def _program_file(path: re.Match) -> str:
    """Where in the program a fault happened may stay, but not where the program is."""
    found = re.search(r"[\\/]([\w-]+[\\/]+[\w-]+\.py)([\"'])$", path[0])
    return f"{found[2]}{found[1]}{found[2]}" if found else "(path)"


class Checkup:
    def __init__(
        self,
        store: Store,
        folder: Path,
        plugins: Path,
        changed: Callable[[], None],
        worker: Sequence[str] = WORKER,
    ) -> None:
        self.store, self.folder, self.plugins = store, folder, plugins
        self._changed, self._worker = changed, worker
        self._lock = threading.Lock()
        self._running: subprocess.Popen | None = None
        self._closing = False

    @property
    def state(self) -> str:
        """'running', 'passed', 'failed', or 'none' before the first test of this version."""
        if self._running:
            return "running"
        try:
            text = (self.folder / REPORT).read_text("utf-8", "replace")
        except OSError:
            return "none"
        if f"version {version('navalytics-plus')}\n" not in text:
            return "none"
        return "passed" if PASSED in text else "failed"

    @property
    def card(self) -> str:
        """Why the NVIDIA card is or is not used, as the last test found it (ENV-5)."""
        try:
            text = (self.folder / REPORT).read_text("utf-8", "replace")
        except OSError:
            return ""
        found = re.search(r"^NVIDIA graphics card +(.+)$", text, re.MULTILINE)
        return found[1] if found else ""

    def start(self) -> None:
        """Tests a new installation once, without being asked."""
        if self.state == "none" and any(self.plugins.glob("sample-*.npz")):
            self.run()

    def run(self) -> None:
        with self._lock:
            if self._running or self._closing:
                return
            draft = self.folder / f"{REPORT}.new"
            draft.unlink(missing_ok=True)
            self._running = subprocess.Popen(  # noqa: S603
                [*self._worker, "selftest", "--plugins", self.plugins, "--report", draft],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                **QUIET,
            )
        threading.Thread(target=self._wait, args=(draft,), name="selftest", daemon=True).start()
        self._changed()

    def _wait(self, draft: Path) -> None:
        try:
            self._running.wait(timeout=LONGEST_S)
        except subprocess.TimeoutExpired:
            self._running.kill()
            self._running.wait()
        if not self._closing:
            if not draft.is_file():
                draft.write_text(
                    f"Navalytics Plus self-test, version {version('navalytics-plus')}\n"
                    "RESULT: the test stopped before its end\n",
                    "utf-8",
                )
            os.replace(draft, self.folder / REPORT)
        self._running = None
        self._changed()

    def close(self) -> None:
        with self._lock:
            self._closing = True
            if self._running:
                self._running.terminate()

    def save(self, path: Path) -> None:
        """What helps to find a fault: logs, the self-test and how each job ended."""
        with self.store.transaction() as db:
            rows = db.execute(JOBS).fetchall()
            images = db.execute("SELECT name, path FROM image").fetchall()
            images += db.execute("SELECT name, key FROM workflow_item").fetchall()
            watched = db.execute("SELECT plan ->> 'folder' FROM workflow").fetchall()
            images += [(one or "", one or "") for (one,) in watched]
        names = {
            part
            for name, path in images
            for part in (name, path, Path(path).name, Path(path).stem)
            if len(part) > 3  # a shorter one is found in many words
        }
        table = io.StringIO()
        writer = csv.writer(table, lineterminator="\n")
        writer.writerow(rows[0].keys() if rows else ["no jobs"])
        for *shown, error in rows:
            writer.writerow([*shown, _without_names(error or "", names)])
        try:
            with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as file:
                file.writestr("jobs.csv", table.getvalue())
                for log in [*self.folder.glob("app.log*"), self.folder / REPORT]:
                    if log.is_file():
                        words = log.read_text("utf-8", "replace")
                        file.writestr(log.name, _without_names(words, names))
        except OSError as error:
            raise JobProblem("The file could not be written. Choose another folder.") from error
