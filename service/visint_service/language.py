"""Puts what the service says into the language of the operator (UI-10).

The service thinks in English: its records, its checks and the chat assistant never see another
language. Only what leaves for the page, the written report or a window of the system is translated
here, one sentence at a time, from the sentences in hebrew.py.
"""

from __future__ import annotations

import html
import re
from collections.abc import Callable
from contextvars import ContextVar
from functools import lru_cache
from pathlib import Path

from visint_contracts.api import ChatAnswer, ChatTable, Insights, Language
from visint_contracts.plugin import Noun, Plugin, named

from .hebrew import MONTHS, NOUNS, SENTENCES

LETTERS = re.compile("[א-ת]")
LATIN = re.compile("[A-Za-z]{2}")
COUNTED = re.compile(rf"([\d,]+) ({'|'.join(sorted(NOUNS, key=len, reverse=True))})")
DATE = re.compile(rf"(\d\d) ({'|'.join(MONTHS)}) (\d{{4}})(.*)")
# Between a prefix and a number or a name stands a hyphen, but none before a Hebrew word.
PREFIX = re.compile("(^|[\\s(])([ובלמהשכ]{1,2})-(?=\u2068?[א-ת])")
SENTENCE = re.compile(r"(?<=[.;]) (?=\S)")


# On a shared server, the language of who asks, while a request is answered.
ASKED_IN: ContextVar[Language | None] = ContextVar("language", default=None)


class Choice:
    """The language of the operator, kept in the library folder. Without a file it is English."""

    def __init__(self, folder: Path) -> None:
        self._file = folder / "language"

    @property
    def now(self) -> Language:
        if asked := ASKED_IN.get():
            return asked
        try:
            return "he" if self._file.read_text("ascii") == "he" else "en"
        except (OSError, ValueError):
            return "en"

    def set(self, language: Language) -> None:
        self._file.write_text(language, "ascii")

    def told(self, text: str) -> str:
        return told(text, self.now)


CLASSES: dict[str, str] = {}  # the Hebrew of what the algorithm in use finds
NOUN = [Noun()]  # and what one of these is called, in both languages


def teach(plugin: Plugin | None) -> None:
    """The names of the plug-in's classes, which no sentence of the app can hold, and its noun."""
    NOUN[0] = plugin.noun if plugin else Noun()
    CLASSES.clear()
    for name, title in plugin.classes.items() if plugin else ():
        CLASSES.update(dict.fromkeys((title.en, name, name[:1].upper() + name[1:]), title.he))
    _sentence.cache_clear()


def told(text: str, language: Language) -> str:
    """The words of the service in this language. What is not known stays as it is."""
    if language == "en" or not LATIN.search(text):
        return _named(text)
    return _hebrew(text)


def _named(text: str) -> str:
    return named(text, NOUN[0])


def _hebrew(text: str) -> str:
    return _named(_translated(text))


def _translated(text: str) -> str:
    parts = SENTENCE.split(text)
    each = [_sentence(part) for part in parts]
    if None in each:
        if (whole := _sentence(text)) is not None:
            return whole
    return " ".join(p if h is None else h for p, h in zip(parts, each, strict=True))


@lru_cache
def _patterns() -> list[tuple[re.Pattern[str], str]]:
    """What has the most fixed words is tried first."""
    found = []
    for english, hebrew in SENTENCES.items():
        if "{0}" in english:
            parts = re.split(r"\{\d\}", english)
            # "{0} to {1} km" fits into many sentences, so only a number may stand there.
            letters = len(re.findall("[A-Za-z]", english))
            hole = r"([^A-Za-z]+?|\S+?)" if letters < 8 and not parts[0] else "(.+?)"
            found.append((sum(map(len, parts)), hole.join(map(re.escape, parts)), hebrew))
    found.sort(key=lambda one: -one[0])
    return [(re.compile(pattern, re.DOTALL), hebrew) for _, pattern, hebrew in found]


