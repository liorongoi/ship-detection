"""Opens a library with an installed copy, for update.ps1.

`first` adds images, begins to search them, and leaves the app open, as people do. `again` finds
the images and their jobs, paused, and lets the next one finish.
"""

import json
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))
from tests.conftest import large_sentinel2

IMAGES = 10  # enough that the search still runs when Setup closes the app
app, folder, turn = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
options = ["--folder", folder, "--models", app / "models", "--area", app / "area", "--air-gapped"]
service = subprocess.Popen(
    # As the icon does it: a program without a window.
    [app / "python" / "pythonw.exe", "-I", "-m", "shipdet_service.main", *options, "--no-browser"],
    stdin=subprocess.DEVNULL,
    stdout=subprocess.PIPE,
    stderr=subprocess.DEVNULL,
    text=True,
)
try:
    base, _, key = service.stdout.readline().strip().partition("/#key=")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def call(method, path, body=None):
        headers = {"x-shipdet-session": key, "content-type": "application/json"}
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(f"{base}/{path}", data, headers, method=method)
        with opener.open(request, timeout=300) as answer:
            return json.loads(answer.read() or "null")

    def wait_for(state, count=1):
        end = time.monotonic() + 600
        while (states := [job["state"] for job in call("GET", "api/now")["jobs"]]).count(
            state
        ) < count:
            assert time.monotonic() < end and "failed" not in states, states
            time.sleep(0.2)

    print(call("GET", "api/status")["version"])
    if turn == "first":
        places = folder.parent / "images of the update"
        images = [str(large_sentinel2(places, day)) for day in range(10, 10 + IMAGES)]
        added = [one["image"]["id"] for one in call("POST", "api/images", {"paths": images})]
        call("POST", "api/jobs", {"image_ids": added})
        wait_for("done")  # and the others are still to come
    jobs = call("GET", "api/now")["jobs"]
    print(len(call("GET", "api/images")), "images,", *(job["state"] for job in jobs))
    assert len(jobs) == IMAGES
    if turn == "again":
        assert {job["state"] for job in jobs} == {"paused", "done"}
        paused = [job for job in jobs if job["state"] == "paused"]
        call("POST", f"api/jobs/{paused[0]['id']}/resume")
        wait_for("done", IMAGES - len(paused) + 1)
        call("POST", "api/close")
        assert service.wait(60) == 0
except BaseException:
    service.kill()
    raise
