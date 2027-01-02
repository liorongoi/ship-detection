"""Jobs that work by themselves, with real workers and a made-up online archive."""

import json
import shutil
import sqlite3
import threading
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from visint_contracts.api import (
    Download,
    FoundImage,
    GroupChoice,
    JobAction,
    WorkflowAction,
    WorkflowPlan,
    WorkflowRequest,
)
from visint_service import backup, catalog, search, sources, workflows
from visint_service.folders import products_in
from visint_service.jobs import JobProblem
from visint_service.language import told
from visint_service.sources import NOTES
from visint_service.store import Store

from .conftest import large_sentinel2
from .test_language import english
from .test_queue import Bench, wait

# Around the made-up images of conftest.py, and far away from them.
HERE = [[50.0, 15.2], [50.3, 15.2], [50.3, 15.4], [50.0, 15.4], [50.0, 15.2]]
AWAY = [[10.0, 50.0], [11.0, 50.0], [11.0, 51.0], [10.0, 51.0], [10.0, 50.0]]


@pytest.fixture
def bench(tmp_path, monkeypatch):
    monkeypatch.setattr(sources, "SETTLE_S", 0)
    monkeypatch.setattr(workflows, "TURN_S", 0.05)
    bench = Bench(tmp_path / "library")
    yield bench
    bench.service.close()


@pytest.fixture
def watched(tmp_path):
    folder = tmp_path / "incoming"
    folder.mkdir()
    return folder


def area(ring):
    return {"type": "Polygon", "coordinates": [ring]}


def begin(bench, name="Port", **plan):
    plan = {"mode": "folder", "source": "folder"} | plan
    request = WorkflowRequest(group=GroupChoice(name=name), plan=WorkflowPlan(**plan))
    return bench.service.workflows.add(request).id


def one(bench, number):
    return next(w for w in bench.service.workflows.all() if w.id == number)


def looked(bench, number):
    return wait(lambda: one(bench, number).looked_utc)


def states(bench, number):
    return {Path(i.key).name: i.state for i in bench.service.workflows.items(number)}


def check(bench, number):
    bench.service.workflows.act(number, WorkflowAction.CHECK)


def test_a_folder_is_watched(bench, watched):
    large_sentinel2(watched, 20)
    number = begin(bench, folder=str(watched))
    looked(bench, number)
    assert one(bench, number).counts.waiting == 0, "what was there before is left alone"

    new = large_sentinel2(watched, 21)
    (watched / "flight.mp4").write_bytes(b"x")
    (watched / "readme.txt").write_text("x")
    check(bench, number)
    wait(lambda: one(bench, number).counts.done == 1)
    wait(lambda: states(bench, number) == {new.name: "done", "flight.mp4": "skipped"})
    counts = one(bench, number).counts
    assert (counts.unseen, counts.targets) == (1, 6)
    assert bench.image().group_id == number and new.exists()

    bench.service.workflows.act(number, WorkflowAction.SEEN)
    assert one(bench, number).counts.unseen == 0
    check(bench, number)
    wait(lambda: not one(bench, number).looking)
    assert len(bench.service.jobs.jobs()) == 1, "no image is searched twice"


def test_an_unfinished_copy_waits(bench, watched, monkeypatch):
    number = begin(bench, folder=str(watched))
    looked(bench, number)
    sizes = iter(["1", "2", "3"])
    monkeypatch.setattr(sources, "signature", lambda path: next(sizes, "3"))
    new = large_sentinel2(watched, 21)
    seen = []
    inspect = sources.inspect
    monkeypatch.setattr(
        sources, "inspect", lambda *a: seen.append(next(sizes, None)) or inspect(*a)
    )
    check(bench, number)
    wait(lambda: states(bench, number) == {new.name: "done"})
    assert seen == [None], "it was opened only when it no longer changed"


def test_a_damaged_file_fails_and_a_new_copy_of_it_is_taken(bench, watched, monkeypatch):
    monkeypatch.setattr(sources.Folder, "tries", 1)
    bad = watched / "image.zip"
    bad.write_bytes(b"PK")
    number = begin(bench, folder=str(watched), existing=True)
    wait(lambda: states(bench, number) == {"image.zip": "failed"})
    good = large_sentinel2(watched.parent / "made", 21)
    shutil.make_archive(str(bad.with_suffix("")), "zip", good.parent, good.name)
    check(bench, number)
    wait(lambda: states(bench, number) == {"image.zip": "done"})


@pytest.mark.parametrize(
    ("plan", "why"),
    [
        ({"start": datetime(2024, 12, 22)}, "early"),
        ({"until": datetime(2024, 12, 20)}, "late"),
        ({"area": area(AWAY)}, "cover"),
        ({"optical": False}, "kind"),
    ],
)
def test_the_past_of_a_local_archive_is_searched_as_asked(bench, watched, plan, why):
    image = large_sentinel2(watched / "2024" / "12", 21)
    number = begin(bench, mode="history", folder=str(watched), **plan)
    wait(lambda: one(bench, number).state == "ended")
    [item] = bench.service.workflows.items(number)
    assert (item.state, item.note) == ("skipped", NOTES[why])
    assert not bench.service.library.images()
    # With another search the same image gets another chance.
    plan = WorkflowPlan(mode="history", source="folder", folder=str(watched), area=area(HERE))
    bench.service.workflows.change(number, plan)
    wait(lambda: states(bench, number) == {image.name: "done"})
    assert wait(lambda: one(bench, number).state == "ended")


def test_what_another_job_holds_stays_there(bench, watched):
    image = large_sentinel2(watched, 21)
    [number] = bench.add(image)
    bench.service.groups.move([number], GroupChoice(name="Other"))
    mine = begin(bench, mode="history", folder=str(watched))
    wait(lambda: one(bench, mine).state == "ended")
    assert states(bench, mine) == {image.name: "skipped"}
    assert bench.image().group_id != mine


