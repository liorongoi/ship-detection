"""Nothing that the service says may stay English when the operator chose Hebrew (UI-10)."""

import ast
import html
import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from shipdet_contracts.api import ChatAnswer, Insights
from shipdet_service import language, tables
from shipdet_service.app import Service, create_app
from shipdet_service.hebrew import SENTENCES
from shipdet_service.language import told

from tests.test_chat import facts  # noqa: F401
from tests.test_insights import busy, sea  # noqa: F401

SOURCES = [
    *Path("service/shipdet_service").glob("*.py"),
    *Path("worker/shipdet_worker").glob("*.py"),
]
# Names that Hebrew writes in Latin letters too.
NAMES = r"AIS|MMSI|UTC|Sentinel|Landsat|Level|GRD|NVIDIA|Intel|RGB|CSV|KML|Shapefile|GeoPackage|GeoJSON|GeoTIFF|MBTiles|Navalytics|Zip|zip|tar|shp|prj|PDF|Edge|Chrome|Ctrl"

PROBLEMS = {
    "JobProblem",
    "ProductError",
    "NotRecognised",
    "JobError",
    "ModelError",
    "StoreError",
    "without",
}


def english(text: str) -> list[str]:
    """The English words of a Hebrew text. Names between marks do not count, but phrases do."""
    marked = re.findall("\u2068([^\u2068\u2069]*)\u2069", text)
    if hidden := [m for m in marked if re.search(r"\d [a-z]{2,}|km²|[a-z]{3,} [a-z]{2,}", m)]:
        return hidden
    text = re.sub("\u2068[^\u2068\u2069]*\u2069", "", text)
    return [word for word in re.findall(r"[A-Za-z]{3,}", text) if not re.fullmatch(NAMES, word)]


def messages() -> set[str]:
    """Every problem in the code, with a file name in place of what changes."""
    found = set()

    def words(node: ast.AST) -> str:
        if isinstance(node, ast.JoinedStr):
            return "".join(words(value) for value in node.values)
        if isinstance(node, ast.FormattedValue):
            return "xy_7.tif"
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value
        return ""

    for path in SOURCES:
        tree = ast.parse(path.read_text("utf-8"))
        named = {
            node.targets[0].id: words(node.value)
            for node in tree.body
            if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name)
        }
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") in PROBLEMS:
                given = [*node.args[:1], *(k.value for k in node.keywords if k.arg == "message")]
                found |= {named.get(getattr(one, "id", ""), "") or words(one) for one in given}
            if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "problem":
                found.add(words(node.value))
            if isinstance(node, ast.Return) and path.name == "security.py" and node.value:
                found.add(words(node.value))
    return {text for text in found if " " in text}


def test_every_problem_has_its_hebrew():
    every = messages()
    assert len(every) > 90
    assert {
        text: left for text in every if (left := english(told(text, "he").replace("xy_7.tif", "")))
    } == {}


def test_a_name_in_a_sentence_stays_as_it_is():
    given = "S2A_X.zip is incomplete: B03.jp2, B08.jp2 missing. Copy or download it again."
    assert told(given, "en") == given
    hebrew = told(given, "he")
    assert "\u2068S2A_X.zip\u2069" in hebrew and "B03.jp2, B08.jp2" in hebrew
    assert told(
        "Needs 100 reviewed ships in 4 images or more. There are 1 ships in 1 images.", "he"
    ) == ("נדרשות 100 ספינות שנבדקו ב-4 הדמאות או יותר. יש ספינה אחת בהדמאה אחת.")
    assert told("S1A_IW_GRDH_1SDV", "he") == "S1A_IW_GRDH_1SDV"


def test_the_parts_of_each_sentence_are_all_there():
    for given, hebrew in SENTENCES.items():
        assert sorted(re.findall(r"\{\d\}", given)) == sorted(re.findall(r"\{\d\}", hebrew)), given


