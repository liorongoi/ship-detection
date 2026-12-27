"""How this program starts others."""

import subprocess
import sys

# No black window for every one of them.
QUIET = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}
