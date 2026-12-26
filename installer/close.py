"""Closes the app before an update. Run by the installer, with the Python of the version before.

    python -I close.py APP_FOLDER look      ends with 3 if the app is open
    python -I close.py APP_FOLDER close     ends with 0 once it is closed

The app has no window, so Windows cannot ask it to close. It is asked as its own page does, which
pauses a running job. Whatever is left after that is ended.
"""

import json
import os
import sys
import time
import urllib.request
from pathlib import Path

import psutil

OPEN = 3
SECONDS_TO_CLOSE = 45  # a job has 8 of them to save its progress
folder = Path(sys.argv[1]).resolve()


def running() -> list[psutil.Process]:
    """Everything that was started from the app's folder, but this."""
    found = []
    for process in psutil.process_iter():
        try:
            if process.pid != os.getpid() and Path(process.exe()).is_relative_to(folder):
                found.append(process)
        except (psutil.Error, OSError):  # it ended, or belongs to Windows
            continue
    return found


def ask() -> bool:
    """The app writes down how to reach it, where only this user can read it."""
    heard = False
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for file in (Path(os.environ["LOCALAPPDATA"]) / "ShipDetection" / "sessions").glob("*.json"):
        try:
            session = json.loads(file.read_text("utf-8"))
            request = urllib.request.Request(
                f"http://127.0.0.1:{int(session['port'])}/api/close",
                headers={"x-shipdet-session": session["secret"]},
                method="POST",
            )
            opener.open(request, timeout=10).close()
            heard = True
        except (OSError, ValueError, KeyError, TypeError):  # left behind by an app that crashed
            continue
    return heard


if sys.argv[2] == "look":
    sys.exit(OPEN if running() else 0)
end = time.monotonic() + (SECONDS_TO_CLOSE if ask() else 0)
while (left := running()) and time.monotonic() < end:
    time.sleep(0.5)
for process in left:
    try:
        process.kill()
    except psutil.Error:
        continue
psutil.wait_procs(left, timeout=10)
sys.exit(1 if running() else 0)
