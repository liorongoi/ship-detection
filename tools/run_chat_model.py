"""Fetches one model of chat_models.json and asks it a part of the questions, on a runner of GitHub.

The environment variable RUN holds what to do, as .github/workflows/chat-models.yml makes it.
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

PROGRAM = "https://github.com/ggml-org/llama.cpp/releases/download/b13636/llama-b13636-bin-ubuntu-x64.tar.gz"
PROGRAM_SHA256 = "7937daae920a2a00ad0d313b2e4c1d8f9679453b7a89c507f7c93990293ac9a0"
ROOT = Path(__file__).parents[1]


def fetch(url: str, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with urllib.request.urlopen(url) as answer, path.open("wb") as file:
        shutil.copyfileobj(answer, file, 1 << 22)
    return path


run = json.loads(os.environ["RUN"])
place = Path(sys.argv[1] if len(sys.argv) > 1 else "chat-models").resolve()
packed = fetch(PROGRAM, place / "llama.tar.gz")
if hashlib.sha256(packed.read_bytes()).hexdigest() != PROGRAM_SHA256:
    sys.exit("llama.cpp is not the approved file")
with tarfile.open(packed) as archive:
    archive.extractall(place, filter="data")
(place / "llama-b13636").rename(place / "llama")
base = f"https://huggingface.co/{run['repository']}/resolve/{run['revision']}"
models = [fetch(f"{base}/{name}", place / Path(name).name) for name in run["files"]]
if "code" in run:  # the assistant as it was at that commit
    subprocess.run(["git", "fetch", "--depth", "1", "origin", run["code"]], cwd=ROOT, check=True)
    old = ["git", "checkout", run["code"], "--", "service", "contracts"]
    subprocess.run(old, cwd=ROOT, check=True)
command = [
    sys.executable, "tools/try_chat_models.py", place, models[0], "answers.jsonl",
    "--name", run["name"], "--part", run["part"], "--reasoning", run.get("reasoning", "on"),
    "--arguments", run.get("arguments", "--cache-ram 2048"),
    "--request", json.dumps(run.get("request", {})),
]  # fmt: skip
sys.exit(subprocess.run(command, cwd=ROOT, check=False).returncode)
