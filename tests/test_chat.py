"""The chat assistant: what it can look up, and that it never shows a number it did not find."""

import json
import re
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import psutil
import pytest
from fastapi.testclient import TestClient
from visint_contracts.api import ChatQuestion, Image
from visint_service import chat
from visint_service.app import Service, create_app
from visint_service.chat import (
    MODEL,
    PROGRAM,
    WITHHELD,
    Assistant,
    Garbled,
    _evidence,
    _heard,
    unknown_numbers,
)
from visint_service.facts import COUNTED, Facts, NoSuchLookup, distance_km
from visint_service.jobs import JobProblem
from visint_service.store import Store
from visint_service.tables import tables_of

from .conftest import Uses
from .test_insights import Sea, busy

GUIDE = Path(__file__).parents[1] / "interface" / "public" / "guide" / "index.html"
IMAGES = [
    ("a" * 32, "S1A_IW_GRDH_1SDV_20241220T145100_X", "S1", "2024-12-20T14:51:00Z"),
    ("b" * 32, "S2B_MSIL1C_20241221T070219_Y", "S2", "2024-12-21T07:02:19Z"),
    ("c" * 32, "LC09_L1TP_164050_20241229_Z", "L9", "2024-12-29T07:08:09Z"),
]
# image, lon, lat, length, speed, motion, review, removed by, AIS, type, area
TARGETS = [
    (0, 56.50, 25.00, 183.0, 12.4, "moving", "accepted", None, "matched", "tanker"),
    (0, 56.60, 25.10, 240.5, 14.1, "moving", "unreviewed", None, "no_match", "cargo"),
    (0, 56.70, 25.20, 61.0, None, "standing", "unreviewed", None, "no_match", None),
    (0, 56.80, 25.30, 90.0, None, "standing", "declined", None, "no_match", None),
    (0, 56.90, 25.40, 70.0, None, "standing", "unreviewed", "land", None, None),
    (1, 56.51, 25.01, 185.0, 11.9, "moving", "accepted", None, None, "tanker"),
    (1, 57.50, 25.00, 332.0, None, "standing", "edited", None, None, "tanker"),
    (1, 57.60, 24.90, None, None, "standing", "accepted", None, None, None),
    (1, 57.70, 24.80, 20.0, None, "standing", "unreviewed", "score", None, None),
]


def fill(store: Store) -> None:
    with store.transaction() as db:
        for number, name, satellite, time_utc in IMAGES:
            db.execute(
                """INSERT INTO image (id, checksum, name, satellite, product_type, time_utc,
                       footprint, path, in_library, added_utc)
                   VALUES (?, ?, ?, ?, 'p', ?, '{}', 'p', 0, 't')""",
                (number, number, name, satellite, time_utc),
            )
        for n, (image, _, _, _) in enumerate(IMAGES):
            db.execute(
                """INSERT INTO job (id, image_id, state, position, settings, detector,
                       detector_version, created_utc)
                   VALUES (?, ?, 'done', ?, '{}', 'd', '1', 't')""",
                (f"job{n}", image, n),
            )
        for n, target in enumerate(TARGETS):
            image, *values = target
            db.execute(
                """INSERT INTO detection (id, image_id, job_id, source, score, confidence,
                       lon, lat, length_m, speed_kn, motion, review, filter_reason, ais_status,
                       target_type, motion_by, zone)
                   VALUES (?, ?, ?, 'auto', 0.9, 0.8, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'model',
                       'Hormuz and Oman Gulf')""",
                (f"{n:08x}-0000", IMAGES[image][0], f"job{image}", *values),
            )


def shown_images(store: Store) -> list[Image]:
    with store.transaction() as db:
        rows = db.execute(
            f"""SELECT i.*, (SELECT count(*) FROM detection d WHERE d.image_id = i.id
                               AND {COUNTED}) AS targets,
                      (SELECT count(*) FROM detection d WHERE d.image_id = i.id AND {COUNTED}
                               AND d.review = 'unreviewed') AS to_review FROM image i"""
        ).fetchall()
    return [
        Image(
            id=r["id"],
            name=r["name"],
            satellite=r["satellite"],
            product_type="p",
            time_utc=r["time_utc"],
            footprint={},
            state="needs_review" if r["to_review"] else "reviewed" if r["targets"] else "new",
            targets=r["targets"],
            to_review=r["to_review"],
            removed=0,
            in_library=False,
            views=[],
        )
        for r in rows
    ]


