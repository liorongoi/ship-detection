"""The operator's own training in the service: what it learns from, and which version is used."""

import json
import sys
import uuid

import pytest
from shipdet_contracts.api import JobAction
from shipdet_service import trainer as trainer_module
from shipdet_service.jobs import InUse, JobProblem

from .test_queue import Bench, wait
from .test_training import INSERT_IMAGE, INSERT_SHIP


@pytest.fixture
def bench(tmp_path):
    bench = Bench(tmp_path / "library")
    yield bench
    bench.service.close()


def review(bench, *ships_of_images: int, first: int = 0) -> None:
    with bench.service.store.transaction() as db:
        for number, count in enumerate(ships_of_images, first):
            image = f"{number:032x}"
            db.execute(INSERT_IMAGE, (image, image, f"/images/{number}"))
            for n in range(count):
                db.execute(INSERT_SHIP, (str(uuid.uuid4()), image, 50 + n / 100, 15, "accepted"))
            db.execute(INSERT_SHIP, (str(uuid.uuid4()), image, 51, 16, "declined"))


def detector(bench, satellite="S2"):
    return next(
        d for d in bench.service.trainer.state().detectors if d.satellite.value == satellite
    )


def trained(bench):
    bench.service.trainer.start("S2")
    wait(lambda: bench.service.trainer.progress is None)
    return detector(bench).versions


def test_it_says_what_is_missing(bench):
    review(bench, 60, 3)
    ours = detector(bench)
    assert (ours.ships, ours.others, ours.images) == (63, 2, 2)
    assert ours.missing.endswith("There are 63 in 2.")
    with pytest.raises(JobProblem, match="Needs 100 reviewed ships in 4 images"):
        bench.service.trainer.start("S2")
    with bench.service.store.transaction() as db:
        db.execute("DELETE FROM image")
    review(bench, 300, 0, 0, 1, 1)
    with pytest.raises(JobProblem, match="are in one image"):
        bench.service.trainer.start("S2")
    assert detector(bench, "S1").ships == 0


def test_a_version_is_used_only_when_chosen_and_kept_for_its_jobs(bench, large_image):
    review(bench, 10, 40, 30, 40)
    [first] = trained(bench)
    assert (first.number, first.ships, first.checked, first.in_use) == (1, 82, 42, False)
    assert (first.before.false, first.after.false) == (9, 3)
    [image] = bench.add(large_image)
    assert bench.service.trainer.in_use("S2") is None
    bench.service.trainer.use("S2", first.id)
    assert detector(bench).versions[0].in_use
    [job] = bench.begin(image)
    assert bench.until(job, "done").detector == "skylight-s2 20250213+own1"
    assert bench.shapes()[0]["MODEL"] == "skylight-s2 20250213+own1"
    assert bench.image().cutoff == 0.42

    # It stays in use after a restart, and the next one gets the next number.
    bench.service.close()
    bench.open()
    assert bench.service.trainer.in_use("S2") == (first.id, "20250213+own1", 0.42)
    assert [v.number for v in trained(bench)] == [1, 2]
    bench.service.trainer.use("S2", None)
    [job] = bench.begin(image)
    assert bench.until(job, "done").detector == "skylight-s2 20250213"
    with pytest.raises(JobProblem, match="not there"):
        bench.service.trainer.use("S2", "0" * 32)


def test_images_wait_until_the_training_ends_or_is_stopped(bench, large_image):
    review(bench, 40, 40, 40, 40)
    trainer = bench.service.trainer
    trainer.folder.mkdir(exist_ok=True)
    (trainer.folder / "wait").touch()
    trainer.start("S2")
    wait(lambda: trainer.progress.progress == 0.25)
    assert bench.service.now().training.stage == "Training"
    with pytest.raises(JobProblem, match="already running"):
        trainer.start("S2")
    [image] = bench.add(large_image)
    [job] = bench.begin(image)
    assert bench.job(job).state == "queued"
    trainer.stop()
    bench.until(job, "running")
    with pytest.raises(JobProblem, match="being processed"):
        trainer.start("S2")
    bench.service.jobs.act(job, JobAction.STOP)
    assert detector(bench).versions == [] and trainer.state().problem is None
    assert [f.name for f in trainer.folder.iterdir()] == ["wait"]


def test_a_failure_is_explained(bench):
    review(bench, 40, 40, 40, 40)
    trainer = bench.service.trainer
    trainer.folder.mkdir(exist_ok=True)
    (trainer.folder / "fail").touch()
    assert trained(bench) == []
    assert trainer.state().problem == "Training needs an NVIDIA graphics card."


