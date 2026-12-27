"""Makes a PDF of a page, with the Edge or Chrome that is on the computer.

Windows brings Edge along, so nothing has to be installed, and it writes Hebrew correctly. It runs
without a window, with an empty profile of its own, and cannot contact anything outside.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from .processes import QUIET

if sys.platform == "win32":
    import winreg

log = logging.getLogger(__name__)

SECONDS = 120
SECONDS_AFTER = 20  # Edge can hand the work to a second process and end before it is done
PLACES = (
    ("msedge.exe", r"Microsoft\Edge\Application"),
    ("chrome.exe", r"Google\Chrome\Application"),
)


def browsers() -> list[Path]:
    """Edge and Chrome, as far as they are installed."""
    if sys.platform != "win32":
        names = ("microsoft-edge", "google-chrome", "chromium")
        return [Path(path) for name in names if (path := shutil.which(name))]
    found = []
    for name, folder in PLACES:
        places = [_registered(name)]
        for base in ("PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA"):
            if os.environ.get(base):
                places.append(Path(os.environ[base]) / folder / name)
        found += [place for place in places if place and place.is_file()][:1]
    return found


def _registered(name: str) -> Path | None:
    if sys.platform == "win32":
        key = rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{name}"
        for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            try:
                return Path(winreg.QueryValue(root, key).strip('"'))
            except OSError:
                continue
    return None


def make(page: Path) -> bytes | None:
    """The page as a PDF. None if no browser could make it, or none is allowed to."""
    for browser in browsers():
        # A browser that is still ending can hold a file of its profile for a moment.
        with tempfile.TemporaryDirectory(
            prefix="visint-baseline", ignore_cleanup_errors=True
        ) as own:
            target = Path(own) / "page.pdf"
            try:
                done = subprocess.run(  # noqa: S603
                    [
                        browser,
                        "--headless",
                        "--disable-gpu",
                        "--no-first-run",
                        "--disable-extensions",
                        "--disable-background-networking",
                        "--no-proxy-server",
                        "--host-resolver-rules=MAP * ~NOTFOUND",
                        f"--user-data-dir={Path(own) / 'profile'}",
                        "--no-pdf-header-footer",
                        f"--print-to-pdf={target}",
                        page.resolve().as_uri(),
                    ],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=SECONDS,
                    check=False,
                    **QUIET,
                )
                if made := _finished(target, SECONDS_AFTER if done.returncode == 0 else 0):
                    return made
                log.warning("%s made no PDF and ended with %s", browser.name, done.returncode)
            except (OSError, subprocess.TimeoutExpired) as error:
                log.warning("%s made no PDF: %s", browser.name, error)
    return None


def _finished(target: Path, seconds: float) -> bytes | None:
    end = time.monotonic() + seconds
    while True:
        try:
            made = target.read_bytes()
        except OSError:  # not there yet, or still being written
            made = b""
        if made.startswith(b"%PDF-") and made.rstrip().endswith(b"%%EOF"):
            return made
        if time.monotonic() > end:
            return None
        time.sleep(0.2)