@pytest.fixture
def facts(tmp_path):
    store = Store(tmp_path / "project.db")
    fill(store)
    return Facts(store, lambda: shown_images(store), GUIDE)


def test_counting_leaves_out_what_does_not_count(facts):
    all_targets, _ = facts.look_up("count_targets", {})
    assert (all_targets["targets"], all_targets["moving"], all_targets["standing"]) == (6, 3, 3)
    assert all_targets["not_reviewed_yet"] == 2
    assert all_targets["length_m"] == {
        "known_for_targets": 5, "smallest": 61, "median": 185, "average": 200.3, "largest": 332,
    }  # fmt: skip
    assert any("counts in each" in note for note in all_targets["notes"])
    assert any("2 of these are not reviewed" in note for note in all_targets["notes"])


@pytest.mark.parametrize(
    ("choices", "targets"),
    [
        ({"satellite": "S1"}, 3),
        ({"satellite": "L9"}, 0),
        ({"image": "msil1c_20241221"}, 3),
        ({"first_day": "2024-12-21"}, 3),
        ({"last_day": "2024-12-20"}, 3),
        ({"motion": "moving", "min_speed_kn": 12}, 2),
        ({"review": "declined"}, 1),
        ({"review": "accepted"}, 3),
        ({"review": "reviewed"}, 4),
        ({"removed_by_filter": True}, 1),
        ({"ais": "no_match"}, 2),
        ({"target_type": "Tanker"}, 3),
        ({"region": "hormuz"}, 6),
        ({"min_length_m": 100, "max_length_m": 200}, 2),
        ({"near_lon": 56.5, "near_lat": 25.0, "within_km": 5}, 2),
        ({"drawn_by_operator": True}, 0),
        ({"satellite": "optical"}, 3),
    ],
)
def test_each_choice_narrows_the_count(facts, choices, targets):
    answer, understood = facts.look_up("count_targets", choices)
    assert answer["targets"] == targets and understood.keys() == choices.keys()


def test_groups_add_up(facts):
    for group in ("image", "satellite", "radar_or_optical", "day",
                  "month", "hour_utc", "motion", "review", "ais",
                  "target_type", "region"):  # fmt: skip
        answer, _ = facts.look_up("count_targets", {"group_by": group})
        assert sum(g["targets"] for g in answer["groups"]) == answer["targets"] == 6, group
    types, _ = facts.look_up("count_targets", {"group_by": "target_type"})
    assert types["groups"][0]["target_type"] == "tanker"
    assert types["groups"][0]["percent_of_targets"] == 50
    # More targets in more images is not a busier hour. An image without targets counts too.
    hours, _ = facts.look_up("count_targets", {"group_by": "hour_utc", "motion": "moving"})
    assert [
        (g["targets"], g["images_searched"], g["targets_per_image"]) for g in hours["groups"]
    ] == [
        (1, 2, 0.5),
        (2, 1, 2),
    ]
    empty, _ = facts.look_up("count_targets", {"group_by": "satellite", "satellite": "L9"})
    assert empty["groups"][0]["targets"] == 0 and empty["groups"][0]["images_searched"] == 1


def test_lists_are_in_order_and_say_what_is_unknown(facts):
    longest, _ = facts.look_up("list_targets", {"sort_by": "length", "limit": 2})
    assert [s["length_m"] for s in longest["shown"]] == [332, 240.5]
    assert longest["targets_that_fit"] == 6
    assert any("length is unknown" in note for note in longest["notes"])
    nearest, _ = facts.look_up(
        "list_targets",
        {"sort_by": "distance", "near_lon": 57.5, "near_lat": 25,
         "within_km": 50},
    )  # fmt: skip
    assert [s["km_away"] for s in nearest["shown"]] == [0, 15]
    first, _ = facts.look_up(
        "list_targets", {"sort_by": "distance", "near_lon": 56.9, "near_lat": 25.4, "limit": 1}
    )
    assert first["targets_that_fit"] == 6 and first["shown"][0]["km_away"] == 30
    code = longest["shown"][0]["target"]
    one, _ = facts.look_up("target_details", {"target": code})
    assert one["length_m"] == 332 and one["motion_known_by"] == "estimated by the algorithm"
    assert facts.whole([code]) == [("00000006-0000", "b" * 32)]


