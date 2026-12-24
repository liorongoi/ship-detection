import pytest
from shipdet_worker.descriptions import DESCRIPTIONS


@pytest.mark.parametrize("about", DESCRIPTIONS, ids=lambda about: about.name)
def test_confidence_grows_with_the_score(about):
    steps = [about.confidence(n / 100) for n in range(101)]
    assert steps == sorted(steps) and 0 <= steps[0] < 0.1 and 0.9 < steps[-1] <= 1


def test_confidence_is_lower_without_an_earlier_radar_image():
    radar = DESCRIPTIONS[0]
    assert radar.confidence_alone(0.95) < radar.confidence(0.95)
