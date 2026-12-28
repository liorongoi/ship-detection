"""Downloads the published models and turns them into the files the app uses.

    python tools/get_models.py [FOLDER]

Needs the internet, about 7 GB of free disk space for a while, and leaves 2.4 GB.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import subprocess
import sys
import urllib.request
from pathlib import Path

MODELS = Path(__file__).parents[1] / "plugins" / "ships" / "models"
CONVERT = Path(__file__).with_name("convert_model.py")
HOST = "https://storage.googleapis.com/ai2-rslearn-projects-data/"
# Published checkpoint, its MD5 as the host states it, and the file it becomes.
CHECKPOINTS = (
    (
        "projects/20261103_static_labels/"
        "data_20261103c3_model_20261107_satlaspretrain_unfreeze4_13_1hist_randhist/best.ckpt",
        "kT+WC3umOG1t+d9mHMixEg==",
        "skylight-s1.safetensors",
    ),
    (
        "projects/sentinel2_vessels/data_20250213_02_all_bands/best.ckpt",
        "Wa4FXPhhGbr96wm9N+lQsA==",
        "skylight-s2.safetensors",
    ),
    (
        "landsat_vessels/detector/best.ckpt",
        "jkQm0nKv+ZSp+vstevdh9Q==",
        "skylight-landsat.safetensors",
    ),
    (
        "projects/rslearn-landsat-recheck/phase123_20240919_01_copy/best.ckpt",
        "wAHg1nKW2ivVgY+BznVLIQ==",
        "skylight-landsat-check.safetensors",
    ),
    # The host states no MD5 for these two. It was taken from our own download.
    (
        "projects/2026_09_17_vessel_attribute_l1/sentinel1_l1/best.ckpt",
        "4Ni3Zg1A/L0NePtaSkqbJQ==",
        "skylight-s1-describe.safetensors",
    ),
    (
        "projects/2026_09_17_vessel_attribute_l1_01/sentinel2_l1/best.ckpt",
        "52U6Yy3VU6JktgBV0NmGIA==",
        "skylight-s2-describe.safetensors",
    ),
)


def download(address: str, md5: str, target: Path) -> None:
    seen = hashlib.md5(usedforsecurity=False)
    with urllib.request.urlopen(HOST + address, timeout=120) as source, target.open("wb") as file:
        while part := source.read(1 << 20):
            seen.update(part)
            file.write(part)
    if base64.b64encode(seen.digest()).decode() != md5:
        target.unlink()
        raise SystemExit(f"{address} is not the published file.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("folder", type=Path, nargs="?", default=MODELS)
    folder = parser.parse_args().folder
    folder.mkdir(parents=True, exist_ok=True)
    for address, md5, name in CHECKPOINTS:
        if (folder / name).is_file():
            continue
        checkpoint = folder / "checkpoint.tmp"
        print(f"Downloading for {name}", flush=True)
        download(address, md5, checkpoint)
        command = [sys.executable, str(CONVERT), checkpoint, folder / name]
        if "-check" in name:
            command += ["--kind", "classifier"]
        if "-describe" in name:
            command += ["--kind", "describer"]
        subprocess.run(command, check=True)
        checkpoint.unlink()
    make_fast = Path(__file__).with_name("make_fast_models.py")
    subprocess.run([sys.executable, make_fast, folder], check=True)


if __name__ == "__main__":
    main()
