"""The check of the models and the area package in each build of the installer."""

import hashlib
import importlib.util
import json
import sys
from pathlib import Path

import numpy as np
import pytest

from .conftest import save

FILE = Path(__file__).parents[1] / "installer" / "check.py"


@pytest.fixture
def build(tmp_path, monkeypatch):
    """Runs the check on folders whose files are the approved ones, until a test changes them."""
    spec = importlib.util.spec_from_file_location("check", FILE)
    check = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(check)
    models, area = tmp_path / "models", tmp_path / "area"
    models.mkdir()
    (area / "land").mkdir(parents=True)
    (area / "background.json").write_text("{}")
    save(area / "land" / "a.tif", np.ones((8, 8), "uint8"), 10)

    class Weights:
        def __init__(self, name):
            self.name = name
            (models / name).write_bytes(name.encode())
            self.sha256 = hashlib.sha256(name.encode()).hexdigest()

    monkeypatch.setattr(check, "DESCRIPTIONS", ())
    monkeypatch.setattr(check, "WEIGHTS", {1: Weights("skylight-a.safetensors")})
    monkeypatch.setattr(check, "FAST_WEIGHTS", {1: Weights("skylight-a-cpu.bin")})
    monkeypatch.setattr(check, "KNOWN", tmp_path / "area.json")
    (tmp_path / "area.json").write_text(json.dumps(check.area(area)))
    monkeypatch.setattr(sys, "argv", ["check.py", str(models), str(area)])
    return check.main, models, area


def test_the_approved_files_pass(build, capsys):
    build[0]()
    assert "All 4 files" in capsys.readouterr().out


@pytest.mark.parametrize("fault", ("changed", "missing", "unknown", "pixel", "area", "more area"))
def test_any_other_file_stops_the_build(build, fault):
    main, models, area = build
    if fault == "changed":
        (models / "skylight-a.safetensors").write_bytes(b"else")
    elif fault == "missing":
        (models / "skylight-a-cpu.bin").unlink()
    elif fault == "unknown":
        (models / "skylight-b.safetensors").write_bytes(b"")
    elif fault == "pixel":
        pixels = np.ones((8, 8), "uint8")
        pixels[3, 3] = 0
        save(area / "land" / "a.tif", pixels, 10)
    elif fault == "area":
        (area / "background.json").write_text("[]")
    else:
        (area / "land" / "b.json").write_text("")
    with pytest.raises(SystemExit) as stopped:
        main()
    assert "Missing, unknown or changed" in str(stopped.value)
