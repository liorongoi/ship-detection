"""The people who share a server, and the personal links that let them in.

Nobody has a password. Each person gets a link with a secret of 256 random bits, which the page
keeps and sends with every request. Only its hash is stored, so a copy of the file lets nobody in.
"""

from __future__ import annotations

import hashlib
import re
import secrets
import sqlite3
import threading
import time
import unicodedata
import uuid
from collections.abc import Iterator
from contextlib import closing, contextmanager
from contextvars import ContextVar
from pathlib import Path

from visint_contracts.api import Person, Role

from .jobs import now
from .problems import JobProblem
from .store import Store

FILE = "people.db"
KNOWN_S = 5  # so long a link that another process took away may still work
SEEN_S = 300
NAME = re.compile(r"[^\W_](?:[\w .'’-]{0,38}[\w.])?")  # noqa: RUF001

# Who asks, while a request is answered. Empty in the app of one operator, and in its own threads.
PERSON: ContextVar[Person | None] = ContextVar("person", default=None)


def name_now() -> str | None:
    """For the log of decisions."""
    person = PERSON.get()
    return person.name if person else None


class _File(Store):
    schema, version, steps = "people.sql", 1, {}

    @contextmanager
    def reading(self) -> Iterator[sqlite3.Connection]:
        """Waits for nobody who writes."""
        with closing(self._open()) as db:
            yield db


def _hash(secret: str) -> str:
    # One fast round is enough, because the secret is random and not chosen by a person.
    return hashlib.sha256(secret.encode("utf-8", "replace")).hexdigest()


class People:
    def __init__(self, folder: Path) -> None:
        self._store = _File(folder / FILE)
        self._store.path.chmod(0o600)
        self._lock = threading.Lock()
        self._known: dict[str, tuple[float, Person]] = {}
        self._seen: dict[str, float] = {}

    def enter(self, secret: str) -> Person | None:
        """Whose link this is."""
        if not secret or len(secret) > 200:
            return None
        key, clock = _hash(secret), time.monotonic()
        with self._lock:
            known = self._known.get(key)
        if known and clock - known[0] < KNOWN_S:
            return known[1]
        with self._store.reading() as db:
            row = db.execute("SELECT * FROM person WHERE secret_hash = ?", (key,)).fetchone()
        person = _person(row) if row else None
        with self._lock:
            if person is None:
                self._known.pop(key, None)
                return None
            self._known[key] = clock, person
            note = clock - self._seen.get(person.id, -SEEN_S) >= SEEN_S
            if note:
                self._seen[person.id] = clock
        if note:
            with self._store.transaction() as db:
                db.execute("UPDATE person SET seen_utc = ? WHERE id = ?", (now(), person.id))
        return person

    def all(self) -> list[Person]:
        """Those who may come in."""
        with self._store.reading() as db:
            rows = db.execute(
                "SELECT * FROM person WHERE secret_hash IS NOT NULL ORDER BY name"
            ).fetchall()
        return [_person(row) for row in rows]

    def add(self, name: str, role: Role) -> tuple[Person, str]:
        """Answers with the secret, which cannot be read again later."""
        name = name.strip()
        if not NAME.fullmatch(name):
            raise JobProblem("A name has 1 to 40 letters, digits, spaces, dots or hyphens.")
        secret = secrets.token_urlsafe(32)
        with self._store.transaction() as db:
            # SQLite itself knows capitals only from A to Z.
            old = next(
                (row for row in db.execute("SELECT * FROM person") if _same(row["name"], name)),
                None,
            )
            if old and old["secret_hash"]:
                raise JobProblem(f"{old['name']} is on the list already.")
            if old:  # the same person comes back
                db.execute(
                    "UPDATE person SET role = ?, secret_hash = ? WHERE id = ?",
                    (role, _hash(secret), old["id"]),
                )
            else:
                db.execute(
                    "INSERT INTO person VALUES (?, ?, ?, ?, ?, NULL)",
                    (uuid.uuid4().hex, name, role, _hash(secret), now()),
                )
            row = db.execute(
                "SELECT * FROM person WHERE secret_hash = ?", (_hash(secret),)
            ).fetchone()
        return _person(row), secret

    def new_link(self, number: str) -> tuple[Person, str]:
        """The link before stops working."""
        secret = secrets.token_urlsafe(32)
        with self._store.transaction() as db:
            row = _row(db, number)
            db.execute("UPDATE person SET secret_hash = ? WHERE id = ?", (_hash(secret), row["id"]))
        self._forget()
        return _person(row), secret

    def remove(self, number: str) -> Person:
        """The name stays with the decisions that the person made."""
        with self._store.transaction() as db:
            row = _row(db, number)
            _keep_an_administrator(db, row)
            db.execute("UPDATE person SET secret_hash = NULL WHERE id = ?", (number,))
        self._forget()
        return _person(row)

    def set_role(self, number: str, role: Role) -> None:
        with self._store.transaction() as db:
            row = _row(db, number)
            if role != "administrator":
                _keep_an_administrator(db, row)
            db.execute("UPDATE person SET role = ? WHERE id = ?", (role, number))
        self._forget()

    def named(self, name: str) -> Person:
        for person in self.all():
            if _same(person.name, name.strip()):
                return person
        raise JobProblem("This person is not on the list.")

    def _forget(self) -> None:
        with self._lock:
            self._known.clear()


def _same(one: str, other: str) -> bool:
    return (
        unicodedata.normalize("NFC", one).casefold()
        == unicodedata.normalize("NFC", other).casefold()
    )


def _row(db: sqlite3.Connection, number: str) -> sqlite3.Row:
    row = db.execute(
        "SELECT * FROM person WHERE id = ? AND secret_hash IS NOT NULL", (number,)
    ).fetchone()
    if row is None:
        raise JobProblem("This person is not on the list.")
    return row


def _keep_an_administrator(db: sqlite3.Connection, row: sqlite3.Row) -> None:
    others = db.execute(
        "SELECT 1 FROM person WHERE role = 'administrator' AND secret_hash IS NOT NULL AND id <> ?",
        (row["id"],),
    ).fetchone()
    if row["role"] == "administrator" and not others:
        raise JobProblem("This is the only administrator. Make someone else one first.")


def _person(row: sqlite3.Row) -> Person:
    return Person(**{name: row[name] for name in Person.model_fields})
