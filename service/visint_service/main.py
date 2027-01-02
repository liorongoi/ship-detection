"""Starts the app on this computer only, and opens it in the browser."""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import socket
import sys
import time
import urllib.error
import urllib.request
import webbrowser
from logging.handlers import RotatingFileHandler
from pathlib import Path
from types import FrameType
from typing import IO

import uvicorn

from .app import Service
from .host import Host
from .security import HEADER, new_secret, page_address

if sys.platform == "win32":
    import msvcrt
else:
    import fcntl

SESSION = "session.json"
# Beside the program, and never in a library: a plug-in runs code (SEC-4).
PLUGINS = Path(__file__).parents[2] / "plugins"
START_SECONDS = 60


def _claim(folder: Path) -> IO[bytes] | None:
    """Makes this the only app with this library until the file is closed. None if one has it."""
    file = (folder / "app.lock").open("ab")
    try:
        if sys.platform == "win32":
            file.seek(0)
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        file.close()
        return None
    return file


def _claim_or_find(folder: Path) -> IO[bytes] | str:
    """The claim, or the address of the app that has it, which may still be starting."""
    end = time.monotonic() + START_SECONDS
    while True:
        if claim := _claim(folder):
            return claim
        if address := _running(folder):
            return address
        if time.monotonic() > end:
            sys.exit("The app is already open but does not answer. Restart the computer.")
        time.sleep(0.5)


def _session_file(folder: Path) -> Path:
    """Beside the library, or in Windows always in the user's own profile.

    Windows does not follow the file mode, and others may read a library on a shared disk.
    """
    if sys.platform != "win32":
        return folder / SESSION
    place = Path(os.environ["LOCALAPPDATA"]) / "NavalyticsPlus" / "sessions"
    place.mkdir(parents=True, exist_ok=True)
    return place / f"{hashlib.sha256(str(folder).lower().encode()).hexdigest()[:32]}.json"


def _running(folder: Path) -> str | None:
    """The address of an app that already uses this library, if it answers."""
    try:
        session = json.loads(_session_file(folder).read_text("utf-8"))
        base = f"http://127.0.0.1:{int(session['port'])}"
        request = urllib.request.Request(  # noqa: S310
            f"{base}/api/status", headers={HEADER: session["secret"]}
        )
        # No proxy: this must never leave the computer.
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(request, timeout=5):
            return page_address(base, session["secret"])
    except (OSError, ValueError, KeyError, urllib.error.URLError):
        return None


def _share_session(folder: Path, port: int, secret: str) -> None:
    """Lets a second click on the icon find this app. Only this user can read the file."""
    path = _session_file(folder)
    path.unlink(missing_ok=True)
    handle = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(handle, "w", encoding="utf-8") as file:
        json.dump({"port": port, "secret": secret}, file)


class _Server(uvicorn.Server):
    """Tells open pages to let go, so that closing does not wait for them."""

    def finish(self) -> None:
        self.config.app.state.ending = True
        self.should_exit = True

    def handle_exit(self, sig: int, frame: FrameType | None) -> None:
        self.config.app.state.ending = True
        super().handle_exit(sig, frame)


def _keep_log(folder: Path) -> None:
    """Writes errors to a file of limited size (REL-3)."""
    file = RotatingFileHandler(
        folder / "app.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8"
    )
    logging.basicConfig(
        handlers=[file], level=logging.WARNING, format="%(asctime)s %(name)s %(message)s"
    )
    if sys.stdout is None:  # started by the icon, without a console
        sys.stdout = sys.stderr = open(os.devnull, "w")


def main() -> None:
    parser = argparse.ArgumentParser(prog="visint-service", description=__doc__)
    default = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "NavalyticsPlus"
    beside = Path(__file__).parent / "interface"
    parser.add_argument("--folder", type=Path, default=default, help="where the libraries are kept")
    parser.add_argument(
        "--plugins", type=Path, default=PLUGINS, help="the algorithms that came with the app"
    )
    parser.add_argument("--area", type=Path, help="default: `area` in that folder")
    parser.add_argument("--interface", type=Path, default=beside, help="the built web page")
    parser.add_argument("--chat", type=Path, help="folder of the language model, if installed")
    parser.add_argument(
        "--chat-on-processor", action="store_true", help="for tests: answers take minutes"
    )
    parser.add_argument("--port", type=int, default=0, help="0 picks a free one")
    parser.add_argument("--air-gapped", action="store_true", help="never offer internet functions")
    parser.add_argument("--no-browser", action="store_true", help="only print the address")
    args = parser.parse_args()
    folder = args.folder.resolve()
    folder.mkdir(parents=True, exist_ok=True)
    _keep_log(folder)

    claim = _claim_or_find(folder)
    if isinstance(claim, str):
        print(claim, flush=True)
        if not args.no_browser:
            webbrowser.open(claim)
        return

    # Bound here and handed over, so that no other program can take the port in between.
    with claim, socket.socket() as listener:
        if sys.platform == "win32":  # else another program could take a share of the port
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        listener.bind(("127.0.0.1", args.port))
        listener.listen(64)
        port = listener.getsockname()[1]
        secret = new_secret()
        plugins = args.plugins.resolve()
        address = page_address(f"http://127.0.0.1:{port}", secret)

        def make(library: Path, algorithm: str) -> Service:
            service = Service(
                library,
                plugins,
                args.area or folder / "area",
                may_go_online=not args.air_gapped,
                chat=args.chat,
                chat_on_processor=args.chat_on_processor,
                algorithm=algorithm,
                catalog=folder / "catalog",
            )
            if not args.no_browser:  # brings the operator back to the results of a workflow
                service.workflows.open_page = lambda: webbrowser.open(address)
            return service

        app = Host(folder, plugins, make, secret, port, args.interface)
        _share_session(folder, port, secret)
        print(address, flush=True)
        if not args.no_browser:
            webbrowser.open(address)  # the listener already queues the request
        config = uvicorn.Config(app, log_config=None, timeout_graceful_shutdown=3)
        server = _Server(config)
        app.on_close(server.finish)
        try:
            server.run(sockets=[listener])
        finally:
            _session_file(folder).unlink(missing_ok=True)


if __name__ == "__main__":
    main()
