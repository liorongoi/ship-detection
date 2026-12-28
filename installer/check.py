"""Stops a build whose plug-ins do not fit together or whose area package is not the approved one.

    python installer/check.py PLUGINS [AREA]

After a wanted change of the area package, look at it on the map, then renew its fingerprints:

    python installer/check.py PLUGINS AREA --renew
"""

import argparse
import hashlib
import json
import sys
from pathlib import Path

import rasterio
from visint_contracts.plugin import Command, Model, Plugin, find_plugins

KNOWN = Path(__file__).with_name("area.json")


def fingerprint(path: Path) -> str:
    """Of the pixels, for land, because each GDAL packs the same pixels in its own way."""
    if path.suffix != ".tif":
        return hashlib.sha256(path.read_bytes()).hexdigest()
    with rasterio.open(path, driver="GTiff") as file:
        place = f"{file.crs} {[round(v, 9) for v in file.transform[:6]]} {file.shape}"
        return hashlib.sha256(place.encode() + file.read(1).tobytes()).hexdigest()


def differences(found: dict[str, str], known: dict[str, str]) -> list[str]:
    """What is missing, unknown or changed."""
    return [name for name in sorted(known.keys() | found) if known.get(name) != found.get(name)]


def faults(folder: Path, plugin: Plugin) -> list[str]:
    """Files of a plug-in that are missing, and models that are not those it was made with."""
    wrong = []
    for name, sum256 in plugin.files.items():
        file = folder / plugin.name / name
        if not file.is_file():
            wrong.append(f"{plugin.name}/{name} is missing.")
        elif fingerprint(file) != sum256:
            wrong.append(f"{plugin.name}/{name} is not the file that plugin.json names.")
    for detector in plugin.detectors:
        if isinstance(detector.run, Command):
            continue  # what a command needs, only its author knows; the self-test tries it
        file = folder / plugin.name / detector.run.file
        if not file.is_file():
            wrong.append(f"{plugin.name}/{file.name} is missing.")
        elif isinstance(detector.run, Model) and fingerprint(file) != detector.run.sha256:
            wrong.append(f"{plugin.name}/{file.name} is not the file that plugin.json names.")
    return wrong


def area(folder: Path) -> dict[str, str]:
    files = (path for path in sorted(folder.rglob("*")) if path.is_file())
    return {path.relative_to(folder).as_posix(): fingerprint(path) for path in files}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plugins", type=Path)
    parser.add_argument("area", type=Path, nargs="?")
    parser.add_argument("--renew", action="store_true")
    args = parser.parse_args()

    found, wrong = find_plugins(args.plugins)
    if not found and not wrong:
        wrong = ["There is no plug-in."]
    wrong += [fault for plugin in found.values() for fault in faults(args.plugins, plugin)]
    said = f"{len(found)} plug-ins are complete"
    if args.area:
        files = area(args.area)
        if args.renew:
            KNOWN.write_text(json.dumps(files, indent=1) + "\n", "utf-8")
        if changed := differences(files, json.loads(KNOWN.read_text("utf-8"))):
            wrong.append("Missing, unknown or changed: " + ", ".join(changed))
        said += f", and all {len(files)} files of the area are the approved ones"
    if wrong:
        sys.exit("\n".join(wrong))
    print(said)


if __name__ == "__main__":
    main()
