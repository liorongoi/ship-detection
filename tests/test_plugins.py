"""What a plug-in may say about itself, and the three ways to run an algorithm."""

import hashlib
import json
import shutil
import subprocess
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
import torch
from fastapi.testclient import TestClient
from onnx import TensorProto, helper, numpy_helper
from pyproj import CRS
from rasterio.transform import from_origin
from visint_contracts.detector import RawDetection
from visint_contracts.plugin import PluginError, find_plugins, read_plugin
from visint_service.app import Service, create_app
from visint_service.processes import WORKER
from visint_service.security import HEADER
from visint_worker.plugins import ModelError, Piece, Setup, load
from visint_worker.selftest import differences, load_sample, sample_file
from visint_worker.tiling import Tile, around, merge_areas, polygon

from .conftest import PLUGINS, TARGETS

EXAMPLES = Path(__file__).parents[1] / "plugins"
CPU = torch.device("cpu")
SIZE = 64


def write(folder: Path, name: str = "mine", source: str = "bright-test", **changes) -> Path:
    """A plug-in like the one for tests, with some of its words changed."""
    about = json.loads((PLUGINS / source / "plugin.json").read_text("utf-8"))
    place = folder / name
    shutil.copytree(PLUGINS / source, place, ignore=shutil.ignore_patterns("__pycache__"))
    text = json.dumps(about | {"name": name} | changes)
    (place / "plugin.json").write_text(text, "utf-8")
    return place


def detector(**changes) -> dict:
    run = {"kind": "python", "file": "plugin.py"}
    return {"satellites": ["S2"], "bands": ["B04"], "tile_size": SIZE, "overlap": 0} | {
        "run": run, **changes
    }  # fmt: skip


def piece(pixels: np.ndarray) -> Piece:
    place = from_origin(400000, 1700000, 10, 10)
    return Piece(pixels.astype("float32"), Tile(0, 0, SIZE), place, CRS.from_epsg(32639))


# ---- plugin.json ----


@pytest.mark.parametrize(
    ("changes", "says"),
    [
        ({"where": "moon"}, "where"),
        ({"surprise": 1}, "surprise"),
        ({"detectors": []}, "detectors"),
        ({"detectors": [detector(bands=["B99"])]}, "S2 has no band B99"),
        ({"detectors": [detector(overlap=SIZE)]}, "overlap must be smaller"),
        ({"detectors": [detector(), detector()]}, "two detectors"),
        ({"detectors": [detector(run={"kind": "python", "file": "../other.py"})]}, "file"),
        ({"detectors": [detector(run={"kind": "command", "command": ["x"]})]}, "{input}"),
        ({"title": {"en": "Only English"}}, "title.he"),
        ({"classes": {"Not A Name": {"en": "a", "he": "b"}}}, "classes"),
    ],
)
def test_a_wrong_description_is_named_and_the_others_still_work(tmp_path, changes, says):
    write(tmp_path, "good")
    write(tmp_path, "wrong", **changes)
    found, [problem] = find_plugins(tmp_path)
    assert list(found) == ["good"]
    assert "wrong" in problem and says in problem


def test_a_folder_has_the_name_of_its_plugin(tmp_path):
    write(tmp_path).rename(tmp_path / "other")
    with pytest.raises(PluginError, match="must have the plug-in's name, mine"):
        read_plugin(tmp_path / "other")


# ---- a model file ----


