"""Fetches the files of the language model that lie beside the NVIDIA installer, and checks them.

python installer/get_chat_model.py FOLDER
"""

import hashlib
import json
import shutil
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from itertools import repeat
from pathlib import Path

PIECE = 256 << 20  # one connection alone took more than an hour


def fetch(url: str, path: Path, start: int, size: int) -> None:
    span = {"Range": f"bytes={start}-{min(start + PIECE, size) - 1}"}
    for left in range(4, -1, -1):
        try:
            with urllib.request.urlopen(
                urllib.request.Request(url, headers=span), timeout=60
            ) as answer:
                if answer.status != 206:
                    sys.exit(f"{url} cannot be fetched in pieces")
                with path.open("r+b") as file:
                    file.seek(start)
                    shutil.copyfileobj(answer, file, 1 << 20)
            return
        except OSError:
            if not left:
                raise
            time.sleep(5)


about = json.loads(Path(__file__).with_name("chat.json").read_text("utf-8"))["model"]
folder = Path(sys.argv[1])
folder.mkdir(parents=True, exist_ok=True)
for part in about["files"]:
    path = folder / part["name"]
    with path.open("wb") as file:
        file.truncate(part["bytes"])
    starts = range(0, part["bytes"], PIECE)
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(fetch, repeat(part["url"]), repeat(path), starts, repeat(part["bytes"])))
    with path.open("rb") as file:
        found = hashlib.file_digest(file, "sha256").hexdigest()
    if found != part["sha256"]:
        path.unlink()
        sys.exit(f"{path.name} is not the approved file: {found}")
    print(f"{path} is the approved file")
