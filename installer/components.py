"""Lists every library in an installed copy, with its version and licence (SEC-8).

python -I installer/components.py C:/.../app/components.txt
"""

import json
import sys
from importlib.metadata import distributions
from pathlib import Path

IN_THE_PAGE = ("react", "react-dom", "maplibre-gl")


def licence(about) -> str:
    named = about.get("License-Expression") or ""
    if not named:
        kinds = [c for c in about.get_all("Classifier") or [] if c.startswith("License ::")]
        named = ", ".join(c.rsplit(" :: ", 1)[-1] for c in kinds)
    text = named or (about.get("License") or "").strip()
    return text.splitlines()[0][:100] if text else "see the licence file of the library"


lines = {
    f"{one.metadata['Name']}  {one.version}  {licence(one.metadata)}" for one in distributions()
}
note = (
    "The page also holds " + ", ".join(IN_THE_PAGE) + ", under the MIT and BSD-3-Clause licences."
)
place = Path(sys.argv[1])
if (place.parent / "chat").is_dir():
    about = json.loads(Path(__file__).with_name("chat.json").read_text("utf-8"))
    release = about["program"]["url"].split("/")[-2]
    lines |= {
        f"llama.cpp  {release}  {about['program']['licence']}",
        f"{about['model']['name']}  {about['model']['licence']}",
    }
if (place.parent / "server").is_dir():  # the Linux version, see installer/linux/native.sh
    lines |= {
        "libexpat  2  MIT",
        "libstdc++, libgcc, libgomp  16  GPL-3.0 with the GCC Runtime Library Exception",
    }
place.write_text(
    "\n".join(["Libraries in this copy: name, version, licence", "", *sorted(lines, key=str.lower)])
    + f"\n\n{note}\n",
    "utf-8",
)