@lru_cache(4096)
def _sentence(text: str) -> str | None:
    if known := SENTENCES.get(text) or CLASSES.get(text):
        return known
    if match := COUNTED.fullmatch(text):
        one, more = NOUNS[match[2]]
        return one if match[1] == "1" else f"{match[1]} {more}"
    if match := DATE.fullmatch(text):
        return f"{int(match[1])} {MONTHS[match[2]]} {match[3]}{match[4]}"
    stop = text.endswith(".") and not text.endswith("..")
    for pattern, hebrew in _patterns():
        # The stop of the report belongs to the sentence, not to the last name or number in it.
        if stop and not hebrew.endswith("."):
            continue
        if match := pattern.fullmatch(text):
            words = [_part(part) for part in match.groups()]
            filled = re.sub(r"\{(\d)\}", lambda place, w=words: w[int(place[1])], hebrew)
            return PREFIX.sub(r"\1\2", filled)
    if stop and (found := _sentence(text[:-1])) is not None:
        return found + "."
    return None


def _part(text: str) -> str:
    """What stands in a sentence: a number with its unit, a list, or a name that stays."""
    if not re.search("[A-Za-z]", text):
        # The page would turn 2026-03-01 10:20 round without this.
        return f"\u2068{text}\u2069" if re.search(r"\d[-:, °]+\d", text) else text
    found = _sentence(text)
    if found is None and ", " in text:
        parts = [_sentence(part) or part for part in text.split(", ")]
        found = ", ".join(parts) if any(LETTERS.search(part) for part in parts) else None
    return f"\u2068{text}\u2069" if found is None else found


# ---- the answers with many words ----


def insights(found: Insights, language: Language) -> Insights:
    def bars(old: list) -> list:
        return [bar.model_copy(update={"name": say(bar.name)}) for bar in old]

    def gaps(old):
        return old and old.model_copy(update={"bars": bars(old.bars)})

    say = _hebrew if language == "he" else _named
    return found.model_copy(
        update={
            "findings": [
                f.model_copy(update={"text": say(f.text), "based_on": say(f.based_on)})
                for f in found.findings
            ],
            "checks": [
                c.model_copy(
                    update={"what": say(c.what), "first": say(c.first), "second": say(c.second)}
                )
                for c in found.checks
            ],
            "odd": [o.model_copy(update={"about": say(o.about)}) for o in found.odd],
            "courses": bars(found.courses),
            "speeds": bars(found.speeds),
            "lengths": bars(found.lengths),
            "types": bars(found.types),
            "moving_gaps": gaps(found.moving_gaps),
            "standing_gaps": gaps(found.standing_gaps),
        }
    )


def answer(found: ChatAnswer, language: Language, own: str) -> ChatAnswer:
    """`own` is the text that is not the assistant's, but fixed. The rest it writes itself."""
    say = _hebrew if language == "he" else _named
    change = {"tables": [_table(table, say) for table in found.tables]}
    if found.text == own:
        change["text"] = say(own)
    return found.model_copy(update=change)


def _table(table: ChatTable, say: Callable[[str], str]) -> ChatTable:
    return table.model_copy(
        update={
            "title": say(table.title),
            "note": say(table.note) if table.note else "",
            "columns": [say(name) for name in table.columns],
            "rows": [
                [say(cell) if isinstance(cell, str) else cell for cell in row] for row in table.rows
            ],
        }
    )


def page(text: str, language: Language) -> str:
    """A whole page of the report: all words between its tags."""

    def words(found: re.Match[str]) -> str:
        plain = html.unescape(found[2])
        core = plain.strip()
        if not core:
            return found[0]
        new = told(core, language)
        if language == "he" and found[1].startswith("<text"):
            new = f"\u2067{new}\u2069"  # a drawing has no direction of its own
        return found[1] + html.escape(plain.replace(core, new), quote=False)

    head, style, rest = text.partition("</style>")
    if language == "he":
        head = head.replace("<html lang='en'>", "<html lang='he' dir='rtl'>")
    title = "Targets in the area"
    head = head.replace(f"<title>{title}</title>", f"<title>{told(title, language)}</title>")
    return head + style + re.sub(r"(<[^>]+>)([^<]+)", words, rest)