def test_unreviewed_detections_are_marked_and_other_images_left_out(bench):
    review(bench, 40, 40, 40, 40)
    with bench.service.store.transaction() as db:
        db.execute(INSERT_IMAGE, ("f" * 32, "f", "/images/new"))
        db.execute(
            """INSERT INTO job (id, image_id, state, position, settings, detector,
                                detector_version, created_utc)
               VALUES ('j', ?, 'done', 1, '{}', 'd', 'v', 't')""",
            ("0" * 32,),
        )
        for image, score in (("0" * 32, 0.9), ("0" * 32, 0.1), ("f" * 32, 0.9)):
            db.execute(
                """INSERT INTO detection (id, image_id, job_id, source, lon, lat, score, motion,
                                          motion_by, zone)
                   VALUES (?, ?, 'j', 'auto', 52, 15, ?, 'standing', 'no_search', 'z')""",
                (str(uuid.uuid4()), image, score),
            )
    about = next(d for d in trainer_module.DESCRIPTIONS if d.name == "skylight-s2")
    images = bench.service.trainer._images(about)
    assert [image["path"] for image in images] == [f"/images/{n}" for n in range(4)]
    labels = json.dumps([ship["label"] for ship in images[0]["ships"]])
    assert labels.count("unknown") == 1 and labels.count("other") == 1
    assert [image["check"] for image in images] == [True, False, False, False]


def apart(bench) -> list[int]:
    """The images that the next training keeps apart."""
    about = next(d for d in trainer_module.DESCRIPTIONS if d.name == "skylight-s2")
    return [int(i["id"], 16) for i in bench.service.trainer._images(about) if i["check"]]


def test_the_same_images_are_kept_apart_when_the_library_grows(bench):
    review(bench, 40, 40, 40, 40, first=5)
    assert apart(bench) == [5]
    [version] = trained(bench)
    review(bench, 40, first=1)  # comes before the others, and would be the first choice
    bench.service.close()
    bench.open()
    assert apart(bench) == [5]
    assert [v.checked for v in trained(bench)] == [version.checked] * 2

    # With 40 of 620 ships they say too little. Others join them, and they stay.
    review(bench, *[60] * 7, first=10)
    assert apart(bench) == [1, 5, 6, 7]
    trained(bench)
    assert apart(bench) == [1, 5, 6, 7]


def test_images_are_chosen_anew_if_the_old_ones_are_gone_or_too_many(bench):
    review(bench, 40, 40, 40, 40, first=5)
    trained(bench)
    with bench.service.store.transaction() as db:
        db.execute("DELETE FROM image WHERE id = ?", (f"{5:032x}",))
    review(bench, 40, first=9)
    assert apart(bench) == [6]
    (bench.service.trainer.folder / "kept-apart.json").write_text(
        json.dumps({"skylight-s2": [f"{n:032x}" for n in (7, 8, 9)]})
    )
    assert apart(bench) == [6]
    for damaged in ("[]", '{"skylight', '{"skylight-s2": 5}'):
        (bench.service.trainer.folder / "kept-apart.json").write_text(damaged)
        assert apart(bench) == [6]


def test_a_job_with_an_unknown_version_fails_without_loading_it(bench, large_image):
    [image] = bench.add(large_image)
    bench.service.jobs.learned = lambda _: InUse("0" * 32, "20250213+own9", 0.8)
    [job] = bench.begin(image)
    assert "not there any more" in bench.until(job, "failed").error


def test_a_strange_message_does_not_hold_up_the_images(bench):
    review(bench, 40, 40, 40, 40)
    trainer = bench.service.trainer
    lines = ["5", "[1]", '"stage"', '{"stage": "x", "total": 3}', '{"stage": 7}', '{"problem": 4}']
    trainer._worker = [sys.executable, "-c", f"print({chr(10).join(lines)!r}); raise SystemExit(1)"]
    assert trained(bench) == []
    assert trainer.state().problem == "4" and not bench.service.jobs._held
    trainer._listen = lambda *_: 1 / 0
    assert trained(bench) == []
    assert "unexpectedly" in trainer.state().problem and not bench.service.jobs._held


@pytest.mark.parametrize("about", ['{"det', "5", "{}", '{"detector": 1}'])
def test_a_damaged_version_is_left_out(bench, about):
    review(bench, 40, 40, 40, 40)
    [good] = trained(bench)
    trainer = bench.service.trainer
    trainer.use("S2", good.id)
    damaged = trainer.folder / ("a" * 32)
    damaged.mkdir()
    (damaged / "about.json").write_text(about)
    assert [v.id for v in detector(bench).versions] == [good.id]
    assert trainer.in_use("S2").id == good.id
    (trainer.folder / "in-use.json").write_text("[]")
    assert trainer.in_use("S2") is None
