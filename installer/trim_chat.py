"""Keeps what the chat assistant needs of the llama.cpp package, and checks that nothing is missing.

python -I installer/trim_chat.py C:/.../app/chat/llama
"""

import mmap
import re
import subprocess
import sys
from pathlib import Path

folder = Path(sys.argv[1])
torch = Path(sys.prefix) / "Lib" / "site-packages" / "torch" / "lib"

for path in folder.iterdir():
    # The package holds one program for each purpose. Only the server and its libraries are used.
    # ggml-rpc would let it use the cards of other computers, which this app must never do.
    if (path.suffix == ".exe" and path.name != "llama-server.exe") or path.stem == "ggml-rpc":
        path.unlink()

# Without a driver the program leaves the library for NVIDIA cards out without a word, so a missing
# file would only show at the operator's. The build computer has no driver, so names are compared.
with (folder / "ggml-cuda.dll").open("rb") as file:
    with mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as content:
        needed = {
            name.decode() for name in re.findall(rb"(?<![\w-])((?:cu|nv)\w+\.dll)\0", content)
        }
missing = [
    name
    for name in needed - {"nvcuda.dll"}
    if not any((p / name).is_file() for p in (folder, torch))
]
if missing or not any(name.startswith("cublas") for name in needed):
    sys.exit(f"The assistant needs {sorted(needed)}, and these are not there: {missing}")
print(f"PyTorch brings what the assistant needs: {sorted(needed)}")
subprocess.run([folder / "llama-server.exe", "--version"], check=True)