def model_plugin(folder: Path, output: str, answers, shape: str = "box", **run) -> Path:
    """A network that ignores its image and always gives the same answers."""
    names = [f"answer{n}" for n in range(len(answers))]
    arrays = [np.array(one, np.float32) for one in answers]
    nodes = [
        helper.make_node("ReduceSum", ["image"], ["sum"], keepdims=0),
        helper.make_node("Sub", ["sum", "sum"], ["nothing"]),
        *(helper.make_node("Add", [f"fixed-{name}", "nothing"], [name]) for name in names),
    ]
    graph = helper.make_graph(
        nodes,
        "fixed",
        [helper.make_tensor_value_info("image", TensorProto.FLOAT, [1, 1, None, None])],
        [
            helper.make_tensor_value_info(name, TensorProto.FLOAT, array.shape)
            for name, array in zip(names, arrays, strict=True)
        ],
        [
            numpy_helper.from_array(array, f"fixed-{name}")
            for name, array in zip(names, arrays, strict=True)
        ],
    )
    opset = [helper.make_opsetid("", 18)]
    content = helper.make_model(graph, opset_imports=opset, ir_version=9).SerializeToString()
    checksum = hashlib.sha256(content).hexdigest()
    run = {"kind": "model", "file": "net.onnx", "sha256": checksum, "output": output} | run
    classes = {"tank": {"en": "Tank", "he": "מכל"}, "truck": {"en": "Truck", "he": "משאית"}}
    place = write(folder, shape=shape, classes=classes, detectors=[detector(run=run)])
    (place / "net.onnx").write_bytes(content)
    return place


BLANK = piece(np.ones((1, SIZE, SIZE)))


def found_by(place: Path) -> list[RawDetection]:
    [found] = load(place, "S2", CPU, allow_graphics=False).find([BLANK])
    return found


def test_boxes_of_a_model(tmp_path):
    corners = [[0, 0, 10, 10], [1, 1, 11, 11], [1, 1, 11, 11], [40, 40, 50, 44], [0, 0, 5, 5]]
    scores, kinds = [0.9, 0.8, 0.7, 0.6, 0.01], [0, 0, 1, 1, 0]
    found = found_by(model_plugin(tmp_path, "boxes", [corners, scores, kinds]))
    # The second lies on the first and has its class. The third has another. The last is too weak.
    assert [(f.kind, round(f.score, 2), f.x, f.y) for f in found] == [
        ("tank", 0.9, 5, 5),
        ("truck", 0.7, 6, 6),
        ("truck", 0.6, 45, 42),
    ]


def test_yolo_of_a_model(tmp_path):
    # Middle x, middle y, width, height, and one row for each class.
    table = [[[10, 11, 30], [10, 10, 30], [8, 8, 4], [6, 6, 20], [0.9, 0.8, 0.1], [0.1, 0.2, 0.7]]]
    found = found_by(model_plugin(tmp_path, "yolo", [table]))
    assert [(f.kind, f.box) for f in found] == [
        ("tank", (6, 7, 14, 13)),
        ("truck", (28, 20, 32, 40)),
    ]


def test_mask_of_a_model(tmp_path):
    layers = np.full((1, 3, SIZE, SIZE), -5.0)
    layers[0, 0] = 0  # nothing here
    layers[0, 1, 10:20, 10:30] = 5
    layers[0, 2, 40:50, 40:50] = 5
    layers[0, 2, 60, 60] = 5  # one pixel is too small
    place = model_plugin(tmp_path, "mask", [layers], "area", activation="softmax", background=True)
    found = found_by(place)
    assert {(f.kind, f.box) for f in found} == {
        ("tank", (10, 10, 30, 20)),
        ("truck", (40, 40, 50, 50)),
    }
    assert all(0.98 < f.score < 1 for f in found)


def test_an_answer_of_another_shape_is_refused(tmp_path):
    place = model_plugin(tmp_path, "yolo", [[1.0, 2.0]])
    with pytest.raises(ModelError, match='does not have the shape of "yolo"'):
        found_by(place)


def test_only_the_approved_model_file_is_loaded(tmp_path):
    place = shutil.copytree(EXAMPLES / "water-areas", tmp_path / "water-areas")
    with (place / "water.onnx").open("ab") as file:
        file.write(b"more")
    with pytest.raises(ModelError, match="is not the approved one"):
        load(place, "S2", CPU)


def test_a_mask_needs_areas(tmp_path):
    run = {"kind": "model", "file": "a.onnx", "sha256": "0" * 64, "output": "mask"}
    write(tmp_path, detectors=[detector(run=run)])
    with pytest.raises(PluginError, match='a mask needs "shape": "area"'):
        read_plugin(tmp_path / "mine")