def test_it_goes_on_after_the_app_was_closed(bench, watched):
    bench.slow(0.25)
    new = large_sentinel2(watched, 21)
    number = begin(bench, folder=str(watched), existing=True)
    wait(lambda: states(bench, number) == {new.name: "searching"})
    bench.service.close()
    bench.open()
    wait(lambda: states(bench, number) == {new.name: "done"})


def test_pause_and_the_end(bench, watched):
    number = begin(bench, folder=str(watched))
    looked(bench, number)
    bench.service.workflows.act(number, WorkflowAction.PAUSE)
    large_sentinel2(watched, 21)
    with bench.service.store.transaction() as db:
        db.execute("UPDATE workflow SET next_utc = '2020-01-01T00:00:00Z'")
    threading.Event().wait(0.5)
    assert states(bench, number) == {}
    plan = one(bench, number).plan
    soon = datetime.now(UTC) + timedelta(seconds=1)
    bench.service.workflows.change(number, plan.model_copy(update={"until": soon}))
    wait(lambda: one(bench, number).state == "ended")
    assert one(bench, number).counts.done == 1, "what came during the pause was still taken"


def test_a_folder_that_is_gone_is_told_and_tried_again(bench, watched):
    number = begin(bench, folder=str(watched))
    looked(bench, number)
    watched.rename(watched.with_name("away"))
    with bench.service.store.transaction() as db:
        db.execute("UPDATE workflow SET next_utc = '2020-01-01T00:00:00Z'")
    assert "cannot be reached" in wait(lambda: one(bench, number).problem)
    assert one(bench, number).state == "active"


@pytest.mark.parametrize(
    ("plan", "words"),
    [
        ({"folder": "/nowhere"}, "cannot be reached"),
        ({"source": "online", "mode": "monitor"}, "Choose the area"),
        ({"source": "online", "mode": "history", "area": area(HERE)}, "first date"),
        ({"source": "online", "mode": "monitor", "area": area(HERE), "minutes": 5}, "15 minutes"),
        ({"radar": False, "optical": False}, "cannot read"),
        ({"georegister": True}, "needs the coastline"),
    ],
)
def test_what_cannot_work_is_refused(bench, watched, plan, words):
    with pytest.raises(JobProblem, match=words):
        begin(bench, **{"folder": str(watched)} | plan)
    assert not bench.service.groups.all(), "no empty job is left behind"


class Geo:
    def __init__(self, answers):
        self.answers, self.asked = iter(answers), []

    def problem(self):
        return None

    def start(self, image_id, options):
        self.asked.append((image_id, options))

    def state(self, image_id):
        return next(self.answers)


@pytest.mark.parametrize("ends", ["done", "failed"])
def test_geo_registration_comes_before_the_search(bench, watched, ends):
    geo = bench.service.workflows.geo = Geo([("running", None), (ends, "Moved 14 m.")])
    large_sentinel2(watched, 21)
    options = {"reference": "a"}
    number = begin(
        bench, folder=str(watched), existing=True, georegister=True, georegister_options=options
    )
    wait(lambda: one(bench, number).counts.done == 1)
    assert geo.asked == [(bench.image().id, options)]
    [item] = bench.service.workflows.items(number)
    assert item.note == ("Moved 14 m." if ends == "done" else "Not geo-registered. Moved 14 m.")


def test_the_page_opens_only_if_nobody_has_it(bench, watched, monkeypatch):
    monkeypatch.setattr(workflows, "AWAY_S", 0)
    opened = []
    bench.service.workflows.open_page = lambda: opened.append(1)
    bench.service.workflows.page_opened()
    large_sentinel2(watched, 21)
    number = begin(bench, folder=str(watched), existing=True)
    wait(lambda: one(bench, number).counts.unseen == 1)
    threading.Event().wait(0.3)
    assert not opened
    bench.service.workflows.page_closed()
    wait(lambda: opened)
    threading.Event().wait(0.3)
    assert opened == [1]


# ---- an online archive ----


class Archive:
    """Stands in for the catalogue and the downloads. What is fetched is a made-up product."""

    def __init__(self, bench, folder, monkeypatch):
        self.bench, self.folder = bench, folder
        self.offers, self.asked, self.list = [], [], {}
        self.broken, self.slow, self.removed = set(), set(), []
        bench.service.internet.switch(True)
        monkeypatch.setattr(search, "every", self.every)
        monkeypatch.setattr(search, "earlier", lambda *_: None)
        for name in ("add", "remove", "all"):
            monkeypatch.setattr(bench.service.downloads, name, getattr(self, name))

    def offer(self, day, covered=1.0, cloud=3.0):
        image = FoundImage(
            id=f"S2B_MSIL2A_202412{day}T070219_R063_T39PVS_202412{day}T101010", satellite="S2",
            time_utc=f"2024-12-{day}T07:02:19Z", cloud=cloud, footprint={}, covered=covered,
            in_library=False,
        )  # fmt: skip
        self.offers.append(image)
        return image.id

    def every(self, internet, area, satellites, start, end, most_cloud):
        self.asked.append((start, end))
        return [o for o in self.offers if o.cloud <= most_cloud]

    def add(self, numbers):
        if not self.bench.service.internet.on:
            raise JobProblem("off")
        begun = [number for number in numbers if number not in self.list]
        for number in numbers:
            self.list[number] = Download(
                id=number, name=number, state="queued", progress=0, megabytes=None, error=None
            )
            if number in self.slow:
                continue
            if number in self.broken:
                self.list[number].state = "failed"
                self.list[
                    number
                ].error = "The download broke off. Try again; it goes on where it stopped."
                continue
            product = large_sentinel2(self.folder / number, int(number[17:19]))
            [answer] = self.bench.service.library.take([product])
            assert answer.image
            del self.list[number]
        return begun

    def remove(self, number):
        self.removed.append(number)
        self.list.pop(number, None)

    def all(self):
        return list(self.list.values())


