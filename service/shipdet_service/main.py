"""Starts the local service on this computer only."""

from __future__ import annotations

import argparse
import os
import socket
from pathlib import Path

import uvicorn

from .app import create_app
from .security import new_secret


def main() -> None:
    parser = argparse.ArgumentParser(prog="shipdet-service", description=__doc__)
    default = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "ShipDetection"
    parser.add_argument("--folder", type=Path, default=default, help="where the library is kept")
    parser.add_argument("--port", type=int, default=0, help="0 picks a free one")
    args = parser.parse_args()
    args.folder.mkdir(parents=True, exist_ok=True)
    # Bound here and handed over, so that no other program can take the port in between.
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", args.port))
        port = listener.getsockname()[1]
        secret = new_secret()
        print(f"http://127.0.0.1:{port} session {secret}", flush=True)
        app = create_app(args.folder, secret, port)
        uvicorn.Server(uvicorn.Config(app, log_level="warning")).run(sockets=[listener])


if __name__ == "__main__":
    main()
