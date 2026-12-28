import pytest
from visint_contracts.detector import Satellite
from visint_contracts.plugin import read_plugin

from . import FOLDER

SHIPS = read_plugin(FOLDER)


@pytest.mark.parametrize("about", SHIPS.detectors, ids=lambda about: about.learns)
def test_confidence_grows_with_the_score(about):
    steps = [about.sure(n / 100) for n in range(101)]
    assert steps == sorted(steps) and 0 <= steps[0] < 0.1 and 0.9 < steps[-1] <= 1


def test_confidence_is_lower_without_an_earlier_radar_image():
    radar = SHIPS.detector(Satellite.SENTINEL_1)
    assert radar.sure(0.95, alone=True) < radar.sure(0.95)
