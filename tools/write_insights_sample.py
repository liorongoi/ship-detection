"""Writes what the interface is tested with on the Insights screen, in both languages.

Run it from the repository after changing the words or the parts of the insights.
"""

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT))
from visint_service import language  # noqa: E402

from tests.test_insights import Sea, busy  # noqa: E402

# The images of interface/tests/service.js that these findings are told about.
IMAGES = ("image6", "image5", "image22", "image14", "image13", "image21")
TRANSLATED = (
    "findings", "checks", "moving_gaps", "standing_gaps", "courses", "speeds", "lengths", "odd"
)  # fmt: skip

with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
    sea = Sea(Path(folder))
    ids = busy(sea)
    found = sea.maker.make()
text = found.model_dump_json()
for old, new in zip(ids, IMAGES, strict=True):
    text = text.replace(old, new)
text = text.replace(found.odd[0].target_id, "image5-0")  # one that the made-up library holds
hebrew = json.loads(
    language.insights(type(found).model_validate_json(text), "he").model_dump_json()
)
target = ROOT / "interface" / "tests"
(target / "insights.json").write_text(text + "\n", "utf-8")
(target / "insights-he.json").write_text(
    json.dumps({name: hebrew[name] for name in TRANSLATED}, indent=1, ensure_ascii=False) + "\n",
    "utf-8",
)
