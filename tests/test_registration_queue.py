"""The queue of the geo-registrations: what follows it, and what may go wrong in between."""

import json
import sys

import pytest
from visint_contracts.api import (
    GroupChoice,
    JobAction,
    JobRequest,
    RegistrationOptions,
)
from visint_service import moves, trainer, training
from visint_service.jobs import JobProblem

from .conftest import large_sentinel2
from .test_queue import Bench, wait

# In place of the real measurement, which test_registration.py looks at.
WORKER = """
import json, pathlib, sys, time
folder = pathlib.Path(sys.argv[-1])
product = json.loads((folder / "order.json").read_text())["product"]
while (folder.parent.parent / "hold").exists():
    time.sleep(0.02)
if sys.argv[-2] == "plan":
    (folder / "plan.json").write_text(json.dumps({"heights": False, "places": []}))
else:
    found = {"good": True, "note": None, "east_m": 100, "north_m": -50, "before_m": 112,
             "check_m": 3, "places": 9, "pictures": 0, "heights": False}
    (folder / "result.json").write_text(json.dumps(found))
"""
OPTIONS = RegistrationOptions(reference="any")


@pytest.fixture
def bench(tmp_path):
    bench = Bench(tmp_path / "library")
    (tmp_path / "worker.py").write_text(WORKER)
    prepare(bench)
    yield bench
    bench.service.close()


def prepare(bench):
    queue = bench.service.registrations
    queue.worker = (sys.executable, str(bench.folder.parent / "worker.py"))
    queue.problem = lambda: None
    queue._usable = lambda number, purpose: number
    queue._map = lambda *_: {}


@pytest.fixture
def images(bench, tmp_path):
    return bench.add(*(large_sentinel2(tmp_path / str(day), day) for day in (20, 21)))


def query(bench, text, *values):
    with bench.service.jobs.store.transaction() as db:
        return [tuple(row) for row in db.execute(text, values).fetchall()]


def ended(bench, count=1):
    """The registrations, when that many are over and owe no run."""
    return wait(
        lambda: (
            len(
                rows := query(
                    bench,
                    "SELECT state, note FROM registration"
                    " WHERE state IN ('done', 'failed') AND run IS NULL ORDER BY rowid",
                )
            )
            == count
            and rows
        )
    )


def test_all_images_of_a_new_job_are_searched(bench, images):
    run = JobRequest(image_ids=images, group=GroupChoice(name="Port"))
    bench.service.registrations.start_all(images, OPTIONS, run)
    assert ended(bench, 2) == [("done", None)] * 2
    assert {j.image_id for j in bench.service.jobs.jobs()} == set(images)
    assert query(bench, "SELECT name FROM image_group") == [("Port",)]
    assert query(bench, "SELECT count(*) FROM image WHERE group_id IS NOT NULL") == [(2,)]


def test_several_images_are_taken_together_or_not_at_all(bench, images):
    with pytest.raises(JobProblem, match="no longer in the library"):
        bench.service.registrations.start_all([images[0], "gone"], OPTIONS)
    assert query(bench, "SELECT * FROM registration") == []


def test_one_bad_image_does_not_end_the_queue(bench, images, monkeypatch):
    def broken(db, image_id, to):
        if image_id == images[0]:
            raise ZeroDivisionError
        return moves.move(db, image_id, to)

    monkeypatch.setattr("visint_service.registration.move", broken)
    bench.service.registrations.start_all(images, OPTIONS)
    (first, note), (second, _) = ended(bench, 2)
    assert (first, second) == ("failed", "done") and "could not be registered" in note


def test_a_result_that_cannot_be_kept_does_not_hold_the_image(bench, images, monkeypatch):
    queue = bench.service.registrations
    finish, tries = queue._finish, []

    def full(*values):
        tries.append(values)
        if len(tries) < 3:
            raise OSError("the disk is full")
        finish(*values)

    monkeypatch.setattr(queue, "_finish", full)
    queue.start_all(images, OPTIONS)
    assert [state for state, _ in ended(bench, 2)] == ["failed", "done"]


def test_why_the_search_did_not_begin_is_said(bench, images, monkeypatch):
    def refuse(request):
        raise JobProblem("No algorithm is installed.")

    monkeypatch.setattr(bench.service.jobs, "add", refuse)
    bench.service.registrations.start_all(images[:1], OPTIONS, JobRequest(image_ids=images))
    assert ended(bench) == [("done", "The search did not begin. No algorithm is installed.")]


def test_a_search_that_is_owed_begins_with_the_next_start(bench, images):
    bench.service.registrations.start(images[0], OPTIONS)
    ended(bench)
    run = JobRequest(image_ids=images[:1]).model_dump_json()
    query(bench, "UPDATE registration SET run = ?", run)
    bench.service.close()
    bench.open()
    wait(lambda: [j.image_id for j in bench.service.jobs.jobs()] == images[:1])


