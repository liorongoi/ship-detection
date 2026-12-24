"""Stops a build whose models or area package are not the approved ones (SEC-4, SEC-8).

    python installer/check.py MODELS [AREA]

After a wanted change of the area package, look at it on the map, then renew its fingerprints:

    python installer/check.py MODELS AREA --renew
"""

import argparse
import hashlib
import json
import sys
from pathlib import Path

import rasterio
from shipdet_worker.attributes import WEIGHTS
from shipdet_worker.descriptions import DESCRIPTIONS, FAST_WEIGHTS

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


def models(folder: Path) -> dict[str, str]:
    return {path.name: fingerprint(path) for path in folder.glob("skylight-*")}


def area(folder: Path) -> dict[str, str]:
    files = (path for path in sorted(folder.rglob("*")) if path.is_file())
    return {path.relative_to(folder).as_posix(): fingerprint(path) for path in files}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("models", type=Path)
    parser.add_argument("area", type=Path, nargs="?")
    parser.add_argument("--renew", action="store_true")
    args = parser.parse_args()

    files = [file for about in DESCRIPTIONS for file in about.weights]
    files += [*FAST_WEIGHTS.values(), *WEIGHTS.values()]
    wrong = differences(models(args.models), {file.name: file.sha256 for file in files})
    count = len(files)
    if args.area:
        found = area(args.area)
        if args.renew:
            KNOWN.write_text(json.dumps(found, indent=1) + "\n", "utf-8")
        wrong += differences(found, json.loads(KNOWN.read_text("utf-8")))
        count += len(found)
    if wrong:
        sys.exit("Missing, unknown or changed: " + ", ".join(wrong))
    print(f"All {count} files are the approved ones")


if __name__ == "__main__":
    main()