@pytest.fixture
def archive(bench, tmp_path, monkeypatch):
    return Archive(bench, tmp_path / "online", monkeypatch)


ONLINE = {"source": "online", "area": area(HERE), "minutes": 60, "least_cover": 50}


def test_a_monitor_takes_only_what_enters_the_archive(bench, archive):
    archive.offer(20)
    number = begin(bench, mode="monitor", **ONLINE)
    looked(bench, number)
    assert one(bench, number).counts.waiting == 0
    # Taken before the workflow began, but new in the archive.
    late, _ = archive.offer(19), archive.offer(18, covered=0.3)
    check(bench, number)
    wait(lambda: states(bench, number) == {late: "done"})
    assert one(bench, number).state == "active"


def test_a_hybrid_begins_in_the_past_and_goes_on(bench, archive):
    old = archive.offer(20)
    start = datetime(2024, 12, 1, tzinfo=UTC)
    number = begin(bench, mode="hybrid", start=start, **ONLINE)
    wait(lambda: states(bench, number) == {old: "done"})
    assert archive.asked[0][0] == start
    new = archive.offer(21)
    check(bench, number)
    wait(lambda: states(bench, number) == {old: "done", new: "done"})
    assert archive.asked[-1][0] > datetime.now(UTC) - timedelta(days=11), "not all over again"
    assert one(bench, number).state == "active"


def test_a_broken_download_is_tried_again_and_then_given_up(bench, archive, monkeypatch):
    monkeypatch.setattr(sources.OnlineArchive, "tries", 2)
    number_of_image = archive.offer(20)
    archive.broken.add(number_of_image)
    number = begin(bench, mode="history", start=datetime(2024, 12, 1), **ONLINE)

    def item():
        return next(iter(bench.service.workflows.items(number)), None)

    wait(lambda: item() and item().state == "found" and item().note)
    with bench.service.store.transaction() as db:
        db.execute("UPDATE workflow_item SET after_utc = NULL")
    wait(lambda: item().state == "failed")
    assert not archive.list
    wait(lambda: one(bench, number).state == "ended")
    assert one(bench, number).counts.unseen == 1, "the operator hears of a failure too"


def test_every_image_is_found_when_one_answer_cannot_hold_them(monkeypatch):
    monkeypatch.setattr(search, "MOST", 10)
    first = datetime(2026, 1, 1, tzinfo=UTC)
    all_of_them = [first + timedelta(hours=7 * n) for n in range(100)]

    class Catalogue:
        def json(self, url, question):
            since, to = (datetime.fromisoformat(w) for w in question["datetime"].split("/"))
            fits = [m for m in reversed(all_of_them) if since <= m <= to][: question["limit"]]
            return {
                "features": [
                    {
                        "id": f"S2B_{m:%Y%m%dT%H}",
                        "properties": {"datetime": m.isoformat(), "eo:cloud_cover": 1},
                        "geometry": area(HERE),
                        "assets": {},
                    }
                    for m in fits
                ]
            }

    found = search.every(
        Catalogue(), area(HERE), ["S2"], first, first + timedelta(days=60), most_cloud=50
    )
    assert [f.time_utc for f in found] == all_of_them
    monkeypatch.setattr(search, "MOST_AT_ALL", 50)
    with pytest.raises(JobProblem, match="shorter time"):
        search.every(Catalogue(), area(HERE), ["S2"], first, first + timedelta(days=60), 50)


# ---- what the code review of the first version found ----


def sql(bench, words, *values):
    with bench.service.store.transaction() as db:
        return db.execute(words, values).fetchall()


def settled(bench, number, seconds=0.6):
    """The states again after some turns, in which nothing may change any more."""
    before = [i.model_dump() for i in bench.service.workflows.items(number)]
    threading.Event().wait(seconds)
    assert [i.model_dump() for i in bench.service.workflows.items(number)] == before
    return states(bench, number)


def test_an_older_run_says_nothing_about_a_new_one_that_failed(bench, watched):
    bench.slow(0.25)
    image = large_sentinel2(watched, 21)
    [image_id] = bench.add(image)
    [first] = bench.begin(image_id)
    bench.until(first, "done")
    number = begin(bench, mode="history", folder=str(watched))
    wait(lambda: states(bench, number) == {image.name: "searching"})
    newest = max(bench.service.jobs.jobs(), key=lambda job: job.position)
    bench.service.jobs.act(newest.id, JobAction.STOP)
    wait(lambda: states(bench, number) == {image.name: "failed"})
    assert settled(bench, number) == {image.name: "failed"}
    # The workflow has ended, and Try again still counts.
    wait(lambda: one(bench, number).state == "ended")
    bench.service.jobs.act(newest.id, JobAction.RETRY)
    wait(lambda: states(bench, number) == {image.name: "done"})
    assert one(bench, number).counts.targets == 6


def test_without_the_internet_the_images_wait(bench, archive):
    archive.slow = {archive.offer(day) for day in (17, 18, 19, 20)}
    number = begin(bench, mode="history", start=datetime(2024, 12, 1), **ONLINE)
    wait(lambda: sorted(states(bench, number).values()) == ["fetching"] * 2 + ["found"] * 2)
    bench.service.internet.switch(False)
    done = list(archive.list)
    for name in done:
        bench.service.library.take([large_sentinel2(archive.folder / name, int(name[17:19]))])
        archive.list.pop(name)
    wait(lambda: one(bench, number).counts.done == 2)
    assert sorted(settled(bench, number).values()) == ["done"] * 2 + ["found"] * 2
    archive.slow = set()
    bench.service.internet.switch(True)
    wait(lambda: one(bench, number).counts.done == 4)