@pytest.mark.parametrize("scene", ["busy", "few", "radar", "empty", "port"])
def test_the_insights_and_the_report_are_hebrew(sea, scene):  # noqa: F811
    if scene == "busy":
        images = busy(sea, 12)
    elif scene == "port":
        images = [
            sea.image("S2" if n % 2 else "S1", n + 1, (56.0, 24.5, 56.1, 24.6)) for n in range(5)
        ]
        for image in images:
            for n in range(12):
                sea.ship(image, 56.02 + 0.005 * n, 24.55, length=60.0 + n)
    else:
        images = [sea.image("S1", n + 1, hour=2) for n in range(2)]
        for n in range({"few": 3, "radar": 30, "empty": 0}[scene]):
            sea.ship(images[n % 2], 56.3 + 0.01 * n, 24.8, 90 if n % 3 else None, 9.0)
    found = sea.maker.make(images)
    hebrew = language.insights(found, "he")
    said = [text for f in hebrew.findings for text in (f.text, f.based_on)]
    said += [text for c in hebrew.checks for text in (c.what, c.first, c.second)]
    said += [o.about for o in hebrew.odd]
    gaps = [g for g in (hebrew.moving_gaps, hebrew.standing_gaps) if g]
    for bars in (hebrew.courses, hebrew.speeds, hebrew.lengths, *(g.bars for g in gaps)):
        said += [bar.name for bar in bars]
    assert {text: left for text in said if (left := english(text))} == {}
    assert found.findings[0].text.isascii() is False or found.findings[0].text[0].isascii()

    made = sea.maker.report(images, None, "he")
    text = (Path(made.folder) / "report.html").read_text("utf-8")
    assert "<html lang='he' dir='rtl'>" in text and "<title>ספינות באזור</title>" in text
    body = text.partition("</style>")[2]
    words = [html.unescape(part) for part in re.findall(r">([^<]+)<", body)]
    assert {part: left for part in words if (left := english(part))} == {}


def test_the_tables_of_the_chat_are_hebrew(facts):  # noqa: F811
    asked = [("count_ships", {"group_by": by}) for by in tables.GROUPED_BY]
    asked += [("list_ships", {"sort_by": by}) for by in ("length", "speed", "time")]
    asked += [("list_images", {"sort_by": by}) for by in ("time", "ships", "to_review")]
    asked += [("count_ships", {}), ("overview", {})]
    made = []
    for name, choices in asked:
        result, _ = facts.look_up(name, choices)
        made += tables.tables_of([{"lookup": name, "choices": choices, "result": result}])
    assert len(made) > 8
    given = ChatAnswer(text="Own words.", basis="data", lookups=[], ships=[], tables=made)
    answer = language.answer(given, "he", "")
    assert answer.text == "Own words."  # the assistant chooses its language itself
    said = [t for one in answer.tables for t in (one.title, one.note, *one.columns)]
    assert {text: left for text in said if (left := english(text))} == {}


def test_the_choice_reaches_the_page_and_the_problems(tmp_path):
    folder = tmp_path / "interface"
    folder.mkdir()
    (folder / "index.html").write_text('<!doctype html>\n<html lang="en">', "utf-8")
    app = create_app(Service(tmp_path / "a", tmp_path, tmp_path), "secret", 8123, folder)
    page = TestClient(
        app, base_url="http://127.0.0.1:8123", headers={"x-shipdet-session": "secret"}
    )
    ask = {"paths": [str(tmp_path / "gone.zip")]}
    assert '<html lang="en">' in page.get("/").text
    assert len(english(page.post("/api/images", json=ask).json()[0]["problem"])) > 3
    assert page.put("/api/language", json={"language": "xx"}).status_code == 422
    assert page.put("/api/language", json={"language": "he"}).status_code == 204
    assert '<html lang="he" dir="rtl">' in page.get("/").text
    assert not english(page.post("/api/images", json=ask).json()[0]["problem"])
    wrong = page.post("/api/insights", json={"image_ids": ["a"], "area": None})
    assert wrong.status_code == 409 and not english(wrong.json()["message"])
    assert language.Choice(tmp_path / "a").now == "he"  # also at the next start


def test_the_interface_is_tried_with_the_insights_that_the_service_would_send() -> None:
    folder = Path(__file__).parents[1] / "interface/tests"
    found = Insights.model_validate_json((folder / "insights.json").read_text("utf-8"))
    sent = json.loads(language.insights(found, "he").model_dump_json())
    tried = json.loads((folder / "insights-he.json").read_text("utf-8"))
    assert tried == {name: sent[name] for name in tried}
