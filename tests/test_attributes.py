import pytest
from shipdet_worker.attributes import Description, _agree, _check, _record
from shipdet_worker.bands import Movement


def ship(speed, heading=90):
    return Description(200, 30, speed, heading, "tanker", 0.9)


@pytest.mark.parametrize(
    ("speed", "shift", "motion", "basis", "heading"),
    [
        (0.3, None, "standing", "model", 90),
        (11, None, "moving", "model", 90),
        (5.5, Movement(12, 270, 1), "moving", "bands", 270),  # the network often looks backwards
        (0.3, Movement(5.9, 172, 2.0), "standing", "model", 90),
        (9.2, Movement(3.1, 46, 3.3), "moving", "model", 90),
        (5.0, Movement(1.2, 10, 0.4), "standing", "bands", 90),
    ],
)
def test_which_evidence_counts(speed, shift, motion, basis, heading):
    found = _record(ship(speed), shift)
    assert (found["motion"], found["motion_by"], found["heading"]) == (motion, basis, heading)
    assert "flags" not in found


def test_what_flies_is_marked():
    assert _record(ship(5), Movement(27, 5, 0.2))["flags"] == ["high_object"]
    assert _record(ship(5), Movement(27, 187, 0.2))["flags"] == ["high_object"]
    assert "flags" not in _record(ship(5), Movement(27, 90, 0.2))


@pytest.mark.parametrize(
    ("agreed", "more", "speed"),
    [
        (True, {}, 24.0),
        (False, {}, None),
        (False, {"wake": [0, 0, 1, 1, 0.9]}, 24.0),
        (True, {"speed": 55.0}, None),
    ],
)
def test_a_speed_needs_a_second_sign(agreed, more, speed):
    record = {"speed": 24.0, "flags": ["high_object"]} | more
    _check(record, agreed)
    assert record["speed"] == speed
    assert bool(record["flags"]) == ("wake" not in more)


def test_how_far_the_two_speeds_may_be_apart():
    assert _agree(ship(11), Movement(15, 90, 1))
    assert not _agree(ship(3.4), Movement(24.7, 90, 1))
    assert not _agree(ship(8), None)
