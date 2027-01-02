"""The system's own window for choosing files. A web page never learns where a file is."""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import date

from visint_contracts.api import Language

from .language import told
from .processes import QUIET

ENDINGS = "*.zip *.tar *.tar.gz *.tgz"


def choose(kind: str, language: Language = "en") -> list[str]:
    done = subprocess.run(  # noqa: S603
        [sys.executable, "-I", "-m", __name__, kind, language],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        encoding="utf-8",
        check=False,
        **QUIET,
    )
    return json.loads(done.stdout) if done.returncode == 0 and done.stdout else []


def main() -> None:
    import tkinter
    from tkinter import filedialog

    def say(text: str) -> str:
        return told(text, "he" if sys.argv[2:] == ["he"] else "en")

    window = tkinter.Tk()
    window.withdraw()
    window.attributes("-topmost", True)  # otherwise it opens behind the browser
    if sys.argv[1] == "files":
        types = [(say("Satellite products"), ENDINGS), (say("All files"), "*.*")]
        chosen = filedialog.askopenfilenames(
            parent=window, title=say("Add images"), filetypes=types
        )
    elif sys.argv[1] == "orthophoto":
        types = [(say("GeoTIFF or MBTiles"), "*.tif *.tiff *.mbtiles"), (say("All files"), "*.*")]
        chosen = filedialog.askopenfilenames(
            parent=window, title=say("Add an orthophoto"), filetypes=types
        )
    elif sys.argv[1] == "area":
        types = [(say("Areas"), "*.shp *.gpkg *.geojson *.json *.kml"), (say("All files"), "*.*")]
        path = filedialog.askopenfilename(parent=window, title=say("Load an area"), filetypes=types)
        chosen = [path] if path else []
    elif sys.argv[1] == "ais":
        types = [
            (say("AIS files"), "*.csv *.txt *.shp *.gpkg *.geojson *.json"),
            (say("All files"), "*.*"),
        ]
        path = filedialog.askopenfilename(parent=window, title=say("Add AIS"), filetypes=types)
        chosen = [path] if path else []
    elif sys.argv[1] in ("backup", "new_backup"):
        types = [(say("Navalytics Plus backup"), ("*.plusbackup", "*.shipbackup"))]
        if sys.argv[1] == "backup":
            path = filedialog.askopenfilename(parent=window, title=say("Restore"), filetypes=types)
        else:
            path = filedialog.asksaveasfilename(
                parent=window,
                title=say("Save a backup"),
                filetypes=types,
                defaultextension=".plusbackup",
                initialfile=f"{date.today()}.plusbackup",
            )
        chosen = [path] if path else []
    elif sys.argv[1] == "new_log":
        path = filedialog.asksaveasfilename(
            parent=window,
            title=say("Save a file for support"),
            filetypes=[(say("Zip file"), "*.zip")],
            defaultextension=".zip",
            initialfile=f"Navalytics Plus log {date.today()}.zip",
        )
        chosen = [path] if path else []
    elif sys.argv[1] == "new_pdf":
        path = filedialog.asksaveasfilename(
            parent=window,
            title=say("Save the report as a PDF"),
            filetypes=[(say("PDF file"), "*.pdf")],
            defaultextension=".pdf",
            initialfile=f"{say('Area report')} {date.today()}.pdf",
        )
        chosen = [path] if path else []
    else:
        folder = filedialog.askdirectory(
            parent=window,
            title=say(
                "Choose the folder with the height files"
                if sys.argv[1] == "heights"
                else "Choose a product folder, or a folder with several"
            ),
            mustexist=True,
        )
        chosen = [folder] if folder else []
    print(json.dumps(list(chosen)))


if __name__ == "__main__":
    main()
