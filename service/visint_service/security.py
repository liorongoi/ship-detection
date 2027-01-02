"""Keeps others out of the service: `LocalOnly` for one operator, `PeopleOnly` for a server (SEC-1).

The service listens on 127.0.0.1 only. That still leaves web pages open in the
same browser, which may send requests to any address. So every call must carry a
secret made at this start, name this computer as its host, and come from our own
page.

The secret is never in a cookie, because a browser sends the cookies of 127.0.0.1 to
every server there, also to one of another user. The app's icon opens an address with the
secret after a #, a part that browsers send to nobody. The page keeps it for its own tab
and puts it in a header.

A shared server is the same, but for three things. It is reached over HTTPS, under the names that
the administrator gave it. The secret is the one in a person's own link, and tells who asks. And
what anyone changes is written down in `audit.log`.
"""

from __future__ import annotations

import json
import logging
import secrets
from collections.abc import Callable, Iterable
from http.cookies import CookieError, SimpleCookie

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send
from visint_contracts.api import Language, Person

from .language import ASKED_IN
from .people import PERSON

HEADER = "x-visint-session"
LANGUAGE = "navalytics-plus-language"  # a cookie, because the first page is asked for without a key
TAKE = "/api/take/"  # a download, which has a ticket in its address instead of the key
audit = logging.getLogger("visint.audit")


def page_address(base: str, secret: str) -> str:
    """What the app's icon opens."""
    return f"{base}/#key={secret}"


def new_secret() -> str:
    return secrets.token_urlsafe(32)


def same_secret(given: str, right: str) -> bool:
    """Compares without telling, by the time it takes, how much was right."""
    return secrets.compare_digest(given.encode(), right.encode())


class _Guard:
    """Refuses every /api request that does not come from our own page."""

    def __init__(
        self, app: ASGIApp, scheme: str, hosts: Iterable[str], told: Callable[[str], str]
    ) -> None:
        self.app = app
        self.told = told  # in the language of the operator
        self.hosts = {host.lower() for host in hosts}
        self.origins = {f"{scheme}://{host}" for host in self.hosts}

    def _enter(self, scope: Scope, given: str) -> str | None:
        """Why this secret does not open the app."""
        raise NotImplementedError

    def _refusal(self, scope: Scope) -> str | None:
        headers = Headers(scope=scope)
        # A page elsewhere can point its own name at our address, so check the name used.
        if headers.get("host", "").lower() not in self.hosts:
            return "This address is not allowed."
        if not scope["path"].startswith("/api/"):
            return None
        origin = headers.get("origin")
        if origin is not None and origin not in self.origins:
            return "Requests from other web pages are not allowed."
        if headers.get("sec-fetch-site", "same-origin") not in ("same-origin", "none"):
            return "Requests from other web pages are not allowed."
        return self._enter(scope, headers.get(HEADER, ""))

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        refusal = self._refusal(scope)
        send = _hardened(send)
        if refusal is None:
            await self.app(scope, receive, send)
        elif scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
        else:
            await JSONResponse({"message": self.told(refusal)}, status_code=403)(
                scope, receive, send
            )


class LocalOnly(_Guard):
    """For one operator at this computer. The secret is made at each start."""

    def __init__(
        self, app: ASGIApp, secret: str, port: int, told: Callable[[str], str] = str
    ) -> None:
        super().__init__(app, "http", (f"127.0.0.1:{port}", f"localhost:{port}"), told)
        self.secret = secret

    def _enter(self, scope: Scope, given: str) -> str | None:
        if not same_secret(given, self.secret):
            return "Open the app from its own icon to sign in."
        return None


class PeopleOnly(_Guard):
    """For the people of a shared server, each with a link of their own."""

    def __init__(
        self,
        app: ASGIApp,
        hosts: Iterable[str],
        who: Callable[[str], Person | None],
        language: Language,
        told: Callable[[str], str] = str,
    ) -> None:
        super().__init__(app, "https", hosts, told)
        self.who, self.language = who, language

    def _enter(self, scope: Scope, given: str) -> str | None:
        if scope["path"].startswith(TAKE):
            return None
        person = self.who(given)
        PERSON.set(person)
        return None if person else "Open the app with your personal link."

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        nobody, before = PERSON.set(None), ASKED_IN.set(_language(scope) or self.language)
        status = 0

        async def noting(message: Message) -> None:
            nonlocal status
            status = message.get("status", status)
            await send(message)

        try:
            await super().__call__(scope, receive, noting)
        finally:
            _note(scope, status)
            ASKED_IN.reset(before)
            PERSON.reset(nobody)


def _language(scope: Scope) -> Language | None:
    try:
        found = SimpleCookie(Headers(scope=scope).get("cookie", "")).get(LANGUAGE)
    except CookieError:
        return None
    return found.value if found and found.value in ("en", "he") else None


def _note(scope: Scope, status: int) -> None:
    """Who changed what, and who was not let in. Never a secret, and never what was looked at."""
    if scope["type"] != "http" or not scope["path"].startswith("/api/"):
        return
    if scope["method"] in ("GET", "HEAD") and status not in (403, 409):
        return
    person = PERSON.get()
    path = TAKE if scope["path"].startswith(TAKE) else scope["path"][:300]
    note(
        scope["method"],
        path=path,
        status=status,
        person=person.name if person else None,
        address=(scope.get("client") or ("",))[0],
    )


def note(what: str, **about: object) -> None:
    # As JSON, so that no name can begin a line of its own.
    audit.info(json.dumps({"what": what} | about))


# The page may load only its own files. MapLibre draws in a worker made from a blob.
POLICY = (
    "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; "
    "worker-src 'self' blob:; connect-src 'self'; object-src 'none'; base-uri 'none'; "
    "form-action 'self'; frame-ancestors 'none'"
)


def _hardened(send: Send) -> Send:
    async def with_headers(message: Message) -> None:
        if message["type"] == "http.response.start":
            headers = MutableHeaders(scope=message)
            headers.setdefault("content-security-policy", POLICY)
            headers["x-content-type-options"] = "nosniff"
            headers["referrer-policy"] = "no-referrer"
        await send(message)

    return with_headers
