"""The addresses of map services, and the user and password that may be in one (SEC-5)."""

from __future__ import annotations

import re
import urllib.parse
from typing import Any

from .map_model import Kept
from .problems import JobProblem
from .sealed import unseal

# Some services want the user and the password inside the address. There they are only marked, and
# they are put in at the last moment, so that no password is written down or shown with it.
MARKS = {"{user}": "user", "{password}": "password"}


def cleaned(address: str) -> tuple[str, dict[str, str]]:
    """The address of a service without the question in it, and what else was in that question.

    What is left over is often a key that the service wants to see every time.
    """
    address = address.strip()
    if "://" not in address:
        address = f"https://{address}"
    try:
        parts = urllib.parse.urlsplit(address)
        host = parts.hostname
        _ = parts.port
    except ValueError:
        host = None
    if not host or parts.scheme not in ("http", "https") or re.search(r"[\s\x00-\x1f]", address):
        raise JobProblem("This is not an address of a map service. It begins with https://")
    if parts.username or parts.password:
        raise JobProblem("Write the user and the password in their own fields.")
    if "{z}" in address:
        if not ("{x}" in address and ("{y}" in address or "{-y}" in address)):
            raise JobProblem("An address of map tiles needs z, x and y in curly brackets.")
        return address, {}
    known = {"service", "request", "version", "f", "layers", "layer", "styles", "format", "crs",
             "srs", "bbox", "width", "height", "acceptversions"}  # fmt: skip
    extra = {k: v for k, v in urllib.parse.parse_qsl(parts.query) if k.lower() not in known}
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path, "", "")), extra


def has_marks(address: str) -> bool:
    return any(mark in _marked(address) for mark in MARKS)


def _marked(url: str) -> str:
    return re.sub(r"%7B(user|password)%7D", r"{\1}", url, flags=re.IGNORECASE)


def signed(url: str, one: Kept) -> str:
    """The address with the user and the password in the places that are marked for them."""
    words = {"user": one.user, "password": unseal(one.password)}
    return re.sub(
        r"\{(user|password)\}",
        lambda found: urllib.parse.quote(words[found[1]], safe=""),
        _marked(url),
    )


def unsigned(url: str, one: Kept) -> str:
    """An address from the answer of a service, which may repeat what it was asked with."""
    end = max((one.address.find(mark) + len(mark) for mark in MARKS if mark in one.address),
              default=0)  # fmt: skip
    asked = one.address[:end]
    return url.replace(signed(asked, one), asked) if asked else url


def with_query(url: str, query: dict[str, Any]) -> str:
    parts = urllib.parse.urlsplit(url)
    both = parts.query + ("&" if parts.query else "") + urllib.parse.urlencode(query, safe=",:/")
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path, both, ""))


def same_server(one: str, other: str) -> bool:
    a, b = urllib.parse.urlsplit(one), urllib.parse.urlsplit(other)
    return (a.scheme, a.netloc.lower()) == (b.scheme, b.netloc.lower())
