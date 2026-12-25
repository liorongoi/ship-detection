"""Fetches the language model that lies beside the NVIDIA installer, and checks it.

python installer/get_chat_model.py FOLDER
"""

import hashlib
import json
import shutil
import sys
import urllib.request
from pathlib import Path

about = json.loads(Path(__file__).with_name("chat.json").read_text("utf-8"))["model"]
path = Path(sys.argv[1]) / about["name"]
path.parent.mkdir(parents=True, exist_ok=True)
with urllib.request.urlopen(about["url"]) as answer, path.open("wb") as file:
    shutil.copyfileobj(answer, file, 1 << 22)
with path.open("rb") as file:
    found = hashlib.file_digest(file, "sha256").hexdigest()
if found != about["sha256"]:
    path.unlink()
    sys.exit(f"{path.name} is not the approved file: {found}")
print(f"{path} is the approved file")
