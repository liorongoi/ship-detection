"""Keeps other computers and other web pages out of the local service (SEC-1).

The service listens on 127.0.0.1 only. That still leaves web pages open in the
same browser, which may send requests to any address. So every call must carry a
secret made at this start, name this computer as its host, and come from our own
page.

The secret is never in a cookie, because a browser sends the cookies of 127.0.0.1 to
every server there, also to one of another user. The app's icon opens an address with the
secret after a #, a part that browsers send to nobody. The page keeps it for its own tab
and puts it in a header.
"""

from __future__ import annotations

import secrets
from collections.abc import Callable

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

HEADER = "x-shipdet-session"


def page_address(base: str, secret: str) -> str:
    """What the app's icon opens."""
    return f"{base}/#key={secret}"


def new_secret() -> str:
    return secrets.token_urlsafe(32)


def same_secret(given: str, right: str) -> bool:
    """Compares without telling, by the time it takes, how much was right."""
    return secrets.compare_digest(given.encode(), right.encode())


class LocalOnly:
    """Refuses every /api request that does not come from our own page."""

    def __init__(
        self, app: ASGIApp, secret: str, port: int, told: Callable[[str], str] = str
    ) -> None:
        self.app = app
        self.secret = secret
        self.told = told  # in the language of the operator
        self.hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        self.origins = {f"http://{host}" for host in self.hosts}

    def _refusal(self, scope: Scope) -> str | None:
        headers = Headers(scope=scope)
        # A page elsewhere can point its own name at 127.0.0.1, so check the name used.
        if headers.get("host") not in self.hosts:
            return "This address is not allowed."
        if not scope["path"].startswith("/api/"):
            return None
        origin = headers.get("origin")
        if origin is not None and origin not in self.origins:
            return "Requests from other web pages are not allowed."
        if headers.get("sec-fetch-site", "same-origin") not in ("same-origin", "none"):
            return "Requests from other web pages are not allowed."
        given = headers.get(HEADER, "")
        if not same_secret(given, self.secret):
            return "Open the app from its own icon to sign in."
        return None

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
            headers["content-security-policy"] = POLICY
            headers["x-content-type-options"] = "nosniff"
            headers["referrer-policy"] = "no-referrer"
        await send(message)

    return with_headers
