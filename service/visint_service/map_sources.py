"""Map services and heights that the operator can choose (GEO-2).

A source is a map to compare images with, which can also lie under them on the map, or a height
model of the land. It comes from the internet, from a server on the own network, or from files on
this computer. What a service offers is read as in georeg (georeg.connectors), the operator's
geo-registration program.

Passwords stay in one file of the library folder. Windows seals them for this user, and a backup
does not hold them.
"""

from __future__ import annotations

import base64
import http.client
import json
import logging
import os
import threading
import time
import urllib.error
import urllib.parse
import uuid
from collections.abc import Callable, Iterator
from dataclasses import asdict, replace
from itertools import islice
from pathlib import Path
from typing import Any

from visint_contracts.api import (
    Source,
    SourceAdd,
    SourceCheck,
    SourceLayer,
    SourceLook,
    SourceOffer,
)

from .internet import Internet, NoAnswer
from .map_addresses import (
    cleaned,
    has_marks,
    keys_of,
    same_server,
    sealed_keys,
    signed,
    with_query,
)
from .map_model import COPERNICUS, Kept, Offer, Piece
from .map_pieces import DEEPEST, deepest, look_at, map_tile, pieces_of
from .map_services import REFUSED, describe, kinds_of, question, read, read_coverage
from .orthophotos import Orthophotos
from .problems import JobProblem
from .sealed import seal, unseal

log = logging.getLogger("visint.map_sources")

FILE = "sources.json"
MOST_ANSWER, MOST_PICTURE, MOST_HEIGHTS = 30 * 10**6, 20 * 10**6, 80 * 10**6  # bytes
LONGEST_S = 120  # for one answer
MOST_LAYERS, MOST_SOURCES = 2000, 50
KINDS = {b"\x89PN": "image/png", b"\xff\xd8\xff": "image/jpeg", b"RIF": "image/webp"}
TIFF = (b"II*\x00", b"MM\x00*", b"II+\x00", b"MM\x00+")
HEIGHT_FILES = (".tif", ".tiff", ".dt0", ".dt1", ".dt2", ".hgt")
MOST_HEIGHT_FILES = 5000
CREDITS = {
    "sentinel2": "Sentinel-2 cloudless by EOX (Copernicus data 2020)",
    "copernicus": "Copernicus DEM GLO-90 © DLR e.V. and Airbus Defence and Space GmbH, "
    "provided under COPERNICUS by the European Union and ESA",
}


BUILT_IN = (
    Kept(
        "sentinel2",
        "map",
        "online",
        "Sentinel-2 cloudless",
        "https://tiles.maps.eox.at/wmts/1.0.0/s2cloudless-2020_3857/default/g/{z}/{y}/{x}.jpg",
        False,
        about={"deepest": 14},
        credit=CREDITS["sentinel2"],
        built_in=True,
    ),
    Kept(
        "copernicus",
        "heights",
        "online",
        "Copernicus heights, 90 m",
        COPERNICUS,
        False,
        credit=CREDITS["copernicus"],
        built_in=True,
    ),
)


