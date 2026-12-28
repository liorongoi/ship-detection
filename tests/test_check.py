"""The check of the plug-ins and the area package in each build of the installer."""

import importlib.util
import json
import re
import shutil
import sys
import tomllib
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
    plugins, area = tmp_path / "plugins", tmp_path / "area"
    shutil.copytree(FILE.parents[1] / "examples", plugins)
    (area / "land").mkdir(parents=True)
    (area / "background.json").write_text("{}")
    save(area / "land" / "a.tif", np.ones((8, 8), "uint8"), 10)
    monkeypatch.setattr(check, "KNOWN", tmp_path / "area.json")
    (tmp_path / "area.json").write_text(json.dumps(check.area(area)))
    monkeypatch.setattr(sys, "argv", ["check.py", str(plugins), str(area)])
    return check.main, plugins, area


def test_the_examples_and_the_area_pass(build, capsys):
    build[0]()
    assert "3 plug-ins are complete, and all 2 files" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("fault", "told"),
    (
        ("model", "is not the file"),
        ("missing", "water.onnx is missing"),
        ("about", "is not valid"),
        ("listed", "bright-spots/data/more.bin is missing"),
        ("changed", "bright-spots/data/more.bin is not the file"),
        ("none", "no plug-in"),
        ("pixel", "changed: land/a.tif"),
        ("area", "changed: background.json"),
        ("more area", "changed: land/b.json"),
    ),
)
def test_any_other_file_stops_the_build(build, fault, told):
    main, plugins, area = build
    if fault == "model":
        (plugins / "water-areas" / "water.onnx").write_bytes(b"else")
    elif fault == "missing":
        (plugins / "water-areas" / "water.onnx").unlink()
    elif fault == "about":
        (plugins / "bright-spots" / "plugin.json").write_text("{}")
    elif fault in ("listed", "changed"):
        place = plugins / "bright-spots"
        about = json.loads((place / "plugin.json").read_text("utf-8"))
        about["files"] = {"data/more.bin": "0" * 64}
        (place / "plugin.json").write_text(json.dumps(about))
        if fault == "changed":
            (place / "data").mkdir()
            (place / "data" / "more.bin").write_bytes(b"else")
    elif fault == "none":
        shutil.rmtree(plugins)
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
    assert told in str(stopped.value)


def test_the_installer_holds_every_library_the_app_needs():
    root = Path(__file__).parents[1]
    needed = tomllib.loads((root / "pyproject.toml").read_text("utf-8"))["project"]["dependencies"]
    for kind in ("standard", "nvidia"):
        files = ("requirements.txt", f"requirements-{kind}.txt")
        texts = [(root / "installer" / file).read_text("utf-8") for file in files]
        held = set(re.findall(r"^([\w-]+)==", "\n".join(texts), re.M))
        assert {re.match(r"[\w-]+", one)[0] for one in needed} <= held
