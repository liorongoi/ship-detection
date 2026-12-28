"""Tests of the ship plug-in. Its code is imported as the app does it: from its own folder."""

import sys
from pathlib import Path

FOLDER = Path(__file__).parents[2] / "plugins" / "ships"
sys.path.insert(0, str(FOLDER))
