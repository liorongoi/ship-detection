"""Opens a library with an installed copy, for update.ps1.

`first` adds an image, begins to search it, and leaves the app open, as people do. `again` finds
the image and its job.
"""

import json
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))
from tests.conftest import large_sentinel2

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

    print(call("GET", "api/status")["version"])
    if turn == "first":
        image = large_sentinel2(folder.parent / "images of the update")
        [added] = call("POST", "api/images", {"paths": [str(image)]})
        assert added["image"], added
        call("POST", "api/jobs", {"image_ids": [added["image"]["id"]]})
        end = time.monotonic() + 180
        while not call("GET", "api/now")["jobs"][0]["progress"]:
            assert time.monotonic() < end, call("GET", "api/now")
            time.sleep(0.2)
    [image] = call("GET", "api/images")
    [job] = call("GET", "api/now")["jobs"]
    print(image["name"], job["state"], round(job["progress"], 2))
    if turn == "again":
        assert job["state"] in ("paused", "done") and job["progress"], job
        call("POST", "api/close")
        assert service.wait(60) == 0
except BaseException:
    service.kill()
    raise
