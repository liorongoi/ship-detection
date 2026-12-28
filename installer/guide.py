"""Copies the guides for the start menu, with the word of the algorithm that comes first.

    python -I installer/guide.py GUIDE PLUGINS TARGET

The app itself puts in the word of the algorithm in use, whichever it is.
"""

import shutil
import sys
from pathlib import Path

from visint_contracts.plugin import find_plugins, named
from visint_service.plugins import usual

guide, plugins, target = (Path(one) for one in sys.argv[1:4])
installed, _ = find_plugins(plugins)
shutil.copytree(guide, target)
for page in target.rglob("*.html"):
    text = page.read_text("utf-8")
    page.write_text(named(text, installed[usual(installed)].noun), "utf-8", newline="\n")
