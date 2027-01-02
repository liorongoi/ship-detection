"""Finds images online, from providers that need no account (SRC-2 to SRC-6, SRC-10).

Microsoft Planetary Computer has the catalogue of both Sentinels and the Sentinel-1 files. The
Sentinel-2 files there are Level-2A, which the detector does not accept. The Level-1C product of
the same image comes from Google's public copy.
"""

from __future__ import annotations

import re
import urllib.parse
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta

from visint_contracts.api import FoundImage, SearchRequest
from visint_worker.area import inside

from .internet import Internet
from .jobs import JobProblem, _ring

CATALOGUE = "https://planetarycomputer.microsoft.com/api/stac/v1/search"
TOKEN = "https://planetarycomputer.microsoft.com/api/sas/v1/token/"  # noqa: S105
GOOGLE = "https://storage.googleapis.com/"
GOOGLE_LIST = GOOGLE + "storage/v1/b/gcp-public-data-sentinel-2/o"
COLLECTIONS = {"S1": "sentinel-1-grd", "S2": "sentinel-2-l2a"}
MOST_AT_ALL = 5000  # of one search, so that a slip does not fetch half the archive
MOST = 250
S1_FILES = ("vv", "vh", "safe-manifest", "schema-product-vv", "schema-product-vh")


@dataclass(frozen=True)
class RemoteFile:
    url: str
    name: str  # inside the product
    size: int
    md5: str | None  # base64


def search(internet: Internet, request: SearchRequest, known: Iterable[str]) -> list[FoundImage]:
    ring = _ring(request.area)
    if request.end < request.start:
        raise JobProblem("The first date must be before the last date.")
    days = (f"{request.start}T00:00:00Z", f"{request.end}T23:59:59Z")
    known = list(known)
    found = []
    for satellite in request.satellites:
        for item in _items(internet, satellite, ring, *days, request.most_cloud):
            record = _record(item, satellite, ring, known)
            if record.covered >= 0.001:  # else they only touch at the edge
                found.append(record)
    found.sort(key=lambda f: f.time_utc, reverse=True)
    return found


def every(
    internet: Internet,
    area: dict,
    satellites: Iterable[str],
    start: datetime,
    end: datetime,
    most_cloud: int,
) -> list[FoundImage]:
    """All images between two moments, also if they are more than one answer can hold."""
    ring = _ring(area)
    found: dict[str, FoundImage] = {}
    for satellite in satellites:
        spans = [(start, end)]
        while spans:
            since, to = spans.pop()
            if to <= since:
                continue
            words = [f"{moment:%Y-%m-%dT%H:%M:%SZ}" for moment in (since, to)]
            items = list(_items(internet, satellite, ring, *words, most_cloud, whole=True))
            if len(items) >= MOST and to - since > timedelta(hours=1):
                middle = since + (to - since) / 2
                spans += [(since, middle), (middle, to)]
                continue
            for item in items:
                if _usable(item, satellite):
                    record = _record(item, satellite, ring, [])
                    found[record.id] = record
            if len(found) > MOST_AT_ALL:
                raise JobProblem(
                    "More than 5,000 images fit. Choose a shorter time or a smaller area."
                )
    return sorted(found.values(), key=lambda f: f.time_utc)


def _usable(item: dict, satellite: str) -> bool:
    # The detector needs both polarisations of the wide mode (SRC-4).
    return satellite != "S1" or {"vv", "vh"} <= item["assets"].keys()


def _items(
    internet: Internet,
    satellite: str,
    ring: list,
    start: str,
    end: str,
    most_cloud: int,
    whole: bool = False,
) -> Iterable[dict]:
    """What the catalogue answers, the newest first. `whole` keeps what cannot be used too."""
    question = {
        "collections": [COLLECTIONS[satellite]],
        "intersects": {"type": "Polygon", "coordinates": [ring]},
        "datetime": f"{start}/{end}",
        "limit": MOST,
        "sortby": [{"field": "properties.datetime", "direction": "desc"}],
    }
    if satellite == "S2":
        question["query"] = {"eo:cloud_cover": {"lte": most_cloud}}
    else:
        question["query"] = {"sar:instrument_mode": {"eq": "IW"}}
    items = internet.json(CATALOGUE, question)["features"]
    return [item for item in items if whole or _usable(item, satellite)]


def _record(item: dict, satellite: str, ring: list, known: list[str]) -> FoundImage:
    about, number = item["properties"], item["id"]
    return FoundImage(
        id=number,
        satellite=satellite,
        time_utc=about["datetime"],
        cloud=about.get("eo:cloud_cover") if satellite == "S2" else None,
        footprint=item["geometry"],
        covered=_covered(ring, item["geometry"]),
        in_library=any(same_image(number, name) for name in known),
    )


def same_image(number: str, name: str) -> bool:
    """Whether a catalogue entry is the product that the library has under this name."""
    if number.startswith("S1"):
        return name.startswith(number)
    entry, product = number.split("_"), name.split("_")  # S2C_MSIL2A_<time>_R020_T40REN_<made>
    return len(product) > 5 and (entry[0], entry[2], entry[4]) == (
        product[0],
        product[2],
        product[5],
    )


