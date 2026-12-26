"""Opens a library with an installed copy, for update.ps1. `first` adds an image, `again` finds it."""

import json
import subprocess
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))
from tests.conftest import large_sentinel2

app, folder, turn = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
options = ["--folder", folder, "--models", app / "models", "--area", app / "area", "--air-gapped"]
service = subprocess.Popen(
    [app / "python" / "python.exe", "-I", "-m", "shipdet_service.main", *options, "--no-browser"],
    stdout=subprocess.PIPE,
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
    [image] = call("GET", "api/images")
    print(image["name"])
    call("POST", "api/close")
    assert service.wait(60) == 0
finally:
    service.kill()
