"""Which networks find the ships, and the checksums that their files must have.

What the app needs to know, such as the lowest score, is in `plugin.json`.
"""

from __future__ import annotations

from dataclasses import dataclass

from visint_contracts.detector import Satellite


@dataclass(frozen=True)
class WeightsFile:
    """A weights file and the checksum it must have before it is loaded (SEC-4)."""

    name: str
    sha256: str


@dataclass(frozen=True)
class Network:
    name: str
    weights: tuple[WeightsFile, ...]
    # The first of these in OpenVINO's form, made by tools/make_fast_models.py. It belongs to the
    # network description in the folder `networks`.
    fast: WeightsFile
    tile_size: int = 512


SENTINEL_1 = Network(
    "skylight-s1",
    (
        WeightsFile(
            "skylight-s1.safetensors",
            "c6b73ac4e867e5431f27d1a490244f46ec38da2be2cd1a16022d93f2e3793900",
        ),
    ),
    WeightsFile(
        "skylight-s1-cpu.bin", "1641fd14f40d9d1e72c1883e0311f87ca3edfa731a45dfc9423eacb6c441bffd"
    ),
)
SENTINEL_2 = Network(
    "skylight-s2",
    (
        WeightsFile(
            "skylight-s2.safetensors",
            "3928406819f9360e7984d737b9d929d83427814c5983d70d2015b0793c113dd1",
        ),
    ),
    WeightsFile(
        "skylight-s2-cpu.bin", "89734f8e6aeaa0b2462585019673f77365372ca6f809e6d588a2ccf80446637f"
    ),
)
LANDSAT = Network(
    "skylight-landsat",
    (
        WeightsFile(
            "skylight-landsat.safetensors",
            "9f295258c97785e7e0acc36320cfdba894d3d4ff6ec1a943c34d59bcce29abc1",
        ),
        WeightsFile(
            "skylight-landsat-check.safetensors",
            "a1380a4072483f7d4a63784c3ea5be78e6fea5b163756e1424a061af7cd007d7",
        ),
    ),
    WeightsFile(
        "skylight-landsat-cpu.bin",
        "210829fc530b95898d198a311f2fba019e198d65d6202abcc3b81475d72cb074",
    ),
)
NETWORKS = {
    Satellite.SENTINEL_1: SENTINEL_1,
    Satellite.SENTINEL_2: SENTINEL_2,
    Satellite.LANDSAT_8: LANDSAT,
    Satellite.LANDSAT_9: LANDSAT,
}
