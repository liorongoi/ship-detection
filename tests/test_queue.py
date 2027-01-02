"""The job queue with real worker processes, a stand-in model and real shapefiles."""

import json
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import numpy as np
import psutil
import pytest
import shapefile
from visint_contracts.api import (
    Decisions,
    GroupChoice,
    JobAction,
    JobRequest,
    Line,
    NewTarget,
    TargetChange,
)
from visint_service import backup
from visint_service import jobs as jobs_module
from visint_service.app import Service
from visint_service.jobs import JobProblem

from .conftest import PLUGINS, TARGETS, large_sentinel2, make_sentinel1
from .test_job import make_land


def wait(check, seconds: float = 60):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if answer := check():
            return answer
        time.sleep(0.05)
    raise AssertionError("waited too long")


class Bench:
    def __init__(self, folder: Path, plugin: str = "bright-test") -> None:
        self.folder = folder
        self.plugins = folder.parent / "plugins"
        shutil.copytree(PLUGINS / plugin, self.plugins / plugin)
        self.area = folder.parent / "area"
        self.open()

    def open(self) -> None:
        self.service = Service(self.folder, self.plugins, self.area, pictures=False)
        self.service.start()

    def add(self, *paths: Path) -> list[str]:
        answers = self.service.library.add(paths, False)
        assert [a.problem for a in answers] == [None] * len(answers)
        return [a.image.id for a in answers]

    def slow(self, seconds: float = 1) -> None:
        """A search takes seconds from now on, so that it cannot end before a test interrupts it."""
        code = self.plugins / "bright-test" / "plugin.py"
        text = code.read_text("utf-8")
        assert "SLOWLY = 0.03" in text
        code.write_text(text.replace("SLOWLY = 0.03", f"SLOWLY = {seconds}"), "utf-8")

    def begin(self, *image_ids: str) -> list[str]:
        return [j.id for j in self.service.jobs.add(JobRequest(image_ids=image_ids))]

    def job(self, job_id: str):
        return next((j for j in self.service.jobs.jobs() if j.id == job_id), None)

    def until(self, job_id: str, state: str):
        return wait(lambda: (j := self.job(job_id)) and j.state == state and j)

    def under_way(self, job_id: str):
        return wait(lambda: (j := self.job(job_id)) and j.seconds_left and j)

    def image(self):
        return self.service.library.images()[0]

    def shapes(self) -> list[dict]:
        path = wait(lambda: self.image().shapefile)
        wait(lambda: not due(self.service))
        with shapefile.Reader(path) as reader:
            return [r.as_dict() for r in reader.records()]


def due(service: Service) -> bool:
    with service.jobs.store.transaction() as db:
        return bool(db.execute("SELECT 1 FROM image WHERE shapefile_due <> 0").fetchone())


@pytest.fixture
def bench(tmp_path):
    bench = Bench(tmp_path / "library")
    yield bench
    bench.service.close()


def test_pause_resume_and_the_result(bench, large_image):
    bench.slow(0.25)
    [image] = bench.add(large_image)
    assert bench.image().state == "new"
    [job] = bench.begin(image)
    assert bench.begin(image) == []  # already in the queue
    bench.under_way(job)
    process = bench.service.jobs._live.process
    started = time.monotonic()
    bench.service.jobs.act(job, JobAction.PAUSE)
    paused = bench.until(job, "paused")
    assert time.monotonic() - started < 10
    assert not psutil.pid_exists(process.pid) or process.poll() is not None
    assert 0 < paused.progress < 1
    bench.service.jobs.act(job, JobAction.RESUME)
    done = bench.until(job, "done")
    assert done.targets_so_far == len(TARGETS) and done.progress == 1

    rows = bench.shapes()
    assert len(rows) == len(TARGETS)
    row = rows[0]
    assert Path(bench.image().shapefile).stem == row["IMG_NAME"]
    assert row["SATELLITE"] == "S2" and row["TIME_UTC"] == "2024-12-21T07:02:19Z"
    assert (row["REVIEW"], row["MOTION"]) == ("unreviewed", "standing")
    assert 0 < row["CONFID"] < row["SCORE"] and 0.9 < row["SCORE"] < 1
    assert row["MODEL"] == "bright-test 1" and row["FLAGS"] == "no_coastline"
    assert abs(row["LAT"] - 15.37) < 0.3 and abs(row["LON"] - 50.07) < 0.3
    assert not any((bench.folder / "jobs").iterdir())


