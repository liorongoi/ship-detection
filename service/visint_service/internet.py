"""The only place that contacts anything outside this computer (SEC-2).

It is off until the operator switches it on, and the choice is kept in the library folder. A map
server on the own network is the one exception: the operator adds it by its address, and it works
while the internet is off. Each time, the address must still belong to the own network.
"""

from __future__ import annotations

import http.client
import ipaddress
import json
import socket
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from .jobs import JobProblem

AGENT = "target-finder/0.2"
# The image providers and the background maps. Nothing else is ever contacted, but for the map
# services that the operator adds (`Internet.source`).
HOSTS = {
    "planetarycomputer.microsoft.com",
    "sentinel1euwest.blob.core.windows.net",
    "storage.googleapis.com",
    "tiles.maps.eox.at",
    "tile.openstreetmap.org",
    "tiles.openseamap.org",
    "copernicus-dem-90m.s3.amazonaws.com",
}
OFF = "Internet functions are switched off in Settings."


class NoAnswer(JobProblem):
    """The other side cannot be reached now, so it is worth trying again later."""


def _allowed(url: str) -> bool:
    parts = urllib.parse.urlsplit(url)
    return parts.scheme == "https" and parts.netloc in HOSTS


class _Redirects(urllib.request.HTTPRedirectHandler):
    """A provider may send us on only to an address that we would contact ourselves."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _allowed(newurl):
            raise urllib.error.URLError("sent on to an address that is not allowed")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class _SameServer(urllib.request.HTTPRedirectHandler):
    """A map service may send us on only within itself, so that a password goes nowhere else."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if _server(newurl) != _server(req.full_url):
            raise urllib.error.URLError("sent on to another server")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _server(url: str) -> tuple[str, str]:
    parts = urllib.parse.urlsplit(url)
    return parts.scheme, parts.netloc.lower()


def _own_network(host: str, port: int = 0) -> str | None:
    """The numeric address of a host on this computer or the own network, else None."""
    try:
        found = {str(one[4][0]) for one in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)}
        places = [ipaddress.ip_address(one.split("%")[0]) for one in found]
    except (OSError, ValueError):
        return None
    for place in places:
        # Link-local addresses belong to the machine itself, such as the keys of a cloud server.
        if not place.is_private or place.is_link_local or place.is_unspecified:
            return None
    return sorted(str(p) for p in places)[0] if places else None


def _near(base: type[http.client.HTTPConnection]) -> type[http.client.HTTPConnection]:
    """A connection to the address that was checked, whatever the name leads to a moment later."""

    class Near(base):
        def connect(self) -> None:
            address = _own_network(self.host, self.port)
            if address is None:
                raise OSError("not on the own network")
            self._create_connection = lambda _, *rest: socket.create_connection(
                (address, self.port), *rest
            )
            super().connect()

    return Near


class _NearHandler(urllib.request.HTTPSHandler, urllib.request.HTTPHandler):
    def http_open(self, req):
        return self.do_open(_near(http.client.HTTPConnection), req)

    def https_open(self, req):
        return self.do_open(_near(http.client.HTTPSConnection), req, context=self._context)


class Internet:
    def __init__(self, folder: Path, locked: bool = False) -> None:
        self._file, self.locked = folder / "online", locked
        # A file that exists or not cannot be half written.
        self._on = self._file.exists() and not locked

    @property
    def on(self) -> bool:
        return self._on

    def switch(self, on: bool) -> None:
        if on and self.locked:
            raise JobProblem("This copy of the app was installed without internet functions.")
        if on:
            self._file.touch()
        else:
            self._file.unlink(missing_ok=True)
        self._on = on

    def open(self, url: str, body: Any = None, start: int = 0, method: str | None = None):
        """An open answer, to be used in a `with` block."""
        if not self._on:
            raise JobProblem(OFF)
        if not _allowed(url):
            raise JobProblem("An address that is not safe was refused.")
        headers = {"user-agent": AGENT}
        if start:
            headers["range"] = f"bytes={start}-"
        if body is not None:
            headers["content-type"] = "application/json"
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(url, data, headers, method=method)  # noqa: S310
        return urllib.request.build_opener(_Redirects).open(request, timeout=60)

    def near(self, host: str) -> bool:
        """Whether a host is on this computer or the own network."""
        return _own_network(host) is not None

    def source(self, url: str, saved: str, local: bool, headers: dict[str, str]):
        """An open answer of a map service that the operator added under the address `saved`.

        What the service says about itself may name another server for its pictures. That one is
        asked without a password, over https, and never from the own network.
        """
        scheme = urllib.parse.urlsplit(url).scheme
        if scheme not in ("http", "https"):
            raise JobProblem("An address that is not safe was refused.")
        request = urllib.request.Request(url, None, {"user-agent": AGENT} | headers)  # noqa: S310
        if local:
            if _server(url)[1] != _server(saved)[1]:
                raise JobProblem("An address that is not safe was refused.")
            # No proxy, which could lead outside.
            opener = urllib.request.build_opener(
                urllib.request.ProxyHandler({}), _NearHandler, _SameServer
            )
            return opener.open(request, timeout=60)
        if not self._on:
            raise JobProblem(OFF)
        host = urllib.parse.urlsplit(url).hostname or ""
        if scheme != "https" or _own_network(host):
            raise JobProblem("A service on the internet needs an address with https.")
        return urllib.request.build_opener(_SameServer).open(request, timeout=60)

    def json(self, url: str, body: Any = None) -> Any:
        try:
            with self.open(url, body) as answer:
                return json.load(answer)
        except (OSError, ValueError) as error:
            raise NoAnswer(
                "The image provider does not answer. Check the internet connection."
            ) from error
