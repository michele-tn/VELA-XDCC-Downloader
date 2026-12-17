"""Tolerant parser of the pack list lines of XDCC bots (port of `AnnounceParser.kt`).

Typical format of iroffer-style lists and variants: pack number,
downloads so far, size in square brackets, name. mIRC formatting codes
are removed before parsing. Unrecognized lines produce ``None``, never
guessed. Cases documented in ``fixtures/announce_parse.json`` (shared with
Android, CONTRACTS §10).

Parity note: ``\\d`` and ``\\s`` are compiled with ``re.ASCII`` like the
predefined classes of ``java.util.regex`` used by Kotlin.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from vela.data.search.size_parser import parse_size

INT_MAX = 2**31 - 1
"""`Int` limit on Kotlin: beyond it, `toIntOrNull()` returns null."""


@dataclass(frozen=True, slots=True)
class ParsedPack:
    """Pack read from an announcement or a packlist."""

    number: int
    name: str
    size_bytes: int | None
    gets: int | None
    bot: str | None = None
    """Bot declared in the line (JSON packlist); None = source bot or announcement sender."""


_FORMATTING = re.compile("\u0003(\\d{1,2}(,\\d{1,2})?)?|[\u0002\u000f\u0016\u001d\u001f]", re.ASCII)
_SIZE = r"([\d.,]+\s*[KMGT]?(?:i?B)?)"
_FLAGS = re.IGNORECASE | re.ASCII

# `#12  5x [700M] name` and variants with separators.
_LIST_LINE = re.compile(
    r"#(\d{1,6})\s*[|┃:]?\s*(\d+)x\s*[|┃]?\s*\[\s*" + _SIZE + r"\s*]\s*[|┃]?\s*(.+)", _FLAGS
)
# `#12 [700M] name` (without download counter).
_NO_GETS = re.compile(r"#(\d{1,6})\s*[|┃:]?\s*\[\s*" + _SIZE + r"\s*]\s*[|┃]?\s*(.+)", _FLAGS)
# `Pack #12: name (700M)` or `Pack #12 - name [700M]`.
_PACK_WORD = re.compile(r"pack\s*#(\d{1,6})\s*[:\-]\s*(.+?)\s*[(\[]\s*" + _SIZE + r"\s*[)\]]\s*", _FLAGS)

_MAX_NAME = 400


def strip_formatting(text: str) -> str:
    """Remove mIRC colors, bold, reset, reverse, italic and underline."""
    return _FORMATTING.sub("", text)


def to_int_or_none(text: str | None) -> int | None:
    """Equivalent of `String.toIntOrNull()` on ASCII digits only, optional sign."""
    if text is None or re.fullmatch(r"[+-]?\d+", text, re.ASCII) is None:
        return None
    v = int(text)
    return v if -INT_MAX - 1 <= v <= INT_MAX else None


def parse_line(raw: str) -> ParsedPack | None:
    """Parse a pack list line; ``None`` if it is not a pack."""
    line = strip_formatting(raw).strip()
    m = _LIST_LINE.fullmatch(line)
    if m is not None:
        return _pack(m.group(1), m.group(4), m.group(3), m.group(2))
    m = _NO_GETS.fullmatch(line)
    if m is not None:
        return _pack(m.group(1), m.group(3), m.group(2), None)
    m = _PACK_WORD.fullmatch(line)
    if m is not None:
        return _pack(m.group(1), m.group(2), m.group(3), None)
    return None


def _pack(number: str, name: str, size: str, gets: str | None) -> ParsedPack | None:
    n = to_int_or_none(number)
    if n is None:
        return None
    clean = name.strip().rstrip("|┃").strip()
    if n <= 0 or not clean or len(clean) > _MAX_NAME:
        return None
    return ParsedPack(n, clean, parse_size(size), to_int_or_none(gets))