def test_review_changes_the_shapefile_and_survives_a_new_run(bench, large_image):
    [image] = bench.add(large_image)
    bench.until(bench.begin(image)[0], "done")
    ids = [r["DET_ID"] for r in bench.shapes()]
    bench.service.targets.change(ids[0], TargetChange(review="declined"))
    bench.service.targets.change(ids[1], TargetChange(length_m=120, motion="moving"))
    rows = bench.shapes()
    assert ids[0] not in [r["DET_ID"] for r in rows] and len(rows) == len(TARGETS) - 1
    changed = next(r for r in rows if r["DET_ID"] == ids[1])
    assert (changed["REVIEW"], changed["LENGTH_M"]) == ("edited", 120)
    assert (changed["MOTION"], changed["MOTION_BY"]) == ("moving", "operator")

    bench.until(bench.begin(image)[0], "done")
    again = {r["DET_ID"]: r for r in bench.shapes()}
    assert len(again) == len(TARGETS) - 1 and ids[0] not in again
    assert again[ids[1]]["LENGTH_M"] == 120
    bench.service.targets.change(ids[0], TargetChange(review="accepted"))
    assert len(bench.shapes()) == len(TARGETS)


def test_stop_keeps_what_was_found_but_writes_no_shapefile(bench, large_image):
    [image] = bench.add(large_image)
    [job] = bench.begin(image)
    wait(lambda: (j := bench.job(job)).targets_so_far > 0 and j)
    bench.service.jobs.act(job, JobAction.STOP)
    bench.until(job, "stopped")
    found = wait(lambda: bench.service.targets.on_map(None)["features"])
    target = bench.service.targets.one(found[0]["properties"]["id"])
    assert "incomplete" in target.flags
    assert bench.image().shapefile is None and bench.image().state == "stopped"
    with pytest.raises(JobProblem, match="stopped"):
        bench.service.jobs.act(job, JobAction.RESUME)
    bench.service.jobs.act(job, JobAction.RETRY)
    assert bench.job(job).progress == 0
    bench.until(job, "done")
    assert len(bench.shapes()) == len(TARGETS)


def test_delete_removes_results_and_keeps_the_image(bench, large_image, tmp_path):
    bench.slow(0.25)
    before = sorted((p, p.stat().st_size, p.stat().st_mtime_ns) for p in large_image.rglob("*"))
    other = large_sentinel2(tmp_path / "second", 11)
    ids = bench.add(large_image, other)
    first, second = bench.begin(*ids)
    bench.until(first, "done")
    path = Path(wait(lambda: next(i for i in bench.service.library.images()
                                  if i.id == ids[0]).shapefile))  # fmt: skip
    bench.service.jobs.delete(first)
    wait(lambda: not path.exists() and not path.with_suffix(".dbf").exists())
    bench.under_way(second)
    bench.service.jobs.delete(second)
    wait(lambda: bench.job(second) is None)
    assert bench.service.targets.on_map(None)["features"] == []
    assert {i.state for i in bench.service.library.images()} == {"new"}
    after = sorted((p, p.stat().st_size, p.stat().st_mtime_ns) for p in large_image.rglob("*"))
    assert after == before


def test_a_job_deleted_in_its_last_moment_is_gone(bench, large_image, monkeypatch):
    jobs = bench.service.jobs
    finish = jobs._finish

    def late(job, folder):
        jobs.delete(job["id"])
        finish(job, folder)

    monkeypatch.setattr(jobs, "_finish", late)
    [job] = bench.begin(*bench.add(large_image))
    wait(lambda: bench.job(job) is None)
    assert bench.service.targets.on_map(None)["features"] == []


def test_a_failed_image_does_not_stop_the_others(bench, large_image, tmp_path):
    broken = large_sentinel2(tmp_path / "second", 11)
    ids = bench.add(broken, large_image)
    for band in broken.rglob("*_B08.jp2"):
        band.write_bytes(b"nothing")
    bad, good = bench.begin(*ids)
    bench.until(good, "done")
    failed = bench.job(bad)
    assert failed.state == "failed" and "Copy the product again" in failed.error


def test_after_a_crash_the_job_waits_and_carries_on(bench, large_image):
    bench.slow(0.25)
    [image] = bench.add(large_image)
    [job] = bench.begin(image)
    bench.under_way(job)
    live = bench.service.jobs._live
    # As if the whole service had died: nobody reads, stores or writes any more.
    bench.service.jobs._save = bench.service.jobs._end = lambda *_, **__: None
    bench.service.jobs._closing = True
    live.process.kill()
    bench.service.jobs._thread.join(10)
    bench.service.shapefiles.close()
    bench.open()
    assert bench.job(job).state == "paused"
    bench.service.jobs.act(job, JobAction.RESUME)
    bench.until(job, "done")
    assert len(bench.shapes()) == len(TARGETS)