class Sources:
    def __init__(
        self,
        folder: Path,
        internet: Internet,
        orthophotos: Orthophotos,
        changed: Callable[[], None] = lambda: None,
    ) -> None:
        self._file, self.internet, self.orthophotos = folder / FILE, internet, orthophotos
        self._changed = changed
        self._lock = threading.Lock()
        self._kept: dict[str, Kept] = {}
        try:
            for one in json.loads(self._file.read_text("utf-8")):
                kept = Kept(**one)
                self._kept[kept.id] = kept
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError):
            log.exception("the list of map services cannot be read")

    # ---- the list ----

    def all(self) -> list[Source]:
        photos = [
            Source(id=o.id, purpose="map", kind="file", name=o.name, place="", local=True)
            for o in self.orthophotos.all()
        ]
        with self._lock:
            kept = sorted(self._kept.values(), key=lambda k: k.name.lower())
        return [*photos, *(self._shown(one) for one in (*kept, *BUILT_IN))]

    def _shown(self, one: Kept) -> Source:
        problem = None
        if one.kind == "folder":
            if not Path(one.address).is_dir():
                problem = "This folder is not there any more."
        elif not one.local and not self.internet.on:
            problem = "It needs the internet, which is switched off in Settings."
        place = one.address if one.kind == "folder" else urllib.parse.urlsplit(one.address).netloc
        return Source(
            id=one.id,
            purpose=one.purpose,
            kind=one.kind,
            name=one.name,
            place=place,
            layer=one.about.get("title", one.layer),
            local=one.local,
            built_in=one.built_in,
            problem=problem,
            credit=one.credit,
            deepest=deepest(one),
        )

    def shown(self, number: str) -> Source | None:
        return next((one for one in self.all() if one.id == number), None)

    def find(self, number: str, purpose: str | None = None) -> Kept:
        with self._lock:
            one = self._kept.get(number) or next((b for b in BUILT_IN if b.id == number), None)
        if one is None or (purpose and one.purpose != purpose):
            raise JobProblem("This map or height source is not in the list any more.")
        return one

    def remove(self, number: str) -> None:
        if self.orthophotos.picture(number):
            self.orthophotos.remove(number)
            return
        with self._lock:
            if self._kept.pop(number, None) is None:
                return
            self._save()
        self._changed()

    def _save(self) -> None:
        new = self._file.with_name(FILE + ".new")
        text = json.dumps([asdict(one) for one in self._kept.values()], ensure_ascii=False)
        with os.fdopen(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as file:
            file.write(text)
        os.replace(new, self._file)

    def _keep(self, one: Kept) -> Source:
        with self._lock:
            if len(self._kept) >= MOST_SOURCES:
                raise JobProblem("There are too many services. Remove one that you do not use.")
            self._kept[one.id] = one
            self._save()
        self._changed()
        return self._shown(one)

    # ---- adding ----

    def add_folder(self, path: Path) -> Source:
        """Heights from files of the operator, which stay where they are."""
        if not path.is_dir():
            raise JobProblem("This folder is not there any more.")
        if next(height_files(path), None) is None:
            raise JobProblem(
                f"{path.name} holds no height files. GeoTIFF, DTED and HGT files can be used."
            )
        return self._keep(
            Kept(uuid.uuid4().hex, "heights", "folder", path.name or str(path), str(path), True)
        )

    def look(self, request: SourceLook) -> SourceOffer:
        """What a service offers. The kind of the service is found out from its answer."""
        one, offer = self._ask(request)
        return SourceOffer(
            kind=one.kind,
            title=offer.title or urllib.parse.urlsplit(one.address).netloc,
            local=one.local,
            layers=[SourceLayer(name=x.name, title=x.title) for x in offer.layers[:MOST_LAYERS]],
        )

    def add(self, request: SourceAdd) -> Source:
        one, offer = self._ask(request)
        layer = next((x for x in offer.layers if x.name == request.layer), None)
        if offer.layers and layer is None:
            raise JobProblem("Choose one of the layers that the service offers.")
        one = replace(one, name=request.name.strip() or one.name)
        if layer:
            one = replace(one, layer=layer.name, about=one.about | {"title": layer.title})
            if one.kind in ("wms", "wmts"):
                one = replace(one, about=one.about | layer.about)
            if one.kind == "wcs":
                one = read_coverage(one, self._get(one, describe(one)))
        return self._keep(one)

    def _ask(self, request: SourceLook) -> tuple[Kept, Offer]:
        address, extra = cleaned(request.address)
        host = urllib.parse.urlsplit(address).hostname or ""
        one = Kept(
            uuid.uuid4().hex,
            request.purpose,
            "",
            host,
            address,
            self.internet.near(host),
            user=request.user,
            password=seal(request.password),
            about=sealed_keys(extra),
        )
        if not one.local and not self.internet.on:
            raise JobProblem(
                "This address is on the internet, which is switched off in Settings. "
                "A server on your own network works without it."
            )
        return self._recognise(one)

    def _recognise(self, one: Kept) -> tuple[Kept, Offer]:
        problem: JobProblem | None = None
        for kind in kinds_of(one):
            if kind == "xyz":  # map tiles have no way to say what they are
                return replace(one, kind="xyz", about=one.about | {"deepest": 19}), Offer("", [])
            try:
                return read(one, kind, self._get(one, question(one, kind)))
            except JobProblem as error:
                problem = error if isinstance(error, NoAnswer) or not problem else problem
        assert problem is not None  # noqa: S101
        raise problem

    # ---- requests ----

    def _get(self, one: Kept, url: str, most: int = MOST_ANSWER) -> bytes:
        headers = {}
        # A key, a user and a password go only to the server that they were given for.
        if same_server(url, one.address):
            extra = keys_of(one)
            url = with_query(url, extra) if extra else url
            if has_marks(url):
                url = signed(url, one)
            elif one.user or one.password:
                words = f"{one.user}:{unseal(one.password)}".encode()
                headers["authorization"] = f"Basic {base64.b64encode(words).decode()}"
        # From here on the address may hold a password. It is in the errors too, so they end here.
        try:
            with self.internet.source(url, one.address, one.local, headers) as answer:
                content = _whole(answer, most)
        except urllib.error.HTTPError as error:
            code = error.code
            if code in (401, 403):
                raise JobProblem(REFUSED) from None
            if code in (400, 404, 204):
                raise Missing("The service has nothing at this place.") from None
            raise NoAnswer("The map service does not answer. Try again later.") from None
        except (OSError, http.client.HTTPException, ValueError):
            raise NoAnswer(
                "The map service does not answer. Check the address and the connection."
            ) from None
        return content

    def fetch(self, one: Kept, piece: Piece) -> bytes | None:
        """The picture or heights of one piece as they came, or None if there are none."""
        try:
            most = MOST_HEIGHTS if one.purpose == "heights" else MOST_PICTURE
            content = self._get(one, piece.url, most)
        except Missing:
            return None
        right = content[:4] in TIFF if one.purpose == "heights" else content[:3] in KINDS
        return content if right else None

    def check(self, number: str) -> SourceCheck:
        """Asks for one small picture, or for heights, and says how long it took."""
        if self.orthophotos.picture(number):
            return SourceCheck(seconds=0, about="It is a file on this computer.")
        one = self.find(number)
        began = time.monotonic()
        if one.kind == "folder":
            count = sum(1 for _ in height_files(Path(one.address)))
            if not count:
                raise JobProblem("This folder is not there any more.")
            return SourceCheck(seconds=0, about=f"Height files found: {count}")
        if one.purpose == "heights":
            if one.id == "copernicus":
                self._get(one, f"{COPERNICUS}/tileList.txt")
            elif not any(self.fetch(one, p) for p in islice(pieces_of(one, look_at(one), 30), 1)):
                raise JobProblem("The service answers, but gave no heights. Choose another layer.")
            return SourceCheck(seconds=round(time.monotonic() - began, 1), about="It answers.")
        pieces = pieces_of(one, look_at(one), 40_000 if one.kind in ("wms", "arcgis") else 1e6)
        for piece in islice(pieces, 4):
            if content := self.fetch(one, piece):
                kind = KINDS[content[:3]]
                picture = f"data:{kind};base64,{base64.b64encode(content).decode()}"
                return SourceCheck(
                    seconds=round(time.monotonic() - began, 1), picture=picture, about="It answers."
                )
        raise JobProblem("The service answers, but gave no picture. Choose another layer.")

    def tile(self, number: str, z: int, x: int, y: int) -> tuple[bytes, str] | None:
        """A piece of the map background. None if there is none, or it cannot be had now."""
        try:
            one = self.find(number, "map")
        except JobProblem:
            return None
        if not (0 <= z <= DEEPEST and 0 <= x < 2**z and 0 <= y < 2**z):
            return None
        if not one.local and not self.internet.on:
            return None
        if (piece := map_tile(one, z, x, y)) is None:
            return None
        try:
            content = self.fetch(one, piece)
        except JobProblem:
            return None  # the map's own background stays visible
        return (content, KINDS[content[:3]]) if content else None


def _whole(answer: Any, most: int) -> bytes:
    """All of an answer, if it is not too large and does not trickle in for ever."""
    end, parts, size = time.monotonic() + LONGEST_S, [], 0
    while part := answer.read1(1 << 16):  # what has come, without waiting for more
        parts.append(part)
        size += len(part)
        if size > most:
            raise JobProblem("The map service gave an answer that is too large.")
        if time.monotonic() > end:
            raise TimeoutError
    return b"".join(parts)


class Missing(JobProblem):
    """The service is there, but not this piece."""


def height_files(folder: Path) -> Iterator[Path]:
    """The height files in a folder and the folders in it, as many as are sensible."""
    count = 0
    for place, _, names in os.walk(folder):
        for name in sorted(names):
            if name.lower().endswith(HEIGHT_FILES):
                yield Path(place) / name
                count += 1
                if count >= MOST_HEIGHT_FILES:
                    return