def test_other_wishes_do_not_make_new_images_old(bench, archive):
    archive.offer(18), archive.offer(17, cloud=55.0)
    number = begin(bench, mode="monitor", most_cloud=40, **ONLINE)
    looked(bench, number)
    archive.slow = {archive.offer(day) for day in (19, 20, 21)}
    check(bench, number)
    wait(lambda: sorted(states(bench, number).values()) == ["fetching", "fetching", "found"])
    cloudy = archive.offer(22, cloud=55.0)
    plan = one(bench, number).plan.model_copy(update={"most_cloud": 60})
    bench.service.workflows.change(number, plan)
    wait(lambda: len(states(bench, number)) == 4)
    assert set(states(bench, number)) == archive.slow | {cloudy}, "what was there stays old"
    oldest = datetime(2024, 12, 21, 7, 2, 19, tzinfo=UTC)  # 19 and 20 are being fetched
    assert archive.asked[-1][0] == oldest, "what is older was there when it began"


def test_another_place_is_watched_from_the_beginning(bench, archive, watched):
    archive.slow = {archive.offer(20)}
    number = begin(bench, mode="hybrid", start=datetime(2024, 12, 1), **ONLINE)
    wait(lambda: one(bench, number).counts.waiting == 1)
    large_sentinel2(watched, 21)
    plan = WorkflowPlan(mode="folder", source="folder", folder=str(watched))
    bench.service.workflows.change(number, plan)
    assert archive.removed == list(archive.slow), "its download is not wanted any more"
    wait(lambda: one(bench, number).looked_utc)
    assert states(bench, number) == {}


def test_two_jobs_do_not_take_an_image_from_each_other(bench, watched):
    image = large_sentinel2(watched, 21)
    plans = [
        {"mode": "history", "folder": str(watched), "area": area(HERE)},
        {"mode": "history", "folder": str(watched)},
    ]
    numbers = [begin(bench, name, **plan) for name, plan in zip(("A", "B"), plans, strict=True)]
    wait(lambda: all(one(bench, n).state == "ended" for n in numbers))
    assert sorted(states(bench, n)[image.name] for n in numbers) == ["done", "skipped"]
    [winner] = [n for n in numbers if states(bench, n)[image.name] == "done"]
    assert bench.image().group_id == winner
    assert len(bench.service.jobs.jobs()) == 1


def test_a_lost_drive_costs_no_image(bench, watched, monkeypatch):
    waiting = large_sentinel2(watched, 21)
    monkeypatch.setattr(
        sources, "inspect", lambda paths, _: [{"path": str(paths[0]), "problem": "x"}]
    )
    number = begin(bench, mode="history", folder=str(watched))
    # The first try has ended, so that it writes nothing after the folder is gone.
    wait(lambda: [i.note for i in bench.service.workflows.items(number)] == ["x"])
    watched.rename(watched.with_name("away"))
    sql(bench, "UPDATE workflow_item SET after_utc = NULL, tries = 0, state = 'found'")
    assert settled(bench, number) == {waiting.name: "found"}
    monkeypatch.undo()
    watched.with_name("away").rename(watched)
    wait(lambda: states(bench, number) == {waiting.name: "done"})


def test_a_file_that_was_taken_away_is_forgotten(bench, watched, monkeypatch):
    monkeypatch.setattr(sources, "SETTLE_S", 3600)  # it stays in this state
    image = large_sentinel2(watched, 21)
    number = begin(bench, mode="history", folder=str(watched))
    wait(lambda: states(bench, number) == {image.name: "arriving"})
    shutil.rmtree(image)
    monkeypatch.setattr(sources, "SETTLE_S", 0)
    wait(lambda: one(bench, number).state == "ended")
    assert states(bench, number) == {}


def test_a_later_end_brings_back_what_was_too_late(bench, watched):
    image = large_sentinel2(watched, 21)
    number = begin(bench, mode="history", folder=str(watched), until=datetime(2024, 12, 20))
    wait(lambda: one(bench, number).state == "ended")
    assert states(bench, number) == {image.name: "skipped"}
    plan = one(bench, number).plan.model_copy(update={"until": datetime(2024, 12, 31)})
    bench.service.workflows.change(number, plan)
    wait(lambda: states(bench, number) == {image.name: "done"})


def test_a_count_does_not_look_into_the_future(bench, archive):
    until = datetime.now(UTC) + timedelta(days=30)
    plan = WorkflowPlan(mode="monitor", until=until, **ONLINE)
    bench.service.workflows.preview(plan)
    start, end = archive.asked[-1]
    assert end <= datetime.now(UTC) and timedelta(days=29) < end - start < timedelta(days=31)


def test_runs_go_on_with_their_job(bench, watched):
    bench.slow(0.25)
    image = large_sentinel2(watched, 21)
    number = begin(bench, folder=str(watched), existing=True)
    wait(lambda: states(bench, number) == {image.name: "searching"})
    bench.service.workflows.act(number, WorkflowAction.PAUSE)
    bench.service.close()
    bench.open()
    [run] = bench.service.jobs.jobs()
    if run.state != "done":  # else it was faster than the end of the app
        assert run.state == "paused"
    bench.service.workflows.act(number, WorkflowAction.RESUME)
    wait(lambda: states(bench, number) == {image.name: "done"})