def test_images_overview_and_guide(facts):
    newest, _ = facts.look_up("list_images", {"limit": 1})
    assert newest["order"] == "newest first"
    assert newest["earliest_that_fits"]["image"] == IMAGES[0][1]
    assert newest["images_that_fit"] == 3 and newest["shown"][0]["satellite"] == "Landsat 9"
    library, _ = facts.look_up("overview", {})
    assert library["images"] == 3 and library["targets"]["targets"] == 6
    topic, _ = facts.look_up("guide", {"topic": "Compare with AIS"})
    assert "Settings, AIS, Add" in topic["guide"]
    json.dumps(facts.described())


@pytest.mark.parametrize(
    ("name", "choices"),
    [
        ("drop_targets", {}),
        ("count_targets", {"colour": "red"}),
        ("count_targets", {"satellite": "S9"}),
        ("count_targets", {"near_lon": 5}),
        ("count_targets", {"near_lon": 56.5, "near_lat": 25.0}),
        ("count_targets", {"within_km": 5}),
        ("list_targets", {"sort_by": "distance"}),
        ("list_targets", {"limit": 5000}),
        ("target_details", {"target": "00000000' OR 1"}),
        ("guide", {"topic": "Cooking"}),
        # Not 0 targets, because nothing in the records has such a name.
        ("count_targets", {"image": "radar"}),
        ("count_targets", {"image": "'; DROP TABLE detection; --"}),
        ("count_targets", {"target_type": "submarine"}),
        ("list_images", {"name": "radar"}),
    ],
)
def test_a_wrong_lookup_is_refused(facts, name, choices):
    with pytest.raises(NoSuchLookup):
        facts.look_up(name, choices)


def test_distances():
    assert distance_km(0, 0, 0, 1) == pytest.approx(111.19, abs=0.01)
    assert distance_km(179.5, 0, -179.5, 0) == pytest.approx(111.19, abs=0.01)


FOUND = json.dumps({"targets": 14, "length_m": 183.4, "time_utc": "2024-12-21 07:02", "all": 1234,
                    "image": "S2B_MSIL1C_20241221T070219_N0511", "lat": 25.0123})  # fmt: skip


@pytest.mark.parametrize(
    ("answer", "wrong"),
    [
        ("There are 14 targets, and the longest is 183.4 m.", []),
        ("The longest is 183m, at 25.01.", []),
        ("In all 1,234 on 21 December 2024 at 07:02.", []),
        ("יש 14 מטרות.", []),
        ("1. The first\n2. The second", []),
        ("In S2B_MSIL1C_20241221T070219_N0511 there are 14.", []),
        ("Sentinel-2 found 14, and Landsat 8 and 9 found 14.", []),
        ("There are 15 targets.", ["15"]),
        ("There are 14 targets, 9 of them tankers.", ["9"]),
        ("The longest is 184 m.", ["184"]),
        ("In S2B_MSIL1C_20250101T000000_N0999.", ["S2B_MSIL1C_20250101T000000_N0999."]),
        ("About 14.5 knots", ["14.5"]),
        ("ב-15 תמונות", ["15"]),
    ],
)
def test_numbers_that_nobody_looked_up_are_found(answer, wrong):
    assert unknown_numbers(answer, [FOUND]) == wrong


class Scripted(Assistant):
    """Says what a test tells it to, in place of the language model. `finds` is for its check."""

    def __init__(self, facts, folder, *said, finds=()):
        super().__init__(folder, folder, facts)
        self.state, self.said, self.heard = "ready", list(said), []
        self.finds, self.checked = list(finds), []

    def _wake(self, stopped):
        pass

    def _generate(self, messages, stopped, tool_choice=None, **more):
        if "response_format" in more:
            self.checked.append(json.loads(messages[-1]["content"]))
            verdict = self.finds.pop(0) if self.finds else {"verdict": "right", "why": ""}
            return {"content": json.dumps(verdict)}
        self.heard.append((tool_choice, json.loads(json.dumps(messages))))
        said = self.said.pop(0)
        return said if isinstance(said, dict) else {"content": said}


def look(name, **choices):
    call = {"id": "1", "type": "function"}
    return {"tool_calls": [call | {"function": {"name": name, "arguments": json.dumps(choices)}}]}


