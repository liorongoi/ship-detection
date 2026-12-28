"""Trains an algorithm further on the operator's own reviewed targets (DET-9).

The service starts this with a folder that holds `order.json`, and may end it at any moment.
The plug-in does the training in its `learn(folder, order, say)`. It leaves the trained file in
the folder and answers with what became of it, which goes to `result.json`.
"""

from __future__ import annotations

import json
from pathlib import Path

from visint_contracts.plugin import read_plugin

from .job import ORDER, RESULT, explain, write_whole
from .plugins import module
from .priority import lower_priority


def main(folder: Path) -> int:
    def say(message: dict) -> None:
        print(json.dumps(message), flush=True)

    lower_priority()
    try:
        order = json.loads((folder / ORDER).read_text("utf-8"))
        plugin = Path(order["plugin"])
        detector = read_plugin(plugin).detector(order["satellite"])
        result = module(plugin, detector.run.file).learn(folder, order, say)
        write_whole(folder / RESULT, json.dumps(result))
        return 0
    except Exception as error:
        message = explain(error)
        if message is None:
            raise
        say(message)
        return 1
