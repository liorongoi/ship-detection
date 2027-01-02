"""The addresses of map services, and the user and password that may be in one (SEC-5)."""

from __future__ import annotations

import json
import re
import urllib.parse
from typing import Any

from .map_model import Kept
from .problems import JobProblem
from .sealed import seal, unseal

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
    if has_marks(parts.netloc):
        raise JobProblem("The user and the password cannot be in the name of a server.")
    if "{z}" in address:
        if not ("{x}" in address and ("{y}" in address or "{-y}" in address)):
            raise JobProblem("An address of map tiles needs z, x and y in curly brackets.")
        # A key stays out of the address, which is written down as it is.
        pairs = [pair for pair in parts.query.split("&") if pair]
        tile = [pair for pair in pairs if re.search(r"\{-?[xyz]\}", pair)]
        left = dict(urllib.parse.parse_qsl("&".join(p for p in pairs if p not in tile)))
        place = (parts.scheme, parts.netloc, parts.path, "&".join(tile), "")
        return urllib.parse.urlunsplit(place), left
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
    url = urllib.parse.quote(url, safe="%/:=&?~#+!$,;'@()*[]{}|")
    words = {"user": one.user, "password": unseal(one.password)}
    return re.sub(
        r"\{(user|password)\}",
        lambda found: urllib.parse.quote(words[found[1]], safe=""),
        _marked(url),
    )


def sealed_keys(extra: dict[str, str]) -> dict[str, str]:
    """What is kept about a source for the rest of its question, which is often a key."""
    return {"extra": seal(json.dumps(extra))} if extra else {}


def keys_of(one: Kept) -> dict[str, str]:
    return json.loads(unseal(one.about["extra"]) or "{}") if "extra" in one.about else {}


def unsigned(url: str, one: Kept) -> str:
    """An address from the answer of a service, without the password that it was asked with.

    A service behind another server often writes its own address with another scheme or port. Empty
    if the address cannot be used: if it lacks what ours has, or still holds the password.
    """
    if not url:
        return url
    url = urllib.parse.urljoin(one.address, url)
    parts, ours = urllib.parse.urlsplit(url), urllib.parse.urlsplit(one.address)
    if parts.hostname and parts.hostname == ours.hostname:
        # A key is asked with again each time, so it is not kept here where it can be read.
        extra = keys_of(one)
        pairs = [
            pair
            for pair in parts.query.split("&")
            if extra.get(urllib.parse.unquote_plus(pair.partition("=")[0])) is None
        ]
        url = urllib.parse.urlunsplit(
            (ours.scheme, ours.netloc, parts.path, "&".join(pairs), parts.fragment)
        )
        if any(len(key) >= 8 and key in urllib.parse.unquote_plus(url) for key in extra.values()):
            return ""
    password = unseal(one.password)
    if len(password) < 4:  # almost any address would hold it
        return url if has_marks(url) or not has_marks(one.address) else ""
    quote = urllib.parse.quote
    forms = {password, quote(password), quote(password, safe=""), urllib.parse.quote_plus(password)}
    forms |= {re.sub(r"%[0-9A-F]{2}", lambda m: m[0].lower(), form) for form in forms}
    if not has_marks(one.address):
        return "" if any(form in url for form in forms) else url
    end = max(one.address.find(mark) + len(mark) for mark in MARKS if mark in one.address)
    asked = one.address[:end]
    for form in forms:
        for user in {one.user, quote(one.user), quote(one.user, safe="")}:
            filled = asked.replace("{user}", user).replace("{password}", form)
            if url.startswith(filled):
                return asked + url[len(filled) :]
    return ""


def with_query(url: str, query: dict[str, Any]) -> str:
    parts = urllib.parse.urlsplit(url)
    both = parts.query + ("&" if parts.query else "") + urllib.parse.urlencode(query, safe=",:/")
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path, both, ""))


def same_server(one: str, other: str) -> bool:
    a, b = urllib.parse.urlsplit(one), urllib.parse.urlsplit(other)
    return (a.scheme, a.netloc.lower()) == (b.scheme, b.netloc.lower())