# ---- a command ----


def at(x: float, y: float, **about) -> dict:
    return {"geometry": {"type": "Point", "coordinates": [x, y]}, "properties": about}


def tool(folder: Path, script: str, **run) -> Path:
    command = ["{python}", "tool.py", "{input}", "{output}"]
    run = {"kind": "command", "command": command, "coordinates": "pixels"} | run
    place = write(folder, source="bright-tool", detectors=[detector(run=run)])
    (place / "tool.py").write_text(f"import json, sys, time\n{script}\n", "utf-8")
    return place


def answer(*features: dict) -> str:
    return f"open(sys.argv[2], 'w').write({json.dumps(json.dumps({'features': features}))})"


def test_what_a_command_may_answer(tmp_path):
    ring = [[[10, 10], [20, 10], [20, 14], [10, 14], [10, 10]]]
    shapes = [
        {"type": "Point", "coordinates": [5, 6]},
        {"type": "Polygon", "coordinates": ring},
        {"type": "MultiPolygon", "coordinates": [ring, ring]},
    ]
    more = {"score": 0.7, "class": "tank", "heading": 90}
    script = answer(*({"geometry": shape, "properties": more} for shape in shapes))
    [found] = load(tool(tmp_path, script), "S2", CPU).find([BLANK])
    assert len(found) == 4 and (found[0].x, found[0].y) == (5, 6)
    assert found[1].box == (10, 10, 20, 14)
    assert all((f.score, f.kind, f.heading) == (0.7, "tank", 90) for f in found)


@pytest.mark.parametrize(
    ("script", "says", "run"),
    [
        ("sys.exit(3)", "failed with code 3", {}),
        ("pass", "without a GeoJSON file", {}),
        ("open(sys.argv[2], 'w').write('[]')", "without a GeoJSON file", {}),
        (
            answer(at(1, 1, score=7)),
            "without a GeoJSON file",
            {},
        ),
        ("time.sleep(30)", "took too long", {"longest_seconds": 1}),
        ("", "was not found", {"command": ["no-such-program", "{input}", "{output}"]}),
        (
            answer(at(1, 1, **{"class": "cat"})),
            "not one of its classes",
            {},
        ),
    ],
)
def test_a_command_that_goes_wrong_is_explained(tmp_path, script, says, run):
    with pytest.raises(ModelError, match=says):
        load(tool(tmp_path, script, **run), "S2", CPU).find([BLANK])


# ---- any of them, in the app ----


@pytest.mark.parametrize("name", ["bright-test", "bright-areas", "bright-tool"])
def test_each_way_finds_the_same_places_in_an_image(large_image, tmp_path, name):
    saved = tmp_path / "found.geojson"
    command = [*WORKER, "detect", large_image, saved, "--plugin", PLUGINS / name, "--cpu"]
    done = subprocess.run(command, capture_output=True, text=True, check=False)
    if name == "bright-areas":  # single pixels are too small to be areas
        assert done.returncode == 0 and not json.loads(saved.read_text())["features"]
        return
    assert done.returncode == 0, done.stderr
    features = json.loads(saved.read_text())["features"]
    places = {(int(f["properties"]["column"]), int(f["properties"]["row"])) for f in features}
    assert places == set(TARGETS)


def test_areas_cut_by_a_tile_become_one_again():
    def area(left, right, score, kind="tank"):
        ring = ((left, 0), (right, 0), (right, 10), (left, 10), (left, 0))
        return around(RawDetection(0, 0, score, kind=kind), (ring,))

    parts = [area(0, 50, 0.8), area(40, 90, 0.9), area(200, 210, 0.7), area(45, 60, 0.6, "truck")]
    joined = merge_areas(parts)
    assert joined == merge_areas(parts[::-1])
    assert sorted((f.box, f.score, f.kind) for f in joined) == [
        ((0, 0, 90, 10), 0.9, "tank"),
        ((45, 0, 60, 10), 0.6, "truck"),
        ((200, 0, 210, 10), 0.7, "tank"),
    ]
    assert sum(polygon(f.outline).area for f in joined) == 900 + 100 + 150