def test_a_worker_that_dies_is_explained_with_details(bench, large_image):
    bench.slow(0.25)
    [image] = bench.add(large_image)
    [job] = bench.begin(image)
    bench.under_way(job)
    bench.service.jobs._live.process.kill()
    failed = bench.until(job, "failed")
    assert "Try again; it continues where it was" in failed.error and "Code" not in failed.error
    assert failed.details.startswith("Code ")


def test_order_of_the_queue(bench, large_image, tmp_path):
    bench.slow(0.25)
    jobs = bench.service.jobs
    ids = bench.add(
        large_image, large_sentinel2(tmp_path / "2", 11), large_sentinel2(tmp_path / "3", 12)
    )
    first, second, third = bench.begin(*ids)
    bench.under_way(first)
    jobs.move(third, 0)
    assert [j.id for j in jobs.jobs()] == [first, third, second]
    with pytest.raises(JobProblem):
        jobs.move(first, 1)


def test_land_and_fixed_objects_are_removed_with_a_reason(bench, large_image):
    # Land covers the south of the image, down from the middle.
    pixels = np.zeros((3000, 3000), "uint8")
    pixels[-252:, :] = 1  # 15.0 to 15.252 N
    make_land(bench.area / "land", "N15E048", pixels)
    (bench.area / "land" / "blocks.json").write_text(json.dumps(["N15E048"]))
    [image] = bench.add(large_image)
    with bench.service.jobs.store.transaction() as db:
        db.execute(
            """INSERT INTO fixed_object (lon, lat, kind, source, added_utc)
               VALUES (50.0779, 15.3655, 'platform', 'operator', 't')"""
        )
    bench.until(bench.begin(image)[0], "done")
    found = bench.service.targets.on_map(None)["features"]
    reasons = sorted(f["properties"]["removed"] for f in found)
    assert reasons.count("fixed_object") == 1 and reasons.count("land") == 1
    assert len(bench.shapes()) == len(found) - 2
    removed = next(f["properties"]["id"] for f in found if f["properties"]["removed"] == "land")
    bench.service.targets.change(removed, TargetChange(review="accepted"))
    assert removed in [r["DET_ID"] for r in bench.shapes()]


def test_the_earlier_radar_image_is_found(bench, tmp_path):
    ids = {}
    for number, (day, direction) in enumerate(
        {
            "2024-12-20": "DESCENDING",
            "2024-10-21": "DESCENDING",  # 60 days older
            "2024-11-14": "DESCENDING",  # 36 days older
            "2024-10-20": "ASCENDING",
            "2024-12-08": "DESCENDING",  # too recent
        }.items()
    ):
        product = make_sentinel1(
            tmp_path / f"S1A_IW_{number}.SAFE", f"{day}T14:51:00.123456", direction
        )
        [ids[day]] = bench.add(product)
    images = {i.id: i for i in bench.service.library.images()}
    assert images[ids["2024-12-20"]].earlier_image_id == ids["2024-10-21"]
    assert images[ids["2024-10-21"]].earlier_image_id is None


def test_moved_files_are_found_again_when_added_again(bench, large_image, tmp_path):
    [number] = bench.add(large_image)
    moved = tmp_path / "elsewhere" / large_image.name
    moved.parent.mkdir()
    large_image.rename(moved)
    assert bench.add(moved) == [number]
    assert bench.service.library.path(number) == moved.resolve()


def test_the_processor_limit_reaches_the_worker_and_is_kept(bench, large_image, monkeypatch):
    bench.slow(0.25)
    monkeypatch.setattr("psutil.cpu_count", lambda logical=True: 8)
    jobs = bench.service.jobs
    assert jobs.processor == "all" and jobs.threads is None
    [job] = bench.begin(*bench.add(large_image))
    bench.under_way(job)
    jobs.act(job, JobAction.PAUSE)
    bench.until(job, "paused")
    jobs.limit_processor("quarter")
    jobs.act(job, JobAction.RESUME)  # the limit counts for work that was already begun, too
    bench.under_way(job)
    order = json.loads((bench.folder / "jobs" / job / "order.json").read_text())
    assert order["threads"] == 2
    bench.until(job, "done")
    bench.service.close()
    bench.open()
    assert bench.service.jobs.processor == "quarter"


def test_low_disk_space_is_said(bench, large_image, monkeypatch):
    monkeypatch.setattr(jobs_module, "LEAST_FREE_BYTES", 10**18)
    [image] = bench.add(large_image)
    [job] = bench.begin(image)
    assert "disk is almost full" in bench.until(job, "failed").error


