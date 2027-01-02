"""The only place that contacts anything outside this computer (SEC-2).

It is off until the operator switches it on, and the choice is kept in the library folder. A map
server on the own network is the one exception: the operator adds it by its address, and it works
while the internet is off. Each time, the address must still belong to the own network.
"""

from __future__ import annotations

import contextlib
import http.client
import ipaddress
import json
import re
import socket
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Sequence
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
        if not _plain(newurl) or _server(newurl) != _server(req.full_url):
            raise urllib.error.URLError("sent on to another server")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _server(url: str) -> tuple[str, str]:
    parts = urllib.parse.urlsplit(url)
    return parts.scheme, parts.netloc.lower()


# Only these. What Python calls private also holds ranges that lead to the internet by a tunnel.
OWN = [
    ipaddress.ip_network(one)
    for one in ("127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "::1", "fc00::/7")
]


def _plain(url: str) -> bool:
    """Whether the server is written so that every reader of an address finds the same one."""
    server = urllib.parse.urlsplit(url).netloc
    return bool(re.fullmatch(r"([\w.-]+|\[[0-9a-fA-F:.]+\])(:\d{1,5})?", server, re.ASCII))


def _places(host: str, port: int = 0) -> list[Any]:
    """The numeric addresses of a host. Empty if it has none."""
    try:
        # In the order of the system, which knows whether this computer has IPv6.
        found = [str(one[4][0]) for one in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)]
        return [ipaddress.ip_address(one.split("%")[0]) for one in dict.fromkeys(found)]
    except (OSError, ValueError):
        return []


def _own_network(host: str, port: int = 0) -> list[str]:
    """The numeric addresses of a host on this computer or the own network, else none."""
    places = _places(host, port)
    # An address that belongs to the machine itself, such as the keys of a cloud server, is not in.
    near = all(any(p.version == n.version and p in n for n in OWN) for p in places)
    return [str(place) for place in places] if near else []


def _far_away(host: str, port: int = 0) -> list[str]:
    """The numeric addresses of a host on the internet. None if one is of the own network."""
    places = _places(host, port)
    far = all(p.is_global and not p.is_multicast and not _wrapped(p) for p in places)
    return [str(place) for place in places] if far else []


def _wrapped(place: Any) -> bool:
    """An IPv6 address that stands for another one of IPv4."""
    if place.version == 4:
        return False
    return bool(place.ipv4_mapped or place.sixtofour or place.teredo) or place in NAT64


NAT64 = ipaddress.ip_network("64:ff9b::/32")


def _checked(
    base: type[http.client.HTTPConnection], check: Callable[[str, int], list[str]]
) -> type[http.client.HTTPConnection]:
    """A connection to the address that was checked, whatever the name leads to a moment later."""

    class Checked(base):
        def connect(self) -> None:
            addresses = check(self.host, self.port)
            if not addresses:
                raise OSError("not where this service may be")

            def reach(_: Any, *rest: Any) -> socket.socket:
                for address in addresses[:-1]:
                    with contextlib.suppress(OSError):
                        return socket.create_connection((address, self.port), *rest)
                return socket.create_connection((addresses[-1], self.port), *rest)

            self._create_connection = reach
            super().connect()

    return Checked


class _Direct(urllib.request.HTTPSHandler, urllib.request.HTTPHandler):
    def __init__(self, check: Callable[[str, int], list[str]]) -> None:
        super().__init__()
        self._check = check

    def http_open(self, req):
        return self.do_open(_checked(http.client.HTTPConnection, self._check), req)

    def https_open(self, req):
        kind = _checked(http.client.HTTPSConnection, self._check)
        return self.do_open(kind, req, context=self._context)


NOT_NAMED = (
    "This map service is on the server's own network. Whoever runs the server must allow it first."
)


class Internet:
    def __init__(
        self, folder: Path, locked: bool = False, near: Sequence[str] | None = None
    ) -> None:
        """`near` names the map services of the own network that may be asked, or None for all.

        On a shared server somebody far away adds them, who must not reach what the server reaches.
        """
        self._near = None if near is None else {one.lower() for one in near}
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
        return bool(_own_network(host))

    def source(self, url: str, saved: str, local: bool, headers: dict[str, str]):
        """An open answer of a map service that the operator added under the address `saved`.

        What the service says about itself may name another server for its pictures. That one is
        asked without a password, over https, and never from the own network.
        """
        parts = urllib.parse.urlsplit(url)
        if parts.scheme not in ("http", "https") or not _plain(url):
            raise JobProblem("An address that is not safe was refused.")
        request = urllib.request.Request(url, None, {"user-agent": AGENT} | headers)  # noqa: S310
        direct = urllib.request.ProxyHandler({})
        if local:
            if _server(url) != _server(saved):
                raise JobProblem("An address that is not safe was refused.")
            if self._near is not None and not self._near & {parts.netloc.lower(), parts.hostname}:
                raise JobProblem(NOT_NAMED)
            # No proxy, which could lead outside.
            opener = urllib.request.build_opener(direct, _Direct(_own_network), _SameServer)
            return opener.open(request, timeout=60)
        if not self._on:
            raise JobProblem(OFF)
        host = parts.hostname or ""
        if parts.scheme != "https":
            raise JobProblem("A service on the internet needs an address with https.")
        if "https" in urllib.request.getproxies() and not urllib.request.proxy_bypass(host):
            # The proxy looks the name up. Ours may be unknown here, but must not be a near one.
            if _places(host) and not _far_away(host):
                raise JobProblem("An address that is not safe was refused.")
            return urllib.request.build_opener(_SameServer).open(request, timeout=60)
        opener = urllib.request.build_opener(direct, _Direct(_far_away), _SameServer)
        return opener.open(request, timeout=60)

    def json(self, url: str, body: Any = None) -> Any:
        try:
            with self.open(url, body) as answer:
                return json.load(answer)
        except (OSError, ValueError) as error:
            raise NoAnswer(
                "The image provider does not answer. Check the internet connection."
            ) from error