# ---- the examples ----


@pytest.mark.parametrize(
    "name", [f"{p.parent.name}/{p.name}" for p in sorted(EXAMPLES.glob("*/sample-*.npz"))]
)
def test_the_examples_find_what_their_test_image_holds(name):
    path = EXAMPLES / name
    satellite = path.stem.rpartition("-")[2]
    assert path == sample_file(path.parent, satellite)
    runner, sample = load(path.parent, satellite, CPU, allow_graphics=False), load_sample(path)
    [found] = runner.find([sample.piece])
    assert len(sample.targets) and not differences(found, sample.targets, runner.detector.cutoff)
    # The comparison notices a target that is lost, one too many, and another score.
    kept = [f for f in found if f.score > runner.detector.cutoff + 0.05]
    others = [f for f in found if f not in kept]
    for wrong in (kept[1:], [*kept, replace(kept[0], x=3, y=3)], [replace(kept[0], score=0.1)]):
        assert differences([*others, *wrong], sample.targets, runner.detector.cutoff)


def test_every_example_has_a_test_image():
    found, problems = find_plugins(EXAMPLES)
    assert not problems and all(list(EXAMPLES.glob(f"{name}/sample-*.npz")) for name in found)


# ---- the choice ----


def test_an_algorithm_is_chosen_until_there_are_results(tmp_path, large_image):
    service = Service(tmp_path / "library", PLUGINS, tmp_path)
    client = TestClient(create_app(service, "secret", 8123), base_url="http://127.0.0.1:8123")
    client.headers[HEADER] = "secret"
    about = client.get("/api/algorithms").json()
    names = [one["name"] for one in about["installed"]]
    assert names == ["bright-areas", "bright-test", "bright-tool"]
    assert about["now"]["name"] == names[0] and about["may_change"] and about["ready"]
    assert about["installed"][2]["kinds"] == ["command"]

    assert client.put("/api/algorithms", json={"name": "bright-tool"}).status_code == 204
    assert client.get("/api/status").json()["algorithm"]["name"] == "bright-tool"
    assert client.put("/api/algorithms", json={"name": "unknown"}).status_code == 409

    [added] = client.post("/api/images", json={"paths": [str(large_image)]}).json()
    client.post("/api/jobs", json={"image_ids": [added["image"]["id"]]})
    refused = client.put("/api/algorithms", json={"name": "bright-test"})
    assert refused.status_code == 409 and "already has results" in refused.text
    assert not client.get("/api/algorithms").json()["may_change"]
    service.close()

    # Where that plug-in is not installed, the results are still about it.
    (tmp_path / "none").mkdir()
    service = Service(tmp_path / "library", tmp_path / "none", tmp_path)
    assert service.plugins.now.name == "bright-tool" and not service.plugins.ready
    service.close()


def test_setup_names_the_folder_of_the_plugin(tmp_path):
    place = write(tmp_path)
    (place / "beside.py").write_text("NAME = 'read'\n")
    (place / "plugin.py").write_text(
        "from beside import NAME\n"
        "class Mine:\n"
        "    def __init__(self, setup): self.ran_on = f'{NAME} {setup.folder.name}'\n"
        "def load(setup): return Mine(setup)\n"
    )
    assert load(place, "S2", CPU).ran_on == "read mine"
    assert Setup(place, read_plugin(place).detector("S2"), CPU).threads is None


def test_the_description_in_the_guide_is_valid(tmp_path):
    guide = (EXAMPLES.parent / "docs" / "plugins.md").read_text("utf-8")
    text = guide.split("```json\n")[1].split("```")[0].replace("…", "0" * 64)
    (tmp_path / "storage-tanks").mkdir()
    (tmp_path / "storage-tanks" / "plugin.json").write_text(text, "utf-8")
    assert read_plugin(tmp_path / "storage-tanks").shape == "box"