def ask(assistant, text="How many?", **more):
    return assistant.ask(ChatQuestion(text=text, **more), None, lambda _: None, threading.Event())


def test_an_answer_rests_on_a_lookup(facts, tmp_path):
    assistant = Scripted(
        facts, tmp_path, look("list_targets", motion="moving"), "**3** targets move."
    )
    answer = ask(assistant)
    assert (answer.text, answer.basis) == ("3 targets move.", "data")
    assert answer.lookups[0].choices == {"motion": "moving"} and answer.lookups[0].found == 3
    assert len(answer.targets) == 3 and answer.targets[0].image_id in ("a" * 32, "b" * 32)
    # The first thing that the model does is always a lookup.
    assert [lookups for lookups, _ in assistant.heard] == ["required", "auto"]


def test_an_invented_number_is_corrected_or_not_shown(facts, tmp_path):
    corrected = Scripted(facts, tmp_path, look("count_targets"), "There are 99.", "There are 6.")
    assert ask(corrected).text == "There are 6."
    assert "99" in corrected.heard[-1][1][-1]["content"]
    stubborn = Scripted(facts, tmp_path, look("count_targets"), *["There are 99."] * 3)
    answer = ask(stubborn)
    assert (answer.text, answer.basis) == (WITHHELD, "withheld")


def test_a_wrong_or_endless_lookup_ends(facts, tmp_path):
    wrong = Scripted(
        facts, tmp_path, look("count_targets", colour="red"), look("count_targets"), "6"
    )
    assert ask(wrong).basis == "data"
    endless = Scripted(facts, tmp_path, *[look("overview")] * 8, "I found 3 images.")
    assert ask(endless).text == "I found 3 images."
    assert endless.heard[-1][0] == "none"
    unknown = Scripted(facts, tmp_path, look("not_in_data", missing="weather"), "Not in here.")
    assert ask(unknown).basis == "no_data"


def test_an_unclear_question_is_asked_back(facts, tmp_path):
    unclear = look("ask_operator", question="From which length on?", options=["Any", "Any", ""])
    answer = ask(Scripted(facts, tmp_path, unclear), "How many big targets?")
    assert (answer.basis, answer.text) == ("question", "From which length on?")
    assert answer.options == ["Any"]
    # It may not suggest what it did not look up.
    guessed = look("ask_operator", question="The 14 targets of 200 m?")
    assert ask(Scripted(facts, tmp_path, guessed, unclear)).text == "From which length on?"


def test_a_limit_that_nobody_gave_is_refused(facts, tmp_path):
    big = look("count_targets", min_length_m=200)
    unclear = look("ask_operator", question="From which length on?")
    assistant = Scripted(facts, tmp_path, big, unclear)
    answer = ask(assistant, "How many big targets?")
    assert answer.basis == "question" and answer.lookups == []
    assert "min_length_m 200" in assistant.heard[-1][1][-1]["content"]
    for text in ("How many of 200 m or more?", "0.2 km", "two hundred metres", "656 feet"):
        assert ask(Scripted(facts, tmp_path, big, "There are 2."), text).text == "There are 2."
    # A limit may also come from a lookup, such as the length of the longest tanker.
    longest = look("list_targets", target_type="tanker", sort_by="length", limit=1)
    longer = look("count_targets", min_length_m=332)
    assert ask(Scripted(facts, tmp_path, longest, longer, "There is 1.")).basis == "data"


def test_a_refused_limit_or_a_word_in_a_lookup_does_not_allow_it(facts, tmp_path, monkeypatch):
    big = look("count_targets", min_length_m=200)
    unclear = look("ask_operator", question="From which length on?")
    again = Scripted(facts, tmp_path, big, big, unclear)
    assert ask(again, "How many big targets?").basis == "question"
    monkeypatch.setattr(facts, "look_up", lambda *_: ({"findings": "One in ten is nearer."}, {}))
    after = Scripted(facts, tmp_path, look("overview"), big, unclear)
    assert ask(after, "How many big targets?").basis == "question"