def test_the_service_never_loads_the_model_library():
    code = "import sys, visint_service.main; print('torch' in sys.modules)"
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert done.stdout.strip() == "False"


def test_the_operator_edits_the_map_of_fixed_objects(bench, large_image):
    [image] = bench.add(large_image)
    bench.until(bench.begin(image)[0], "done")
    targets = bench.service.targets
    count = len(bench.shapes())
    target = targets.on_map(None)["features"][0]["properties"]["id"]
    targets.change(target, TargetChange(review="accepted"))
    assert targets.set_fixed(target, True).filter_reason == "fixed_object"
    assert target not in [r["DET_ID"] for r in bench.shapes()]
    assert len(bench.shapes()) == count - 1 and len(targets.fixed_objects()["features"]) == 1
    # Another run of the same image leaves it out too.
    bench.until(bench.begin(image)[0], "done")
    [again] = [
        f["properties"] for f in targets.on_map(None)["features"] if f["properties"]["removed"]
    ]
    assert targets.set_fixed(again["id"], False).filter_reason is None
    assert len(bench.shapes()) == count and targets.fixed_objects()["features"] == []


def test_a_missed_target_is_drawn_and_corrected(bench, large_image):
    [image] = bench.add(large_image)
    targets = bench.service.targets
    line = Line(start=(50.10, 15.20), end=(50.10, 15.2018))
    target = targets.draw(NewTarget(image_id=image, line=line))
    assert (target.source, target.review, target.heading_deg) == ("manual", "accepted", 0)
    assert 199 < target.length_m < 201
    [row] = bench.shapes()  # also before the image was processed
    assert row["SOURCE"] == "manual" and row["REVIEW"] == "accepted"
    east = Line(start=(50.10, 15.20), end=(50.101, 15.20))
    target = targets.change(target.id, TargetChange(line=east, note="tanker"))
    assert (target.heading_deg, target.review, target.note) == (90, "edited", "tanker")
    with pytest.raises(JobProblem):
        targets.draw(NewTarget(image_id=image, line=Line(start=(50, 15), end=(50.1, 15))))
    # It stays when the image is processed, and many are decided together.
    bench.until(bench.begin(image)[0], "done")
    found = [f["properties"]["id"] for f in targets.on_map(None)["features"]]
    assert target.id in found and len(bench.shapes()) == len(found)
    targets.decide(Decisions(ids=found, review="declined"))
    assert bench.shapes() == []
    targets.decide(Decisions(ids=found[:2], review="unreviewed"))
    assert len(bench.shapes()) == 2


def test_the_score_cutoff_changes_without_a_new_run(bench, large_image):
    [image] = bench.add(large_image)
    bench.until(bench.begin(image)[0], "done")
    targets = bench.service.targets
    [record] = bench.service.library.images()
    count = record.targets
    assert record.cutoff == 0.8 and count == len(bench.shapes())
    keep = targets.on_map(None)["features"][0]["properties"]["id"]
    targets.change(keep, TargetChange(review="accepted"))
    targets.set_cutoff(image, 0.999)
    assert [r["DET_ID"] for r in bench.shapes()] == [keep]
    [record] = bench.service.library.images()
    assert (record.targets, record.to_review, record.removed) == (1, 0, 0)
    targets.set_cutoff(image, 0.5)
    assert len(bench.shapes()) == count


@pytest.mark.parametrize("with_images", [False, True])
def test_a_library_is_backed_up_and_restored_elsewhere(bench, large_image, tmp_path, with_images):
    [image] = bench.add(large_image)
    # In a drawn area, because the shapes in a backup are checked.
    jobs = bench.service.jobs.add(JobRequest(image_ids=[image], area=bench.image().footprint))
    bench.until(jobs[0].id, "done")
    targets = bench.service.targets
    found = [f["properties"]["id"] for f in targets.on_map(None)["features"]]
    targets.change(found[0], TargetChange(review="declined"))
    saved = tmp_path / "my backup.plusbackup"
    backup.make(bench.service.store, bench.folder, saved, with_images)
    other = tmp_path / "other computer"
    other.mkdir()
    (other / "project.db").write_bytes(b"")  # an empty library that was there before
    backup.prepare(other, saved, bench.service.plugins.now)
    service = Service(other, PLUGINS, bench.area, pictures=False)
    try:
        service.start()
        [record] = service.library.images()
        assert (record.id, record.targets, record.in_library) == (
            image,
            len(found) - 1,
            with_images,
        )
        path = service.library.path(image)
        assert path.exists() and path.is_relative_to(other) == with_images
        wait(
            lambda: (
                list((other / "output").glob("*.shp")) and not list((other / "output").glob(".*"))
            )
        )
        assert len(list((other / "output").glob("*.shp"))) == 1
        assert len(list(other.glob("before restore *"))) == 1
    finally:
        service.close()