@pytest.mark.parametrize("way", ["workflow", "group"])
def test_a_deleted_workflow_ends_its_downloads(bench, archive, way):
    both, mine = archive.offer(20), archive.offer(21)
    archive.slow = {both, mine}
    start = datetime(2024, 12, 1)
    number = begin(bench, "A", mode="history", start=start, **ONLINE)
    wait(lambda: len(archive.list) == 2)
    archive.offers.pop()
    other = begin(bench, "B", mode="history", start=start, **ONLINE)
    wait(lambda: states(bench, other) == {both: "fetching"})
    if way == "group":
        bench.service.groups.delete(number, "images")
    else:
        bench.service.workflows.remove(number)
    assert archive.removed == [mine]
    assert [w.id for w in bench.service.workflows.all()] == [other]


def test_one_bad_workflow_does_not_hold_up_the_others(bench, watched, archive):
    with pytest.raises(JobProblem, match="1970 and 2100"):
        begin(bench, "Never", mode="monitor", until=datetime(9999, 12, 31), **ONLINE)
    bad = begin(bench, "Bad", mode="monitor", **ONLINE)
    looked(bench, bad)
    sql(bench, "UPDATE workflow SET plan = '{}', next_utc = '2020-01-01T00:00:00Z'")
    row = wait(lambda: sql(bench, "SELECT * FROM workflow WHERE problem IS NOT NULL"))[0]
    assert row["problem"].startswith("This did not work") and row["next_utc"] > "2021"
    sql(bench, "DELETE FROM workflow")


def test_a_restored_job_finds_again_what_was_under_way(bench, archive, tmp_path):
    archive.slow = {archive.offer(20)}
    number = begin(bench, mode="hybrid", start=datetime(2024, 1, 1), **ONLINE)
    wait(lambda: one(bench, number).counts.waiting == 1)
    file = tmp_path / "a.plusbackup"
    backup.make(bench.service.store, bench.folder, file, False)
    service = bench.service
    backup.prepare(bench.folder, file, service.plugins.now, service.library.worker, service.try_out)
    service.close()
    bench.open()
    assert one(bench, number).looked_utc is None, "the next look begins at the first date again"
    assert states(bench, number) == {}


def test_what_was_there_is_searched_when_it_is_asked_for_later(bench, watched):
    image = large_sentinel2(watched, 21)
    number = begin(bench, folder=str(watched))
    looked(bench, number)
    plan = one(bench, number).plan.model_copy(update={"existing": True})
    bench.service.workflows.change(number, plan)
    wait(lambda: states(bench, number) == {image.name: "done"})


def test_what_the_operator_cancelled_stays_cancelled(bench, archive):
    number = begin(bench, mode="monitor", **ONLINE)
    looked(bench, number)
    name = archive.offer(20)
    archive.slow = {name}
    check(bench, number)
    wait(lambda: states(bench, number) == {name: "fetching"})
    del archive.list[name]
    wait(lambda: states(bench, number) == {name: "skipped"})
    plan = one(bench, number).plan.model_copy(update={"most_cloud": 90})
    times = len(archive.asked)
    bench.service.workflows.change(number, plan)
    wait(lambda: len(archive.asked) > times and not one(bench, number).looking)
    assert settled(bench, number) == {name: "skipped"}


def test_downloads_that_others_wait_for_go_on(bench, archive):
    by_hand, helper = archive.offer(20), archive.offer(21)
    archive.slow = {by_hand, helper}
    archive.add([by_hand])
    start = datetime(2024, 12, 1)
    number = begin(bench, "A", mode="history", start=start, **ONLINE)
    wait(lambda: states(bench, number) == dict.fromkeys(archive.slow, "fetching"))
    # As if the other one were the older image that helps with its own.
    archive.offers = [archive.offers[0]]
    other = begin(bench, "B", mode="history", start=start, **ONLINE)
    wait(lambda: states(bench, other) == {by_hand: "fetching"})
    sql(bench, "UPDATE workflow_item SET earlier_key = ? WHERE group_id = ?", helper, other)
    bench.service.workflows.remove(number)
    assert archive.removed == []


def test_a_job_that_could_not_be_deleted_keeps_its_workflow(bench, watched, monkeypatch):
    large_sentinel2(watched, 21)
    number = begin(bench, folder=str(watched), existing=True)
    wait(lambda: one(bench, number).counts.done == 1)

    def refuse(image_id):
        raise JobProblem("open in another program")

    monkeypatch.setattr(bench.service.library, "remove", refuse)
    with pytest.raises(JobProblem, match="another program"):
        bench.service.groups.delete(number, "images")
    assert one(bench, number).counts.done == 1


def test_a_read_error_is_not_a_missing_file(bench, watched, monkeypatch):
    image = large_sentinel2(watched, 21)
    lost = {"on": True}
    signature = sources.signature
    monkeypatch.setattr(sources, "signature", lambda path: "" if lost["on"] else signature(path))
    monkeypatch.setattr(sources, "inspect", lambda paths, _: [{"path": "", "problem": "no answer"}])
    number = begin(bench, mode="history", folder=str(watched))
    wait(lambda: [i.note for i in bench.service.workflows.items(number)] == ["no answer"])
    assert states(bench, number) == {image.name: "found"}


def test_another_alert_does_not_start_a_paused_run(bench, watched):
    for day in (20, 21):
        large_sentinel2(watched, day)
    number = begin(bench, folder=str(watched), existing=True)
    waiting = wait(lambda: [j for j in bench.service.jobs.jobs() if j.state == "queued"])[0]
    bench.service.jobs.act(waiting.id, JobAction.PAUSE)
    plan = one(bench, number).plan.model_copy(update={"notify": "screen"})
    bench.service.workflows.change(number, plan)
    wait(lambda: one(bench, number).counts.done == 1)
    assert bench.job(waiting.id).state == "paused"


# ---- what is kept, and words ----


