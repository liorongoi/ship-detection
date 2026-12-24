"""Stops a build whose models or area package are not the approved ones (SEC-4, SEC-8).

    python installer/check.py MODELS AREA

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


parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("models", type=Path)
parser.add_argument("area", type=Path)
parser.add_argument("--renew", action="store_true")
args = parser.parse_args()

area = {
    path.relative_to(args.area).as_posix(): fingerprint(path)
    for path in sorted(args.area.rglob("*"))
    if path.is_file()
}
if args.renew:
    KNOWN.write_text(json.dumps(area, indent=1) + "\n", "utf-8")
known = json.loads(KNOWN.read_text("utf-8"))
wrong = [name for name in sorted(known.keys() | area.keys()) if known.get(name) != area.get(name)]

approved = {file.name: file.sha256 for about in DESCRIPTIONS for file in about.weights}
approved |= {file.name: file.sha256 for file in (*FAST_WEIGHTS.values(), *WEIGHTS.values())}
for name in sorted(approved.keys() | {path.name for path in args.models.glob("skylight-*")}):
    path = args.models / name
    if not path.is_file() or fingerprint(path) != approved.get(name):
        wrong.append(name)
if wrong:
    sys.exit("Missing, unknown or changed: " + ", ".join(wrong))
print(
    f"{len(approved)} model files and {len(area)} files of the area package are the approved ones"
)