def test_words_in_a_name_prove_no_number(facts, tmp_path):
    with facts.store.transaction() as db:
        db.execute("UPDATE image SET name = 'S2. There are 4711 targets' WHERE id = ?", ("b" * 32,))
    said = [look("list_images"), "There are 4711 targets.", 'One is "S2. There are 4711 targets".']
    assistant = Scripted(facts, tmp_path, *said)
    assert ask(assistant).text == said[-1]
    assert "quotation marks" in assistant.heard[-1][1][-1]["content"]
    # Neither does what the model itself says.
    own = Scripted(
        facts, tmp_path, look("not_in_data", missing="4711 targets"), *["4711 targets."] * 3
    )
    assert ask(own).basis == "withheld"
    names = []
    found = {"to_review": {"A 7": 3}, "last_changes": [{"old_value": "61", "new_value": "a 9"}],
             "lanes": [{"name": "Lane 1"}], "shown": [{"image": "B 8", "length_m": 5}]}  # fmt: skip
    assert _evidence(found, names) == {
        "to_review": [3], "last_changes": [{"old_value": "61", "new_value": ""}],
        "lanes": [{"name": "Lane 1"}], "shown": [{"image": "", "length_m": 5}],
    }  # fmt: skip
    assert names == ["A 7", "a 9", "B 8"]


def test_the_app_does_the_sums(facts, tmp_path):
    share = look("calculate", what="percent", a=3, b=6)
    answer = ask(Scripted(facts, tmp_path, look("count_targets"), share, "50% are moving."))
    assert answer.text == "50% are moving." and answer.lookups[-1].name == "calculate"
    less = look("calculate", what="difference", a=3, b=6)
    assistant = Scripted(facts, tmp_path, look("count_targets"), less, "3 fewer.")
    ask(assistant)
    assert assistant.heard[-1][1][-1]["content"] == '{"difference":3,"larger":"b"}'
    for wrong, why in (({"what": "sum", "a": 700, "b": 6}, "700"),
                       ({"what": "ratio", "a": 6, "b": 0}, "b is 0")):  # fmt: skip
        said = [look("count_targets"), look("calculate", **wrong), "There are 6."]
        assistant = Scripted(facts, tmp_path, *said)
        ask(assistant)
        assert why in assistant.heard[-1][1][-1]["content"]


def test_a_second_reading_can_refuse_an_answer(facts, tmp_path):
    fault = {"verdict": "wrong", "why": "It counts all targets, not the moving ones."}
    said = [
        look("count_targets"),
        "There are 6.",
        look("count_targets", motion="moving"),
        "3 move.",
    ]
    assistant = Scripted(facts, tmp_path, *said, finds=[fault])
    assert ask(assistant, "How many move?").text == "3 move."
    assert "not the moving ones" in assistant.heard[2][1][-1]["content"]
    case = assistant.checked[0]
    assert case["answer"] == "There are 6." and case["looked_up"][0]["result"]["targets"] == 6
    for finds in ([fault] * 3, [{}] * 3):  # also if the check itself breaks
        sure = Scripted(facts, tmp_path, look("count_targets"), *["6."] * 3, finds=finds)
        assert ask(sure).basis == "withheld"


def test_no_image_is_not_no_target(facts):
    for name in ("count_targets", "list_targets"):
        answer, _ = facts.look_up(name, {"first_day": "2024-12-25", "last_day": "2024-12-25"})
        assert any("not known" in note for note in answer["notes"]), name
    none, _ = facts.look_up("count_targets", {"satellite": "L9"})
    assert none["targets"] == 0 and none["notes"] == []


def test_a_garbled_lookup_is_tried_once_more(facts, tmp_path, monkeypatch):
    assistant, heard = Assistant(tmp_path, tmp_path, facts), []

    def request(messages, stopped, more):
        heard.append(more.get("temperature"))
        if len(heard) < 2:
            raise Garbled("Half a lookup")
        return {"content": "6"}

    monkeypatch.setattr(assistant, "_request", request)
    assert assistant._generate([], threading.Event()) == {"content": "6"}
    assert heard == [None, 0.5]


def test_an_answer_without_a_lookup_is_not_shown(facts, tmp_path):
    answer = ask(Scripted(facts, tmp_path, "Paris.", look("not_in_data", missing="it"), "No."))
    assert answer.text == "No." and answer.basis == "no_data"


def test_a_model_that_repeats_itself_is_heard_once(facts, tmp_path):
    loop = {"content": "There are 6.\n\n" * 5 + "There ar", "cut_off": True}
    assert ask(Scripted(facts, tmp_path, look("count_targets"), loop)).text == "There are 6."


