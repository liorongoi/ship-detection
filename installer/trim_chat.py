"""Keeps what the chat assistant needs of the llama.cpp package, and proves that it can load.

python -I installer/trim_chat.py C:/.../app/chat/llama
"""

import ctypes
import os
import subprocess
import sys
from pathlib import Path

folder = Path(sys.argv[1])
torch = Path(sys.prefix) / "Lib" / "site-packages" / "torch" / "lib"
os.environ["PATH"] = os.pathsep.join([str(folder), str(torch), os.environ["PATH"]])

for path in folder.iterdir():
    # The package holds one program for each purpose. Only the server and its libraries are used.
    # ggml-rpc would let it use the cards of other computers, which this app must never do.
    if (path.suffix == ".exe" and path.name != "llama-server.exe") or path.stem == "ggml-rpc":
        path.unlink()

# On a computer without a card the program leaves the library for NVIDIA cards out without a word,
# so a missing file would only show at the operator's. Loading it here needs every file.
ctypes.WinDLL(str(folder / "ggml-cuda.dll"), winmode=0)  # 0: also looks in PATH, as the app does
subprocess.run([folder / "llama-server.exe", "--version"], check=True)
