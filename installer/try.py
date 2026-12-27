"""Uses an installed copy as an operator would: self-test, then one image from start to shapefile.

    python installer/try.py "C:/.../VISINT Baseline"

Run it from the repository, with the development tools installed. The installed copy uses only
its own Python.
"""

import json
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))
from tests.conftest import large_sentinel2

app = Path(sys.argv[1])
python = app / "python" / ("python.exe" if sys.platform == "win32" else "bin/python3")
plugins = app / "plugins"

subprocess.run(
    [python, "-I", "-m", "visint_worker.cli", "selftest", "--plugins", plugins, "--cpu"], check=True
)

with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temporary:
    folder = Path(temporary) / "מטרות ü"
    image = large_sentinel2(Path(temporary) / "my images")
    chat = app / "chat"
    options = ["--folder", folder, "--plugins", plugins, "--area", app / "area", "--no-browser"]
    if chat.is_dir():
        options += ["--chat", chat, "--chat-on-processor"]
    service = subprocess.Popen(
        [python, "-I", "-m", "visint_service.main", *options], stdout=subprocess.PIPE, text=True
    )
    base, _, key = service.stdout.readline().strip().partition("/#key=")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def call(method, path, body=None, seconds=1800):
        headers = {"x-visint-session": key, "content-type": "application/json"}
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(f"{base}/{path}", data, headers, method=method)
        with opener.open(request, timeout=seconds) as answer:
            content = answer.read()
            kind = answer.headers.get_content_type()
        return json.loads(content) if content and kind == "application/json" else content

    def ended(job):
        return job if job["state"] in ("done", "failed") else None

    def wait(check, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if answer := check():
                return answer
            time.sleep(1)
        raise SystemExit(f"Waited too long. {call('GET', 'api/now')}")

    try:
        assert b'<div id="root">' in call("GET", "")
        packages = call("GET", "api/status")["packages"]
        assert packages["coastline"] and packages["background"], packages
        algorithms = call("GET", "api/algorithms")
        assert not algorithms["problems"] and algorithms["ready"], algorithms
        choice = next((a for a in algorithms["installed"] if "S2" in a["satellites"]), None)
        if choice is None:
            raise SystemExit("No plug-in reads Sentinel-2, so no image was tried")
        call("PUT", "api/algorithms", {"name": choice["name"]})
        assert len(call("GET", "api/land/light/5/20/13")) > 500
        [added] = call("POST", "api/images", {"paths": [str(image)]})
        assert added["problem"] is None, added
        started = time.monotonic()
        call("POST", "api/jobs", {"image_ids": [added["image"]["id"]]})
        done = wait(lambda: ended(call("GET", "api/now")["jobs"][0]), 600)
        assert done["state"] == "done", done
        print(f"{done['targets_so_far']} targets in {time.monotonic() - started:.0f} s")
        picture = wait(lambda: (i := call("GET", "api/images")[0])["views"] and i, 120)
        saved = wait(lambda: call("GET", "api/images")[0]["shapefile"], 20)
        assert Path(saved).stem == picture["name"]
        for part in (".shp", ".shx", ".dbf", ".prj", ".cpg"):
            assert Path(saved).with_suffix(part).stat().st_size > 0
        assert call("GET", "api/status")["chat"] == ("ready" if chat.is_dir() else "none")
        if chat.is_dir():
            started = time.monotonic()
            for n in range(1, 4):  # the made-up image holds no real target
                (west, north), east = picture["footprint"]["coordinates"][0][0][:2], n / 1000
                line = {"start": [west + east, north - 0.01], "end": [west + east, north - 0.009]}
                call("POST", "api/targets", {"image_id": picture["id"], "line": line})
            picture = call("GET", "api/images")[0]
            question = {"text": "How many targets are there in all?"}
            last = json.loads(call("POST", "api/chat", question).splitlines()[-1])
            print(f"{last} in {time.monotonic() - started:.0f} s")
            count = str(picture["targets"])
            assert last["answer"]["basis"] == "data" and count in last["answer"]["text"], last
            assert "target" in last["answer"]["text"], last  # it once answered in French
        call("POST", "api/close")
        assert service.wait(30) == 0
        print("The installed app passed")
    finally:
        service.kill()
        log = folder / "app.log"
        print(log.read_text("utf-8")[-3000:] if log.is_file() else "no log")