def _outlines(geometry: dict) -> list:
    shapes = geometry["coordinates"]
    return [s[0] for s in ([shapes] if geometry["type"] == "Polygon" else shapes)]


def _covered(ring: list, geometry: dict) -> float:
    """The share of the area that the image covers, from a grid of points in the area."""
    xs, ys = [p[0] for p in ring], [p[1] for p in ring]
    steps = [(n + 0.5) / 24 for n in range(24)]
    points = [
        (min(xs) + a * (max(xs) - min(xs)), min(ys) + b * (max(ys) - min(ys)))
        for a in steps
        for b in steps
    ]
    points = [p for p in points if inside(*p, ring)]
    outlines = _outlines(geometry)
    seen = sum(any(inside(*p, outline) for outline in outlines) for p in points)
    return round(seen / len(points), 3) if points else 0.0


def item(internet: Internet, number: str) -> dict:
    kind = COLLECTIONS.get(number[:2])
    if kind is None or not re.fullmatch(r"\w{20,120}", number):
        raise JobProblem("This image is not known.")
    found = internet.json(CATALOGUE, {"collections": [kind], "ids": [number]})["features"]
    if not found:
        raise JobProblem("The provider no longer offers this image.")
    return found[0]


def earlier(internet: Internet, number: str) -> FoundImage | None:
    """The older Sentinel-1 image that helps to tell platforms from targets (SRC-10, DET-5)."""
    this = item(internet, number)
    about = this["properties"]
    taken = datetime.fromisoformat(about["datetime"])
    [outline, *_] = _outlines(this["geometry"])
    question = {
        "collections": [COLLECTIONS["S1"]],
        "intersects": this["geometry"],
        "datetime": f"{taken - timedelta(days=90):%Y-%m-%dT%H:%M:%SZ}/"
        f"{taken - timedelta(days=30):%Y-%m-%dT%H:%M:%SZ}",
        "limit": MOST,
        "query": {
            "sat:orbit_state": {"eq": about["sat:orbit_state"]},
            "sar:instrument_mode": {"eq": "IW"},
        },
    }
    best = None
    for other in internet.json(CATALOGUE, question)["features"]:
        if not {"vv", "vh"} <= other["assets"].keys():
            continue
        record = _record(other, "S1", outline, [])
        apart = abs((taken - record.time_utc).days - 60)
        if record.covered >= 0.9 and (best is None or apart < best[0]):
            best = (apart, record)
    return best[1] if best else None


def files(internet: Internet, number: str) -> tuple[str, list[RemoteFile]]:
    """The name of a product and what must be fetched for it."""
    found = item(internet, number)
    if number.startswith("S1"):
        folder = urllib.parse.urlsplit(found["assets"]["vv"]["href"]).path.split("/measurement/")[0]
        name = folder.rsplit("/", 1)[-1]
        token = signature(internet)
        listed = []
        for key in S1_FILES:
            if key not in found["assets"]:
                continue
            url = found["assets"][key]["href"]
            with internet.open(f"{url}?{token}", method="HEAD") as answer:
                size, md5 = int(answer.headers["content-length"]), answer.headers["content-md5"]
            listed.append(RemoteFile(url, url.split(f"/{name}/", 1)[1], size, md5))
        return f"{name}.SAFE", listed
    satellite, _, taken, orbit, tile, _ = number.split("_")
    start = f"tiles/{tile[1:3]}/{tile[3]}/{tile[4:]}/{satellite}_MSIL1C_{taken}_"
    listed = []
    page = ""
    while True:
        ask = {"prefix": start, "fields": "nextPageToken,items(name,size,md5Hash)"}
        if page:
            ask["pageToken"] = page
        answer = internet.json(f"{GOOGLE_LIST}?{urllib.parse.urlencode(ask)}")
        listed += answer.get("items", [])
        page = answer.get("nextPageToken", "")
        if not page:
            break
    listed = [entry for entry in listed if f"_{orbit}_" in entry["name"]]
    if not listed:
        raise JobProblem("The Level-1C product of this image is not available yet. Try later.")
    # An image that was processed again is there twice. The newest processing counts.
    name = max(entry["name"].split("/")[4] for entry in listed)
    return name, [
        RemoteFile(
            f"{GOOGLE}gcp-public-data-sentinel-2/{urllib.parse.quote(entry['name'])}",
            entry["name"].split(f"/{name}/", 1)[1],
            int(entry["size"]),
            entry.get("md5Hash"),
        )
        for entry in listed
        if entry["name"].split("/")[4] == name and not entry["name"].endswith("/")
    ]


def megabytes(internet: Internet, number: str) -> float:
    """What a download of this image fetches (SRC-6)."""
    return round(sum(file.size for file in files(internet, number)[1]) / 1e6, 1)


def signature(internet: Internet) -> str:
    """Lets anyone read the Sentinel-1 files for about an hour."""
    return internet.json(TOKEN + COLLECTIONS["S1"])["token"]
