"""Uses the installed server as its people would. Run by inside.sh with the installed Python.

python -I use.py first ADDRESS_WITH_KEY CERTIFICATE     everything once
python -I use.py again ADDRESS_WITH_KEY CERTIFICATE     what must still be there after an update
"""

import json
import ssl
import sys
import time
import urllib.error
import urllib.request

step, link, certificate = sys.argv[1:]
base, _, secret = link.partition("/#key=")
trusted = ssl.create_default_context(cafile=certificate)  # checks the name of the server as well


class Person:
    def __init__(self, secret):
        handler = urllib.request.HTTPSHandler(context=trusted)
        self._open = urllib.request.build_opener(urllib.request.ProxyHandler({}), handler).open
        self._secret = secret

    def __call__(self, method, path, body=None):
        headers = {"x-visint-session": self._secret, "content-type": "application/json"}
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(f"{base}/{path}", data, headers, method=method)
        with self._open(request, timeout=120) as answer:
            content = answer.read()
            kind = answer.headers.get_content_type()
        return json.loads(content) if content and kind == "application/json" else content

    def refused(self, *what):
        try:
            self(*what)
        except urllib.error.HTTPError as error:
            return error.code
        raise AssertionError(f"{what} was allowed")


def wait(check, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if found := check():
            return found
        time.sleep(1)
    raise SystemExit(f"Waited too long. {boss('GET', 'api/now')}")


boss = Person(secret)
assert b'<div id="root">' in boss("GET", "")
assert boss("GET", "api/status")["me"]["administrator"]

if step == "again":
    [image] = boss("GET", "api/images")
    assert image["targets"] > 0
    assert sorted(one["name"] for one in boss("GET", "api/people")) == ["Dana", "operator"]
    installed = [one["name"] for one in boss("GET", "api/algorithms")["installed"]]
    assert installed == ["bright-spots", "ships"], installed
    print("Everything is still there")
    sys.exit()

# Somebody without a link gets the page, which holds nothing, and no answers.
assert Person("a guess").refused("GET", "api/images") == 403
packages = boss("GET", "api/status")["packages"]
assert packages["coastline"] and packages["background"], packages

member = Person(
    boss("POST", "api/people", {"name": "Dana", "role": "member"})["address"].partition("#key=")[2]
)
assert member("GET", "api/status")["me"]["name"] == "Dana"
member.refused("POST", "api/people", {"name": "Eve", "role": "administrator"})
member.refused("POST", "api/close")
member.refused("POST", "api/images", {"paths": ["/etc/passwd"]})
member.refused("GET", "api/server-files?path=/etc")

boss("PUT", "api/algorithms", {"name": "bright-spots"})
[root] = member("GET", "api/server-files")["entries"]
[image] = member("GET", f"api/server-files?path={root['path']}")["entries"]
[added] = member("POST", "api/images", {"paths": [image["path"]]})
assert added["problem"] is None, added
started = time.monotonic()
member("POST", "api/jobs", {"image_ids": [added["image"]["id"]]})


def ended():
    job = boss("GET", "api/now")["jobs"][0]
    return job if job["state"] in ("done", "failed") else None


done = wait(ended, 600)
assert done["state"] == "done" and done["targets_so_far"] > 0, done
print(f"{done['targets_so_far']} targets in {time.monotonic() - started:.0f} s")
wait(lambda: member("GET", "api/images")[0]["shapefile"], 60)
address = member("POST", "api/fetch", {"shapefile_of": added["image"]["id"]})
assert member("GET", address.lstrip("/"))[:2] == b"PK"
print("Two people used the server")
