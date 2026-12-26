"""Fetches the files of the language model that lie beside the NVIDIA installer, and checks them.

python installer/get_chat_model.py FOLDER
"""

import hashlib
import json
import shutil
import sys
import urllib.request
from pathlib import Path

about = json.loads(Path(__file__).with_name("chat.json").read_text("utf-8"))["model"]
folder = Path(sys.argv[1])
folder.mkdir(parents=True, exist_ok=True)
for part in about["files"]:
    path = folder / part["name"]
    with urllib.request.urlopen(part["url"]) as answer, path.open("wb") as file:
        shutil.copyfileobj(answer, file, 1 << 22)
    with path.open("rb") as file:
        found = hashlib.file_digest(file, "sha256").hexdigest()
    if found != part["sha256"]:
        path.unlink()
        sys.exit(f"{path.name} is not the approved file: {found}")
    print(f"{path} is the approved file")
