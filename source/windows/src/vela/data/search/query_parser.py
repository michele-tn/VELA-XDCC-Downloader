"""User search grammar (CONTRACTS §7, port of `QueryParser.kt`).

Words with implicit AND, phrases in quotes, exclusion with ``-``, trailing
``*`` as a prefix. The input is reduced to words of letters/digits (other
characters separate), so no FTS/SQL syntax reaches the database. Cases in
``fixtures/query_parse.json``, identical on Android and Windows.

Parity note: the Kotlin class ``[\\p{L}\\p{N}]+`` is rendered as ``[^\\W_]+``
(in Python Unicode ``\\w`` = alphanumeric characters plus ``_``).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

MAX_TERMS = 12
_WORD = re.compile(r"[^\W_]+")


@dataclass(frozen=True, slots=True)
class QueryTerm:
    """Search term: word, phrase (in quotes) or prefix (``word*``)."""

    text: str
    phrase: bool = False
    prefix: bool = False


@dataclass(frozen=True, slots=True)
class ParsedQuery:
    """Included and excluded terms, already normalized and without duplicates."""

    include: tuple[QueryTerm, ...]
    exclude: tuple[QueryTerm, ...]

    @property
    def is_empty(self) -> bool:
        """True if there is no included term (the search does not start)."""
        return not self.include


def _words(text: str) -> list[str]:
    return _WORD.findall(text.lower())


def parse(text: str) -> ParsedQuery:
    """Parse the typed text according to the user grammar."""
    include: list[QueryTerm] = []
    exclude: list[QueryTerm] = []
    s = text.strip()
    i = 0
    n = len(s)
    while i < n:
        if s[i].isspace():
            i += 1
            continue
        negative = False
        if s[i] == "-" and i + 1 < n and not s[i + 1].isspace():
            negative = True
            i += 1
        terms: list[QueryTerm]
        if s[i] == '"':
            close = s.find('"', i + 1)
            end = n if close < 0 else close
            words = _words(s[i + 1 : end])
            i = n if close < 0 else close + 1
            if not words:
                terms = []
            elif len(words) == 1:
                terms = [QueryTerm(words[0])]
            else:
                terms = [QueryTerm(" ".join(words), phrase=True)]
        else:
            end = i
            while end < n and not s[end].isspace():
                end += 1
            token = s[i:end]
            i = end
            prefix = token.endswith("*")
            words = _words(token)
            # "foo.bar" becomes two words; the prefix applies only to the last one.
            last = len(words) - 1
            terms = [QueryTerm(w, prefix=prefix and idx == last) for idx, w in enumerate(words)]
        (exclude if negative else include).extend(terms)
    return ParsedQuery(_distinct(include), _distinct(exclude))


def _distinct(terms: list[QueryTerm]) -> tuple[QueryTerm, ...]:
    return tuple(dict.fromkeys(terms))[:MAX_TERMS]


WORD_PREFIX_MIN = 3


def with_word_prefix(terms: tuple[QueryTerm, ...]) -> tuple[QueryTerm, ...]:
    """Included plain terms of at least ``WORD_PREFIX_MIN`` characters also match longer words that
    start with them ("pattern" finds "Patterns", D-053). Phrases, short terms and exclusions keep
    the exact-word rule (an exclusion "-cam" must not hide "camera")."""
    return tuple(
        t if t.phrase or t.prefix or len(t.text) < WORD_PREFIX_MIN else QueryTerm(t.text, t.phrase, True)
        for t in terms
    )


def split_loose(terms: tuple[QueryTerm, ...]) -> tuple[tuple[QueryTerm, ...], tuple[QueryTerm, ...]]:
    """Splits included terms into whole-word (FTS) terms and *loose* terms matched inside words (D-055).

    A term shorter than ``WORD_PREFIX_MIN`` ("4" and "8" from "4.8", "v2") is matched as a
    substring of the normalized name, because file names glue numbers to letters ("v4.8" is
    indexed as the words "v4" and "8", so the word "4" would never match). Longer terms keep FTS
    with the word prefix of D-053 ("1080p", "x264"): measured, a substring filter on them cost
    ~47 ms on 200 000 packs for no gain. A query made only of loose terms stays all-FTS (a
    substring scan of millions of names would break the 300 ms target, CONTRACTS §7).
    """
    loose = tuple(t for t in terms if not t.phrase and len(t.text) < WORD_PREFIX_MIN)
    words = tuple(t for t in terms if t not in loose)
    return (terms, ()) if not words else (words, loose)


def to_match(terms: tuple[QueryTerm, ...] | list[QueryTerm]) -> str:
    """MATCH expression for FTS3/FTS4 (form used by the shared fixtures).

    Each term in double quotes; the prefix is ``"word*"`` (in FTS4
    the asterisk is inside the string). Terms contain only
    letters/digits: no operator comes from the user.
    """
    return " ".join(
        '"' + t.text.replace('"', '""') + ("*" if t.prefix and not t.phrase else "") + '"' for t in terms
    )


def to_fts5_match(terms: tuple[QueryTerm, ...] | list[QueryTerm]) -> str:
    """MATCH expression for FTS5: same semantics as :func:`to_match`.

    In FTS5 the prefix is written with the asterisk *outside* the string
    (``"word"*``); inside the quotes it would be removed by the tokenizer.
    Space between strings = implicit AND. Verified by the index tests
    (prefix, phrase, hostile input).
    """
    return " ".join(
        '"' + t.text.replace('"', '""') + '"' + ("*" if t.prefix and not t.phrase else "") for t in terms
    )
