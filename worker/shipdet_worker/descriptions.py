"""What each detector in this release is. Kept apart from the detectors themselves, so
that the service can read it without loading PyTorch.
"""

from __future__ import annotations

from shipdet_contracts.detector import (
    Confidence,
    DetectorDescription,
    EarlierImage,
    Satellite,
    WeightsFile,
)

APACHE = "Apache-2.0"
SKYLIGHT = "https://github.com/allenai/rslearn_projects"

SENTINEL_1 = DetectorDescription(
    name="skylight-s1",
    version="20261107",
    satellites=(Satellite.SENTINEL_1,),
    products=("IW_GRDH",),
    bands=("VV", "VH"),
    pixel_size_m=10,
    tile_size=512,
    overlap=64,
    score_cutoff=0.7,
    smallest_ship_m=25,
    confidence=Confidence(0.726, -1.321),
    confidence_alone=Confidence(0.603, -1.321),
    weights=(
        WeightsFile(
            "skylight-s1.safetensors",
            "c6b73ac4e867e5431f27d1a490244f46ec38da2be2cd1a16022d93f2e3793900",
        ),
    ),
    licence=APACHE,
    source=SKYLIGHT,
    # Trained on images 30 to 90 days older, and used by its makers with 30 to 60.
    earlier_image=EarlierImage(
        ideal_age_days=60, oldest_days=90, newest_days=30, same_orbit_direction=True
    ),
)
SENTINEL_2 = DetectorDescription(
    name="skylight-s2",
    version="20250213",
    satellites=(Satellite.SENTINEL_2,),
    products=("MSIL1C",),
    bands=("B04", "B03", "B02", "B05", "B06", "B07", "B08", "B11", "B12"),
    pixel_size_m=10,
    tile_size=512,
    overlap=64,
    score_cutoff=0.8,
    smallest_ship_m=15,
    confidence=Confidence(1.181, -3.329),
    weights=(
        WeightsFile(
            "skylight-s2.safetensors",
            "3928406819f9360e7984d737b9d929d83427814c5983d70d2015b0793c113dd1",
        ),
    ),
    licence=APACHE,
    source=SKYLIGHT,
)
LANDSAT = DetectorDescription(
    name="skylight-landsat",
    version="20240924",
    satellites=(Satellite.LANDSAT_8, Satellite.LANDSAT_9),
    products=("L1TP", "L1GT", "L1GS"),
    bands=("B2", "B3", "B4", "B5", "B6", "B7", "B8"),
    pixel_size_m=15,
    tile_size=512,
    overlap=64,
    score_cutoff=0.7,
    smallest_ship_m=30,
    confidence=Confidence(0.76, -1.621),
    weights=(
        WeightsFile(
            "skylight-landsat.safetensors",
            "9f295258c97785e7e0acc36320cfdba894d3d4ff6ec1a943c34d59bcce29abc1",
        ),
        WeightsFile(
            "skylight-landsat-check.safetensors",
            "a1380a4072483f7d4a63784c3ea5be78e6fea5b163756e1424a061af7cd007d7",
        ),
    ),
    licence=APACHE,
    source=SKYLIGHT,
)
DESCRIPTIONS = (SENTINEL_1, SENTINEL_2, LANDSAT)

# The weights above in OpenVINO's form, made by tools/make_fast_models.py. They belong
# to the network descriptions in the folder `networks`.
FAST_WEIGHTS = {
    "skylight-s1": WeightsFile(
        "skylight-s1-cpu.bin", "1641fd14f40d9d1e72c1883e0311f87ca3edfa731a45dfc9423eacb6c441bffd"
    ),
    "skylight-s2": WeightsFile(
        "skylight-s2-cpu.bin", "89734f8e6aeaa0b2462585019673f77365372ca6f809e6d588a2ccf80446637f"
    ),
    "skylight-landsat": WeightsFile(
        "skylight-landsat-cpu.bin",
        "210829fc530b95898d198a311f2fba019e198d65d6202abcc3b81475d72cb074",
    ),
}


def describe(satellite: Satellite) -> DetectorDescription:
    return next(d for d in DESCRIPTIONS if satellite in d.satellites)