def test_products_are_known_by_their_names(tmp_path):
    for name in ("a/b/X.SAFE/manifest.safe", "a/LC09/LC09_MTL.txt", "c.tar.gz", "d.mov", "e.txt",
                 ".hidden.zip", "a/f.tif"):  # fmt: skip
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x")
    found = {p.relative_to(tmp_path).as_posix(): kind for p, kind in products_in(tmp_path)}
    assert found == {
        "a/b/X.SAFE": "product", "a/LC09": "product", "a/f.tif": "picture", "c.tar.gz": "product",
        "d.mov": "movie",
    }  # fmt: skip


def test_links_are_not_followed(tmp_path, watched):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "a.zip").write_bytes(b"x" * 1000)
    (watched / "X.SAFE").mkdir()
    (watched / "X.SAFE" / "manifest.safe").write_text("x")
    (watched / "X.SAFE" / "a").symlink_to(outside / "a.zip")
    (watched / "b.zip").symlink_to(outside / "a.zip")
    (watched / "c").symlink_to(outside)
    [(product, _)] = products_in(watched)
    assert sources.signature(product).startswith("1 1 "), "only the file that is no link"
    assert sources.signature(watched / "b.zip") == ""


def test_a_file_that_only_appeared_does_not_take_the_place_of_an_image(bench, watched):
    first = large_sentinel2(watched, 21)
    bench.add(first)
    first.rename(watched.parent / "offline")
    [found] = sources.inspect([watched.parent / "offline"], bench.service.library.worker)
    [(path,)] = sql(bench, "SELECT path FROM image")
    bench.service.library.add_found(found | {"checksum": "0" * 64}, False)
    assert sql(bench, "SELECT path FROM image")[0][0] == path
    bench.service.library.add_found(found, False)
    assert sql(bench, "SELECT path FROM image")[0][0] != path


def test_a_library_of_the_first_version_gets_the_tables(tmp_path):
    path = tmp_path / "project.db"
    Store(path)
    with closing(sqlite3.connect(path)) as db:
        db.executescript(
            "DROP TABLE registration; DROP TABLE workflow_item; DROP TABLE workflow;"
            "ALTER TABLE image DROP COLUMN sea_level;"
            "DROP INDEX decision_detection; ALTER TABLE decision DROP COLUMN person;"
            "PRAGMA user_version = 1;"
        )
    Store(path)
    Store(tmp_path / "new.db")

    def tables(file):
        with closing(sqlite3.connect(file)) as db:
            # A column that was added later stands last.
            grown = [
                set(db.execute("SELECT name, type, dflt_value FROM pragma_table_info(?)", (name,)))
                for name in ("image", "decision")
            ]
            others = db.execute(
                "SELECT name, sql FROM sqlite_schema WHERE name NOT IN ('image', 'decision')"
            )
            return grown, set(others)

    assert tables(path) == tables(tmp_path / "new.db")


@pytest.mark.parametrize("folder", ["//evil/share", "\\\\evil\\share"])
def test_a_restored_workflow_waits_and_forgets_a_network(bench, watched, tmp_path, folder):
    number = begin(bench, folder=str(watched))
    looked(bench, number)
    with bench.service.store.transaction() as db:
        plan = json.loads(db.execute("SELECT plan FROM workflow").fetchone()[0])
        db.execute("UPDATE workflow SET plan = ?", (json.dumps(plan | {"folder": folder}),))
    file = tmp_path / "a.plusbackup"
    backup.make(bench.service.store, bench.folder, file, False)
    service = bench.service
    backup.prepare(bench.folder, file, service.plugins.now, service.library.worker, service.try_out)
    service.close()
    bench.open()
    kept = one(bench, number)
    assert (kept.state, kept.plan.folder) == ("paused", None)


def test_the_notes_have_their_hebrew():
    notes = (workflows.ELSEWHERE, workflows.TWICE, workflows.REMOVED, workflows.NO_RUN)
    notes += (workflows.STOPPED, workflows.RUN_FAILED)
    said = [
        *NOTES.values(),
        *notes,
        "Not geo-registered. Geo-registration is not in this version yet.",
    ]
    assert {text: left for text in said if (left := english(told(text, "he")))} == {}


# ---- the catalog of the operator's own images ----


@pytest.fixture
def listed(bench, watched, monkeypatch):
    """The watched folder, which the catalog reads."""
    monkeypatch.setattr(catalog, "SETTLE_S", 0)
    monkeypatch.setattr(catalog, "SPARE", 0)
    bench.service.catalog.add_folder(watched, False)
    reread(bench)
    a_second()
    return watched


def a_second():
    """Times have whole seconds, and this one is over."""
    threading.Event().wait(1.1)


def reread(bench):
    """Has the catalog look into its folders, and waits for the end."""
    for folder in bench.service.catalog.folders():
        bench.service.catalog.look(folder.id)
    wait(lambda: 0 not in bench.service.catalog._due.values())
    wait(lambda: not bench.service.catalog._progress)


def test_the_past_of_the_catalog_is_searched(bench, listed):
    image = large_sentinel2(listed, 21)
    large_sentinel2(listed, 22)
    reread(bench)
    plan = {"mode": "history", "source": "catalog", "until": datetime(2024, 12, 22)}
    assert bench.service.workflows.preview(WorkflowPlan(**plan)).images == 1
    number = begin(bench, **plan, area=area(HERE))
    wait(lambda: one(bench, number).state == "ended")
    [item] = bench.service.workflows.items(number)
    assert (item.name, item.state) == (image.stem, "done")
    nothing = WorkflowPlan(**plan, area=area(AWAY))
    assert bench.service.workflows.preview(nothing).images == 0


