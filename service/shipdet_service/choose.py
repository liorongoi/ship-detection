"""The system's own window for choosing files. A web page never learns where a file is."""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import date

from .processes import QUIET

ENDINGS = "*.zip *.tar *.tar.gz *.tgz"


def choose(kind: str) -> list[str]:
    done = subprocess.run(  # noqa: S603
        [sys.executable, "-I", "-m", __name__, kind],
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

    window = tkinter.Tk()
    window.withdraw()
    window.attributes("-topmost", True)  # otherwise it opens behind the browser
    if sys.argv[1] == "files":
        types = [("Satellite products", ENDINGS), ("All files", "*.*")]
        chosen = filedialog.askopenfilenames(parent=window, title="Add images", filetypes=types)
    elif sys.argv[1] == "orthophoto":
        types = [("GeoTIFF or MBTiles", "*.tif *.tiff *.mbtiles"), ("All files", "*.*")]
        chosen = filedialog.askopenfilenames(
            parent=window, title="Add an orthophoto", filetypes=types
        )
    elif sys.argv[1] == "area":
        types = [("Areas", "*.shp *.gpkg *.geojson *.json *.kml"), ("All files", "*.*")]
        path = filedialog.askopenfilename(parent=window, title="Load an area", filetypes=types)
        chosen = [path] if path else []
    elif sys.argv[1] == "ais":
        types = [("AIS files", "*.csv *.txt *.shp *.gpkg *.geojson *.json"), ("All files", "*.*")]
        path = filedialog.askopenfilename(parent=window, title="Add AIS", filetypes=types)
        chosen = [path] if path else []
    elif sys.argv[1] in ("backup", "new_backup"):
        types = [("Ship Finder backup", "*.shipbackup")]
        if sys.argv[1] == "backup":
            path = filedialog.askopenfilename(parent=window, title="Restore", filetypes=types)
        else:
            path = filedialog.asksaveasfilename(
                parent=window,
                title="Save a backup",
                filetypes=types,
                defaultextension=".shipbackup",
                initialfile=f"{date.today()}.shipbackup",
            )
        chosen = [path] if path else []
    elif sys.argv[1] == "new_log":
        path = filedialog.asksaveasfilename(
            parent=window,
            title="Save a file for support",
            filetypes=[("Zip file", "*.zip")],
            defaultextension=".zip",
            initialfile=f"Ship Finder log {date.today()}.zip",
        )
        chosen = [path] if path else []
    else:
        folder = filedialog.askdirectory(
            parent=window, title="Choose a product folder, or a folder with several", mustexist=True
        )
        chosen = [folder] if folder else []
    print(json.dumps(list(chosen)))


if __name__ == "__main__":
    main()
