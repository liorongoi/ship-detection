from types import SimpleNamespace

import numpy as np
import pytest
from shipfinder.sea import _optical, _reflectance, _stripe, sea_flags
from visint_contracts.detector import Satellite
from visint_worker.tiling import Tile


@pytest.mark.parametrize(
    ("bands", "flags"),
    [  # red, near and short-wave infrared, measured over the sea
        ((548, 376, 223), []),  # clear, Red Sea, 18 August 2026
        ((885, 731, 498), []),  # light dust, Red Sea, 16 July 2026
        ((1513, 1323, 1097), ["dust"]),  # the same day
        ((2069, 1932, 1756), ["dust"]),
        ((3055, 2842, 3121), ["glint"]),  # Arabian Sea, 14 August 2026
        ((1160, 982, 885), []),
        ((1914, 1741, 1919), ["glint"]),  # 15 July 2026
        ((1400, 300, 60), []),  # muddy water
        ((0, 0, 0), []),  # outside the image
    ],
)
def test_glint_and_dust(bands, flags):
    red, near, short = bands
    pixels = np.reshape([red, 0, 0, 0, 0, 0, near, short, 0], (9, 1, 1))
    scene = SimpleNamespace(
        satellite=Satellite.SENTINEL_2,
        read=lambda tile: np.broadcast_to(pixels, (9, tile.size, tile.size)),
    )
    assert _optical(scene, 500, 500) == flags


def radar(change=lambda sea, along: sea):
    rng = np.random.default_rng(2)
    rows, columns = np.mgrid[:512, :512] - 256
    lean = np.radians(12)
    along = -rows * np.cos(lean) - columns * np.sin(lean)
    sea = change(rng.gamma(4, 5, (512, 512)), along)
    scene = SimpleNamespace(satellite=Satellite.SENTINEL_1)
    scene.look = lambda tile: np.stack([sea, sea])
    return scene


def test_radar_interference():
    def stripe(sea, along):
        return np.where(abs(along) < 25, 2 * sea, sea)

    assert sea_flags(radar(stripe), 0, 0, True) == ["interference"]
    assert not _stripe(radar(), 0, 0, True)
    assert not _stripe(radar(stripe), 0, 0, None)
    # A wind front, and a big ship.
    assert not _stripe(radar(lambda sea, along: sea * (1 + (along > 0))), 0, 0, True)

    def ship(sea, along):
        sea[240:270, 250:262] = 900
        return sea

    assert not _stripe(radar(ship), 0, 0, True)


def test_the_flags_do_not_depend_on_the_optical_satellite():
    """The same light, as each satellite writes it."""
    light = {"red": 1600, "near": 1400, "short": 1200}
    digits = {name: (value * 0.8 + 1000) / 0.2 for name, value in light.items()}
    red, near, short = digits.values()
    pixels = np.reshape([0, 0, red, near, short, 0, 0], (7, 1, 1))
    for satellite in (Satellite.LANDSAT_8, Satellite.LANDSAT_9):
        scene = SimpleNamespace(
            satellite=satellite,
            read=lambda tile: np.broadcast_to(pixels, (7, tile.size, tile.size)),
        )
        assert _reflectance(scene, Tile(0, 0, 4))[:, 0, 0] == pytest.approx([*light.values()])
        assert _optical(scene, 500, 500) == ["dust"]