def test_the_catalog_is_watched(bench, listed):
    large_sentinel2(listed, 20)
    reread(bench)
    a_second()
    number = begin(bench, mode="monitor", source="catalog")
    looked(bench, number)
    assert one(bench, number).counts.waiting == 0, "what was there before is left alone"
    new = large_sentinel2(listed, 21)
    reread(bench)
    check(bench, number)
    wait(lambda: one(bench, number).counts.done == 1)
    [item] = bench.service.workflows.items(number)
    assert item.name == new.stem
    [[path]] = sql(bench, "SELECT path FROM image")
    assert Path(path).is_relative_to(listed), "it stays where it is"


def test_what_the_app_saved_is_no_new_arrival(bench, listed, watched):
    bench.service.catalog.set_home(bench.service.catalog.folders()[0].id)
    jobs = [
        begin(bench, mode="monitor", source="catalog"),
        begin(bench, name="Folder", folder=str(watched)),
    ]
    for number in jobs:
        looked(bench, number)
    bench.add(large_sentinel2(watched.parent / "elsewhere", 21))
    assert list(watched.iterdir()), "the import was saved there"
    for number in jobs:
        look_again(bench, number)
        assert not states(bench, number)


def test_images_wait_while_the_folder_of_imports_is_away(bench, listed, watched, tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    bench.service.catalog.add_folder(home, True)
    reread(bench)
    home.rename(tmp_path / "unplugged")
    image = large_sentinel2(tmp_path / "other", 21)
    number = begin(bench, folder=str(image.parent), existing=True)
    wait(lambda: one(bench, number).problem == catalog.HOME_AWAY)
    assert settled(bench, number) == {image.name: "arriving"}
    (tmp_path / "unplugged").rename(home)
    wait(lambda: states(bench, number) == {image.name: "done"})
    assert one(bench, number).problem is None


def test_images_that_are_not_saved_need_no_folder_of_imports(bench, listed, tmp_path):
    image = large_sentinel2(listed, 21)
    (home := tmp_path / "home").mkdir()
    bench.service.catalog.add_folder(home, True)
    reread(bench)
    home.rename(tmp_path / "unplugged")
    number = begin(bench, mode="history", source="catalog")
    wait(lambda: states_by_name(bench, number) == {image.stem: "done"})


def test_what_the_app_saved_is_searched_if_asked(bench, listed):
    """Also what is there at the start means every image, whoever put it there."""
    bench.service.catalog.set_home(bench.service.catalog.folders()[0].id)
    bench.add(large_sentinel2(listed.parent / "elsewhere", 21))
    number = begin(bench, folder=str(listed), existing=True)
    wait(lambda: list(states(bench, number).values()) == ["done"])


def test_what_the_app_saved_stays_old_without_the_catalog(bench, listed):
    bench.service.catalog.set_home(bench.service.catalog.folders()[0].id)
    number = begin(bench, folder=str(listed))
    looked(bench, number)
    bench.add(large_sentinel2(listed.parent / "elsewhere", 21))
    look_again(bench, number)
    bench.service.catalog.remove_folder(bench.service.catalog.folders()[0].id)
    look_again(bench, number)
    assert not states(bench, number)


def test_an_image_saved_during_the_look_is_no_new_arrival(bench, listed, monkeypatch):
    number = begin(bench, folder=str(listed))
    looked(bench, number)
    image = large_sentinel2(listed, 21)
    answers = iter([set()])
    monkeypatch.setattr(
        bench.service.catalog, "saved", lambda: next(answers, {str(image.resolve())})
    )
    look_again(bench, number)
    wait(lambda: not states(bench, number))
    assert not bench.service.library.images()


def test_only_new_arrivals_in_known_folders_count(bench, listed, tmp_path, monkeypatch):
    """Not what a folder held when it was added, and not a file that got another place."""
    monkeypatch.setattr(sources, "OVERLAP", timedelta())
    image = large_sentinel2(listed, 20)
    reread(bench)
    a_second()
    number = begin(bench, mode="monitor", source="catalog")
    looked(bench, number)
    large_sentinel2(tmp_path / "old", 21)
    bench.service.catalog.add_folder(tmp_path / "old", False)
    (listed / "2024").mkdir()
    image.rename(listed / "2024" / image.name)
    reread(bench)
    look_again(bench, number)
    assert not states(bench, number)


def test_a_wider_search_finds_what_was_left_out(bench, listed):
    number = begin(bench, mode="monitor", source="catalog", most_cloud=40, optical=False)
    looked(bench, number)
    image = large_sentinel2(listed, 21)
    reread(bench)
    look_again(bench, number)
    [item] = bench.service.workflows.items(number)
    assert (item.state, item.note) == ("skipped", NOTES["kind"])
    with bench.service.store.transaction() as db:  # as after a day
        db.execute("UPDATE workflow SET looked_utc = '2099-01-01T00:00:00Z'")
    plan = one(bench, number).plan.model_copy(update={"optical": True})
    bench.service.workflows.change(number, plan)
    wait(lambda: states_by_name(bench, number) == {image.stem: "done"})


def test_another_image_in_the_place_of_an_old_one_is_searched(bench, listed, tmp_path):
    def latest(day):
        made = large_sentinel2(tmp_path / f"made{day}", day)
        shutil.make_archive(str(listed / "latest"), "zip", made.parent, made.name)
        reread(bench)

    number = begin(bench, mode="monitor", source="catalog")
    looked(bench, number)
    for count, day in enumerate((20, 21), 1):
        latest(day)
        check(bench, number)
        wait(lambda count=count: one(bench, number).counts.done == count)
        a_second()
    assert len(bench.service.library.images()) == 2


def test_an_image_on_a_drive_that_is_away_lets_the_others_go_first(
    bench, listed, tmp_path, monkeypatch
):
    monkeypatch.setattr(sources.CatalogSource, "wait", lambda *_: timedelta(seconds=1))
    drive = tmp_path / "drive"
    first, second = large_sentinel2(drive, 20), large_sentinel2(listed, 21)
    bench.service.catalog.add_folder(drive, False)
    reread(bench)
    drive.rename(tmp_path / "unplugged")
    number = begin(bench, mode="history", source="catalog")
    wait(lambda: one(bench, number).counts.done == 1)
    assert states_by_name(bench, number) == {first.stem: "found", second.stem: "done"}
    assert sql(bench, "SELECT max(tries) FROM workflow_item")[0][0] == 0
    (tmp_path / "unplugged").rename(drive)
    wait(lambda: states_by_name(bench, number)[first.stem] == "done")


def test_the_catalog_first_reads_a_new_folder(bench, listed, monkeypatch):
    folders = bench.service.catalog.folders()
    unread = [folders[0].model_copy(update={"looked_utc": None, "looking": True})]
    monkeypatch.setattr(bench.service.catalog, "folders", lambda: unread)
    number = begin(bench, mode="history", source="catalog")
    wait(lambda: one(bench, number).problem == sources.STILL_READING)
    assert one(bench, number).looked_utc is None


def test_a_wider_search_of_a_watched_catalog_finds_what_waited(bench, listed):
    number = begin(bench, mode="monitor", source="catalog")
    looked(bench, number)
    db = [("2024-12-21T00:00:00Z", "2026-01-01T00:00:00Z"), (None, None)]
    plan = one(bench, number).plan
    assert sources.count_from(plan, "2027-01-01T00:00:00Z", db) == "2026-01-01T00:00:00Z"
    online = plan.model_copy(update={"source": "online"})
    assert sources.count_from(online, "2027-01-01T00:00:00Z", db) == "2024-12-31T00:00:00Z"
    for wrong in ("!", "0001-01-01T00:00:00Z", "9999-12-31T23:59:59Z"):
        for one_plan in (plan, online):
            kept = sources.count_from(one_plan, "2027-01-01T00:00:00Z", [(wrong, wrong)])
            assert kept == "2027-01-01T00:00:00Z"


def test_an_area_on_a_repeated_map_covers_the_same(bench, listed):
    image = large_sentinel2(listed, 21)
    reread(bench)
    further = [[x + 360, y] for x, y in HERE]
    plan = {"mode": "history", "source": "catalog", "area": area(further), "inside_only": False}
    assert bench.service.workflows.preview(WorkflowPlan(**plan)).images == 1
    number = begin(bench, **plan)
    wait(lambda: states_by_name(bench, number) == {image.stem: "done"})


def test_a_later_last_day_brings_back_what_was_too_late(bench, listed):
    """The workflow still looks for two days after its last day."""
    end = datetime.now(UTC) - timedelta(days=1)
    number = begin(bench, mode="monitor", source="catalog", until=end)
    looked(bench, number)
    image = large_sentinel2(listed, 21)
    reread(bench)
    with bench.service.catalog.store.transaction() as db:
        db.execute("UPDATE entry SET time_utc = ?", (sources.text(datetime.now(UTC)),))
    look_again(bench, number)
    [item] = bench.service.workflows.items(number)
    assert (item.state, item.note) == ("skipped", NOTES["late"])
    with bench.service.store.transaction() as db:  # as after a day
        db.execute("UPDATE workflow SET looked_utc = '2099-01-01T00:00:00Z'")
    plan = one(bench, number).plan.model_copy(update={"until": None})
    bench.service.workflows.change(number, plan)
    wait(lambda: states_by_name(bench, number) == {image.stem: "done"})


def test_a_new_image_that_is_sorted_away_at_once_is_found(bench, listed):
    number = begin(bench, mode="monitor", source="catalog")
    looked(bench, number)
    image = large_sentinel2(listed, 21)
    reread(bench)
    a_second()
    (listed / "2024").mkdir()
    image.rename(listed / "2024" / image.name)
    reread(bench)
    look_again(bench, number)
    wait(lambda: states_by_name(bench, number) == {image.stem: "done"})


def test_past_and_future_takes_a_folder_that_comes_later(bench, listed, tmp_path):
    number = begin(bench, mode="hybrid", source="catalog", start=datetime(2024, 12, 21))
    looked(bench, number)
    large_sentinel2(tmp_path / "old", 20)
    image = large_sentinel2(tmp_path / "old", 21)
    bench.service.catalog.add_folder(tmp_path / "old", False)
    reread(bench)
    look_again(bench, number)
    wait(lambda: states_by_name(bench, number) == {image.stem: "done"})


def test_another_image_is_measured_again(bench, listed, tmp_path):
    """One that took the place of the listed image before its turn came."""
    plan = WorkflowPlan(mode="monitor", source="catalog", area=area(AWAY))
    image = large_sentinel2(listed, 21)
    reread(bench)
    source = bench.service.workflows.sources["catalog"]
    with bench.service.catalog.store.reading() as db:
        [(number, came)] = db.execute("SELECT id, added_utc FROM entry").fetchall()
    row = {"key": f"{number} 2020-01-01T00:00:00Z", "covered": 1.0}
    assert source.step(plan, row) == sources.LeftOut(NOTES["cover"], source.step(plan, row).about)
    assert isinstance(source.step(plan, row | {"key": f"{number} {came}"}), sources.Arrived)
    assert image.exists()


def test_an_empty_catalog_is_told_at_once(bench):
    with pytest.raises(JobProblem, match="no folder yet"):
        begin(bench, mode="monitor", source="catalog")


def states_by_name(bench, number):
    return {i.name: i.state for i in bench.service.workflows.items(number)}


def look_again(bench, number):
    before = one(bench, number).looked_utc
    a_second()
    check(bench, number)
    wait(lambda: one(bench, number).looked_utc != before)