def test_a_false_backup_is_refused(bench, tmp_path):
    path = tmp_path / "x.plusbackup"
    path.write_text("no")
    with pytest.raises(JobProblem):
        backup.prepare(bench.folder, path, bench.service.plugins.now)
    for name in ("../evil.txt", "images/../../evil.txt", "app.log", "C:/evil.txt"):
        with zipfile.ZipFile(path, "w") as file:
            file.writestr(name, "x")
        with pytest.raises(JobProblem):
            backup.prepare(bench.folder, path, bench.service.plugins.now)
    with zipfile.ZipFile(path, "w") as file:
        file.writestr("project.db", "not a database at all" * 100)
    with pytest.raises(JobProblem):
        backup.prepare(bench.folder, path, bench.service.plugins.now)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as file:
        file.writestr("project.db", bytes(range(256)) * 100)
    damaged = bytearray(path.read_bytes())
    damaged[42:60] = b"\xff" * 18
    path.write_bytes(damaged)
    with pytest.raises(JobProblem):
        backup.prepare(bench.folder, path, bench.service.plugins.now)
    assert not [p for p in bench.folder.iterdir() if p.name.startswith(".restore")]


def test_the_operator_corrects_the_motion(bench, large_image):
    [image] = bench.add(large_image)
    bench.until(bench.begin(image)[0], "done")
    targets = bench.service.targets
    target = targets.on_map(None)["features"][0]["properties"]["id"]
    with bench.service.store.transaction() as db:
        db.execute(
            """UPDATE detection SET motion = 'moving', motion_by = 'model', speed_kn = 17.5
                WHERE id = ?""",
            (target,),
        )
    found = targets.change(target, TargetChange(motion="standing"))
    assert (found.motion, found.motion_by, found.speed_kn) == ("standing", "operator", None)
    assert found.review == "edited"
    found = targets.change(target, TargetChange(motion="moving"))  # it was right after all
    assert (found.motion, found.motion_by, found.speed_kn) == ("moving", "operator", 17.5)


def test_runs_are_grouped_in_jobs(bench, tmp_path):
    first, second = bench.add(
        large_sentinel2(tmp_path / "a", 21), large_sentinel2(tmp_path / "b", 22)
    )
    groups, jobs = bench.service.groups, bench.service.jobs

    def within() -> dict:
        return {i.id: i.group_id for i in bench.service.library.images()}

    [run] = jobs.add(JobRequest(image_ids=[first], group=GroupChoice(name=" Week  51 ")))
    [week] = groups.all()
    assert week.name == "Week 51" and within() == {first: week.id, second: None}
    with pytest.raises(JobProblem, match="Stop its run"):
        groups.delete(week.id, "images")
    bench.until(run.id, "done")
    [again] = bench.begin(first)  # without a word about jobs it stays in its own
    bench.until(again, "done")
    [other] = jobs.add(JobRequest(image_ids=[second], group=GroupChoice(id=week.id)))
    bench.until(other.id, "done")
    assert set(within().values()) == {week.id}

    with pytest.raises(JobProblem, match="already a job"):
        groups.move([second], GroupChoice(name="week 51"))
    with pytest.raises(JobProblem, match="Give the job a name"):
        groups.rename(week.id, "  ")
    for step in (
        lambda: groups.move([second], GroupChoice(id="gone")),
        lambda: groups.rename("gone", "New"),
        lambda: jobs.add(JobRequest(image_ids=[second], group=GroupChoice(id="gone"))),
    ):
        with pytest.raises(JobProblem, match="no longer exists"):
            step()
    assert len(jobs.jobs()) == 2  # the refused one left no run behind

    # Only the job goes, then the runs with their targets, and at last the images.
    groups.delete(week.id, "nothing")
    assert groups.all() == [] and [i.targets for i in bench.service.library.images()] == [6, 6]
    groups.move([first, second], GroupChoice(name="Both"))
    groups.delete(groups.all()[0].id, "runs")
    assert jobs.jobs() == [] and [i.targets for i in bench.service.library.images()] == [0, 0]
    groups.move([first], GroupChoice(name="One"))
    groups.delete(groups.all()[0].id, "images")
    assert [i.id for i in bench.service.library.images()] == [second]
    assert (tmp_path / "a").is_dir()  # the operator's own files stay