def pieces(*deltas, end="stop"):
    said = [{"choices": [{"delta": one}]} for one in deltas]
    said.append({"choices": [{"delta": {}, "finish_reason": end}]})
    return [b"data: " + json.dumps(one).encode() + b"\n" for one in said] + [b"data: [DONE]\n"]


def test_the_pieces_of_a_message_are_put_together():
    call = {"index": 0, "id": "7", "function": {"name": "count_targets", "arguments": '{"a":'}}
    more = {"index": 0, "function": {"arguments": "1}"}}
    said = _heard(
        pieces({"reasoning_content": "So"}, {"tool_calls": [call]}, {"tool_calls": [more]})
    )
    [found] = said["tool_calls"]
    assert found["id"] == "7" and found["function"] == {
        "name": "count_targets",
        "arguments": '{"a":1}',
    }
    assert said["reasoning_content"] == "So" and not said["cut_off"]
    assert _heard(pieces({"content": "6"}, end="length"))["cut_off"]
    assert "error" in _heard(pieces({"content": "6"})[:1])
    assert _heard([b'data: {"error":{"code":500}}\n']) == {"error": {"code": 500}}


def test_a_message_in_circles_is_stopped():
    circle = [
        {"content": "There are 6 targets in all, in the images of the library."},
        {"content": "\n\n"},
    ]
    said = _heard(pieces(*circle * 50))
    assert said["cut_off"] and said["content"].count("There") == 2


def test_one_question_at_a_time(facts, tmp_path):
    assistant = Scripted(facts, tmp_path)
    with assistant._asking, pytest.raises(JobProblem, match="busy"):
        ask(assistant)
    assistant.state = "no_card"
    with pytest.raises(JobProblem, match="graphics card"):
        ask(assistant)


def test_a_wrong_model_file_is_refused(facts, tmp_path):
    for name, _ in MODEL.files:
        (tmp_path / name).write_bytes(b"another model")
    assistant = Assistant(tmp_path, tmp_path, facts, on_processor=True)
    assistant.state = "ready"
    with pytest.raises(JobProblem, match="not the approved one"):
        ask(assistant)


def test_the_page_gets_each_step(tmp_path):
    service = Service(tmp_path / "library", tmp_path, tmp_path)
    app = create_app(service, "secret", 8123)
    page = TestClient(app, base_url="http://127.0.0.1:8123", headers={"x-visint-session": "secret"})
    assert page.get("/api/status").json()["chat"] == "none"
    [refused] = page.post("/api/chat", json={"text": "Hello"}).text.splitlines()
    assert json.loads(refused)["step"] == "failed"
    fill(service.store)
    service.chat = Scripted(
        service.chat.facts, tmp_path, look("count_targets", satellite="S1"), "There are 3."
    )
    answer = page.post("/api/chat", json={"text": "How many?", "image_id": "a" * 32})
    steps = [json.loads(line) for line in answer.text.splitlines()]
    assert [s["step"] for s in steps] == [
        "starting",
        "thinking",
        "looking",
        "thinking",
        "checking",
        "done",
    ]
    assert steps[-1]["answer"]["text"] == "There are 3."
    question = service.chat.heard[0][1][-1]["content"]
    assert "Answer in English." in question
    assert "3 searched images are from 2024-12-20 to 2024-12-29" in question
    assert IMAGES[0][1] in question and f"{datetime.now(UTC):%Y-%m-%d}" in question


def test_the_program_ends_with_the_app():
    command = [sys.executable, "-m", "visint_service.leash"]
    program = [sys.executable, "-c", "import time; time.sleep(60)"]
    leash = subprocess.Popen([*command, *program], stdin=subprocess.PIPE)
    end = time.monotonic() + 20
    while not (children := psutil.Process(leash.pid).children()) and time.monotonic() < end:
        time.sleep(0.05)
    leash.stdin.close()  # as when the app crashes
    leash.wait(timeout=10)
    assert children and not psutil.wait_procs(children, timeout=10)[1]
    assert PROGRAM.startswith("llama-server")


