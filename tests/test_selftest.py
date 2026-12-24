import numpy as np
import pytest
import torch
from shipdet_contracts.detector import RawDetection
from shipdet_worker import selftest
from shipdet_worker.descriptions import DESCRIPTIONS
from shipdet_worker.selftest import SampleError, differences, load_sample

EXPECTED = np.array([[10, 10, 0.95], [50, 50, 0.81]])
SAME = [RawDetection(10.3, 9.9, 0.951), RawDetection(50, 50.2, 0.805)]


@pytest.mark.parametrize(
    ("found", "problem"),
    [
        (SAME, None),
        ([*SAME, RawDetection(90, 90, 0.81)], None),  # on the edge of the cut-off
        (SAME[:1], "missed the ship at 50, 50"),
        ([*SAME, RawDetection(90, 90, 0.95)], "extra ship at 90, 90"),
        ([RawDetection(10, 10, 0.85), SAME[1]], "score 0.85 in place of 0.95"),
    ],
)
def test_differences(found, problem):
    result = differences(found, EXPECTED, 0.8)
    assert result == [] if problem is None else problem in result[0]


def test_sample_with_a_hidden_program_is_refused(tmp_path):
    path = tmp_path / "sample.npz"
    np.savez(path, pixels=np.array([{"a": 1}], dtype=object), ships=EXPECTED)
    with pytest.raises(SampleError, match="damaged"):
        load_sample(path)


class Stub:
    fast = None
    device = torch.device("cpu")

    def prepare(self, pixels):
        return torch.from_numpy(pixels)

    def predict(self, tiles):
        return [SAME for _ in tiles]


def test_report_names_failures_and_no_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(selftest, "SECONDS_PER_SIZE", 0)
    monkeypatch.setattr(selftest, "load_detector", lambda *_, **__: Stub())
    pixels = np.zeros((2, 8, 8), np.uint16)
    for about in DESCRIPTIONS[:2]:
        np.savez(tmp_path / f"sample-{about.name}.npz", pixels=pixels, ships=EXPECTED)
    passed, report = selftest.run(tmp_path, allow_gpu=False, echo=lambda _: None)
    assert not passed
    assert "sample-skylight-landsat.npz is missing" in report
    assert report.count("Passed") == 2
    assert str(tmp_path) not in report

    np.savez(tmp_path / f"sample-{DESCRIPTIONS[2].name}.npz", pixels=pixels, ships=EXPECTED)
    passed, report = selftest.run(tmp_path, allow_gpu=False, echo=lambda _: None)
    assert passed and "everything passed" in report
