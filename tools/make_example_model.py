"""Makes the model file of the example plug-in `water-areas`. Needs the package `onnx`.

The network has no training: it computes the water index (green - infrared) / (green + infrared)
and makes a chance from it. It shows how a trained network would be plugged in.
"""

import hashlib
import json
from pathlib import Path

import numpy as np
import onnx
from onnx import TensorProto, helper, numpy_helper

FOLDER = Path(__file__).parents[1] / "plugins" / "water-areas"
STEEPNESS = 20.0


def constant(name: str, value) -> onnx.TensorProto:
    return numpy_helper.from_array(np.array(value), name)


def main() -> None:
    float32 = np.float32
    nodes = [
        helper.make_node("Split", ["image"], ["green", "infrared"], axis=1, num_outputs=2),
        helper.make_node("Sub", ["green", "infrared"], ["difference"]),
        helper.make_node("Add", ["green", "infrared"], ["sum"]),
        helper.make_node("Max", ["sum", "one"], ["safe"]),
        helper.make_node("Div", ["difference", "safe"], ["index"]),
        helper.make_node("Mul", ["index", "steepness"], ["water"]),
    ]
    shape = [1, 2, "height", "width"]
    graph = helper.make_graph(
        nodes,
        "water-index",
        [helper.make_tensor_value_info("image", TensorProto.FLOAT, shape)],
        [helper.make_tensor_value_info("water", TensorProto.FLOAT, [1, 1, *shape[2:]])],
        [constant("one", float32(1)), constant("steepness", float32(STEEPNESS))],
    )
    model = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 18)], ir_version=9)
    onnx.checker.check_model(model)
    content = model.SerializeToString(deterministic=True)
    (FOLDER / "water.onnx").write_bytes(content)

    about = json.loads((FOLDER / "plugin.json").read_text("utf-8"))
    for detector in about["detectors"]:
        detector["run"]["sha256"] = hashlib.sha256(content).hexdigest()
    text = json.dumps(about, indent=2, ensure_ascii=False)
    (FOLDER / "plugin.json").write_text(text + "\n", "utf-8")


if __name__ == "__main__":
    main()
