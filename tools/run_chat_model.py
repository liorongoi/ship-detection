"""Fetches a model of chat_models.json and asks it the questions of try_chat_models.py.

python tools/run_chat_model.py FOLDER NAME     on a Mac with an M chip, or on Linux

Without a name it takes what to do from the environment variable RUN, which
.github/workflows/chat-models.yml sets. The answers are added to answers.jsonl in the folder.
"""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import urllib.request
from pathlib import Path

BASE = "https://github.com/ggml-org/llama.cpp/releases/download/b13636/llama-b13636-bin-"
PROGRAMS = {
    "linux": (
        "ubuntu-x64.tar.gz",
        "7937daae920a2a00ad0d313b2e4c1d8f9679453b7a89c507f7c93990293ac9a0",
    ),
    "darwin": (
        "macos-arm64.tar.gz",
        "a594ef242938f86ce41a4bab8c958d1a3256e3db94d207e63050c40370c064b4",
    ),
}
ROOT = Path(__file__).parents[1]


def fetch(url: str, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with urllib.request.urlopen(url) as answer, path.open("wb") as file:
        shutil.copyfileobj(answer, file, 1 << 22)
    return path


place = Path(sys.argv[1] if len(sys.argv) > 1 else "chat-models").resolve()
if len(sys.argv) > 2:
    known = {run["name"]: run for run in json.loads((ROOT / "tools/chat_models.json").read_text())}
    run = known[sys.argv[2]] | {"part": "1/1"}
else:
    run = json.loads(os.environ["RUN"])
if not (place / "llama").exists():
    file, approved = PROGRAMS[sys.platform]
    packed = fetch(BASE + file, place / "llama.tar.gz")
    if hashlib.sha256(packed.read_bytes()).hexdigest() != approved:
        sys.exit("llama.cpp is not the approved file")
    with tarfile.open(packed) as archive:
        archive.extractall(place, filter="data")
    (place / "llama-b13636").rename(place / "llama")
base = f"https://huggingface.co/{run['repository']}/resolve/{run['revision']}"
models = []
for name in run["files"]:
    path = place / Path(name).name
    if not path.exists():
        fetch(f"{base}/{name}", path.with_suffix(".part")).rename(path)
    models.append(path)
if "code" in run:  # the assistant as it was at that commit
    subprocess.run(["git", "fetch", "--depth", "1", "origin", run["code"]], cwd=ROOT, check=True)
    old = ["git", "checkout", run["code"], "--", "service", "contracts"]
    subprocess.run(old, cwd=ROOT, check=True)
command = [
    sys.executable, "-u", "tools/try_chat_models.py", place, models[0], place / "answers.jsonl",
    "--name", run["name"], "--part", run["part"], "--reasoning", run.get("reasoning", "on"),
    "--arguments", run.get("arguments", "--cache-ram 2048"),
    "--request", json.dumps(run.get("request", {})),
]  # fmt: skip
sys.exit(subprocess.run(command, cwd=ROOT, check=False).returncode)