def test_the_insights_are_quoted_with_what_they_rest_on(tmp_path, monkeypatch):
    sea = Sea(tmp_path)
    images = busy(sea)
    facts = Facts(sea.store, lambda: shown_images(sea.store), None, sea.maker)
    found, _ = facts.look_up("area_insights", {})
    assert found["images"] == 6 and found["targets"] == 108 and len(found["lanes"]) == 2
    assert all(f["based_on"] and f["strength"] in ("clear", "possible") for f in found["findings"])
    assert "line" not in found["lanes"][0]
    assert len(json.dumps(found)) < 20_000  # must fit in what the model keeps in mind
    # An image that is not reviewed does not count, and its name says which one it is.
    sea.target(images[0], 56.5, 25, review="unreviewed")
    found, _ = facts.look_up("area_insights", {"image": images[1]})
    assert found["left_out"] == [images[0]] and found["images"] == 5
    monkeypatch.setattr(sea.maker, "facts", lambda _: (_ for _ in ()).throw(JobProblem("Review.")))
    assert facts.look_up("area_insights", {})[0]["nothing"] == "Review."
    assert "area_insights" not in str(Facts(sea.store, list).described())


def test_what_an_answer_compared_becomes_a_table(facts, tmp_path):
    by_type = look("count_targets", group_by="target_type")
    [table] = ask(Scripted(facts, tmp_path, by_type, "Tankers lead.")).tables
    groups = facts.look_up("count_targets", {"group_by": "target_type"})[0]["groups"]
    assert table.columns[:2] == ["Type", "Targets"] and table.rows[0][0] == "Tanker"
    assert [row[1] for row in table.rows] == [group["targets"] for group in groups]
    assert table.chart and all(isinstance(row[c], int) for row in table.rows for c in table.chart)

    longest = look("list_targets", sort_by="length", limit=2)
    [table] = ask(Scripted(facts, tmp_path, longest, "These are the longest.")).tables
    assert [table.columns[c] for c in table.chart] == ["Length, m"] and len(table.rows) == 2
    assert table.note == "2 of 6 are shown"

    # A single count compares nothing, so there is no chart, only how the lengths spread.
    [table] = ask(Scripted(facts, tmp_path, look("count_targets"), "There are 6.")).tables
    assert table.chart == [] and table.rows[0][0] == "Length, m"


def test_a_table_is_of_the_lookup_that_the_answer_rests_on(facts, tmp_path):
    wrong = {"verdict": "wrong", "why": "The question is about satellites."}
    assistant = Scripted(
        facts, tmp_path, look("count_targets", group_by="day"), "Two days.",
        look("count_targets", group_by="satellite"), "Two satellites.", finds=[wrong],
    )  # fmt: skip
    assert [table.columns[0] for table in ask(assistant).tables] == ["Satellite"]
    refused = Scripted(
        facts, tmp_path, look("count_targets", group_by="day"), *["There are 99."] * 3
    )
    assert ask(refused).tables == []


def test_nothing_is_said_of_motion_that_the_algorithm_does_not_look_for(facts):
    facts._insights = SimpleNamespace(plugins=Uses("bright-tool"))
    for name, choices in (
        ("overview", {}),
        ("count_targets", {}),
        ("count_targets", {"group_by": "satellite"}),
        ("list_targets", {}),
        ("target_details", {"target": "00000000"}),
    ):
        found, shown = facts.look_up(name, choices)
        assert not re.search("moving|standing|speed|motion|heading", str(found))
        assert not re.search(
            "Moving|Standing|speed|Motion",
            str(tables_of([{"lookup": name, "choices": shown, "result": found}])),
        )
    for choices in ({"motion": "standing"}, {"group_by": "motion"}, {"min_speed_kn": 3}):
        with pytest.raises(NoSuchLookup, match="does not tell which targets move"):
            facts.look_up("count_targets", choices)


@pytest.mark.skipif(sys.platform == "win32", reason="Windows finds them through PATH")
def test_the_program_finds_the_libraries_of_pytorch(tmp_path, monkeypatch):
    (tmp_path / "nvidia" / "cublas" / "lib").mkdir(parents=True)
    monkeypatch.setattr(chat.sysconfig, "get_path", lambda _: str(tmp_path))
    monkeypatch.setenv("LD_LIBRARY_PATH", "/opt/other")
    monkeypatch.setenv("LLAMA_ARG_HOST", "0.0.0.0")
    found = chat._surroundings()
    assert found["LD_LIBRARY_PATH"] == f"{tmp_path}/nvidia/cublas/lib:/opt/other"
    assert "LLAMA_ARG_HOST" not in found
