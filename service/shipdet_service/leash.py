"""Runs a program that must not outlive the app: python -m shipdet_service.leash PROGRAM ...

The app holds the other end of our input. When the app ends, even by a crash, the input closes,
and the program is stopped. Otherwise the language model would keep the graphics card's memory.
"""

import os
import subprocess
import sys
import threading

from .processes import QUIET


def main() -> None:
    child = subprocess.Popen(sys.argv[1:], stdin=subprocess.DEVNULL, **QUIET)  # noqa: S603

    def wait_for_the_app() -> None:
        while os.read(0, 1):
            pass
        child.kill()

    threading.Thread(target=wait_for_the_app, daemon=True).start()
    os._exit(child.wait())


if __name__ == "__main__":
    main()