def test_an_image_has_one_use_at_a_time(bench, images):
    service, image = bench.service, images[0]
    bench.slow()
    [job] = bench.begin(image)
    bench.under_way(job)
    service.jobs.act(job, JobAction.STOP)
    bench.until(job, "stopped")
    (bench.folder / "hold").touch()
    service.registrations.start(image, OPTIONS)
    for use in (lambda: service.jobs.act(job, JobAction.RETRY), lambda: bench.begin(image)):
        with pytest.raises(JobProblem, match="being geo-registered"):
            use()
    with pytest.raises(JobProblem, match="being geo-registered"):
        service.library.remove(image)
    service.registrations.undo(image)
    assert ended(bench) == [("failed", "It was stopped.")]
    service.jobs.act(job, JobAction.RETRY)


def test_a_failed_run_begins_again_if_the_image_was_moved(bench, images, monkeypatch):
    """Its saved progress holds targets at the old place."""
    service, image = bench.service, images[0]
    bench.slow()
    [job] = bench.begin(image)
    bench.under_way(job)
    service.jobs.act(job, JobAction.PAUSE)
    bench.until(job, "paused")
    query(bench, "UPDATE job SET state = 'failed'")
    service.registrations.start(image, OPTIONS)
    ended(bench)
    forgotten = []
    monkeypatch.setattr(service.jobs, "_forget", forgotten.append)
    service.jobs.act(job, JobAction.RETRY)
    assert forgotten == [job]


def test_partial_targets_of_the_old_place_are_not_shown(bench, images):
    bench.slow()
    [job] = bench.begin(images[0])
    bench.under_way(job)
    folder = bench.folder / "jobs" / job
    bench.service.jobs.act(job, JobAction.PAUSE)
    bench.until(job, "paused")
    query(bench, "UPDATE job SET state = 'stopped'")
    (folder / "order.json").write_text(
        json.dumps(json.loads((folder / "order.json").read_text()) | {"move": [5, 5]})
    )
    bench.service.jobs._keep_partial(job)
    assert query(bench, "SELECT * FROM detection") == [] and not folder.exists()


def test_stop_takes_nothing_back_that_is_done(bench, images):
    queue = bench.service.registrations
    queue.start(images[0], OPTIONS)
    ended(bench)
    queue.undo(images[0], only_stop=True)
    assert query(bench, "SELECT east_m FROM registration") == [(100,)]
    (bench.folder / "hold").touch()
    queue.start(images[0], OPTIONS)
    shown = next(i for i in bench.service.library.images() if i.id == images[0]).registration
    assert shown.applied and shown.before_m is None  # the earlier correction stays meanwhile
    queue.undo(images[0], only_stop=True)
    assert ended(bench) == [("failed", "It was stopped.")]


def test_targets_that_were_found_before_are_to_be_searched_again(bench, images):
    image = images[0]
    bench.until(bench.begin(image)[0], "done")
    bench.service.registrations.start(image, OPTIONS)
    [(state, note)] = ended(bench)
    assert state == "done" and note.startswith("The targets moved with it.")


def test_a_target_stays_on_the_earth():
    assert moves.on_earth(180.001, 10) == pytest.approx((-179.999, 10))
    assert moves.on_earth(-180.001, 10) == pytest.approx((179.999, 10))
    assert moves.on_earth(50, 10) == (50, 10)


def test_an_image_from_before_the_height_of_the_sea_keeps_its_place(bench, images, tmp_path):
    """Everything that reads it has to know, or its targets would lie beside it."""
    service, (older, newer) = bench.service, images
    query(bench, "UPDATE image SET sea_level = 0 WHERE id = ?", older)
    service.library.worker = (
        sys.executable,
        "-c",
        "import json, pathlib, sys;"
        "pathlib.Path(sys.argv[3], 'asked').write_text(json.dumps(sys.argv[4:]))",
    )
    for count, image, known in ((1, older, False), (2, newer, True)):
        service.registrations.start(image, OPTIONS)
        ended(bench, count)
        order = json.loads((service.registrations.folder / image / "order.json").read_text())
        assert order["sea_level"] is known
        [job] = bench.begin(image)
        bench.under_way(job)
        order = json.loads((bench.folder / "jobs" / job / "order.json").read_text())
        assert order["sea_level"] is known
        bench.until(job, "done")
        service.library._picture(image)
        asked = json.loads((service.library.cache / image / "asked").read_text())
        assert asked == ([] if known else ["--sea-at-zero"])
    query(bench, "UPDATE detection SET review = 'accepted'")
    with service.store.transaction() as db:
        found = db.execute(trainer.REVIEWED, ('["S1", "S2"]', 0)).fetchall()
    of = {image: str(service.library.path(image)) for image in images}
    learned = {image["path"]: image["sea_level"] for image in trainer._by_image(found)}
    assert learned == {of[older]: False, of[newer]: True}
    echo = "import sys; open(sys.argv[2] + '.json', 'w').write(sys.stdin.read()); print([1, 0])"
    target, *_ = training.export(service.store, tmp_path, (sys.executable, "-c", echo))
    exported = json.loads(target.with_name(target.name + ".json").read_text())
    assert {image["path"]: image["sea_level"] for image in exported} == learned
