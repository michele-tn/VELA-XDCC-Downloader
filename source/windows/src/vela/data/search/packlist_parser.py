"""Text, HTML or JSON packlist (port of `PacklistParser.kt`).

Tolerant parsers:

- text: each line goes through :func:`announce_parser.parse_line`;
- HTML: tags removed, basic entities decoded, then handled as text;
- JSON: array of objects (or an object with a ``packs`` array) with number
  fields (``number``/``pack``/``n``/``id``), name (``name``/``file``/``filename``),
  size in bytes or text (``sizeBytes``/``bytes``/``size``), ``gets``
  (or ``downloads``), ``bot``.

Declared difference from Android: JSON is read with ``json.loads`` (strict)
instead of kotlinx.serialization's ``isLenient`` mode; invalid JSON
produces zero packs and one discarded line, as on Android.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from vela.data.search.announce_parser import ParsedPack, parse_line, to_int_or_none
from vela.data.search.size_parser import parse_size

MAX_PACKS = 200_000
_LONG_MAX = 2**63 - 1


class PacklistFormat(StrEnum):
    """Recognized packlist format."""

    TEXT = "TEXT"
    HTML = "HTML"
    JSON = "JSON"


@dataclass(frozen=True, slots=True)
class PacklistResult:
    """Parsing outcome: format, packs read (max :data:`MAX_PACKS`), discarded lines."""

    format: PacklistFormat
    packs: tuple[ParsedPack, ...]
    skipped_lines: int


_HTML_HINT = re.compile(r"<(html|body|table|tr|td|br|pre|div)\b", re.IGNORECASE)
_LINES = re.compile(r"\r\n|\r|\n")
_SCRIPT = re.compile(r"<(script|style)\b.*?</\1>", re.IGNORECASE | re.DOTALL)
_BREAKS = re.compile(r"<\s*(br|/tr|/p|/div|/li|/h\d)\s*/?>", re.IGNORECASE | re.ASCII)
_CELL_END = re.compile(r"</t[dh]\s*>", re.IGNORECASE | re.ASCII)
_TAG = re.compile(r"<[^>]+>")


def detect(text: str) -> PacklistFormat:
    """Detect the format from the first characters (JSON) or from the tags in the first 4096 (HTML)."""
    t = text.lstrip()
    if t.startswith(("[", "{")):
        return PacklistFormat.JSON
    if _HTML_HINT.search(t[:4096]):
        return PacklistFormat.HTML
    return PacklistFormat.TEXT


def parse(text: str) -> PacklistResult:
    """Parse a packlist in the detected format."""
    fmt = detect(text)
    if fmt is PacklistFormat.JSON:
        return _parse_json(text)
    if fmt is PacklistFormat.HTML:
        r = parse_text(html_to_text(text))
        return PacklistResult(PacklistFormat.HTML, r.packs, r.skipped_lines)
    return parse_text(text)


def parse_text(text: str) -> PacklistResult:
    """One line per pack; empty lines ignored, unrecognized ones counted as discarded."""
    skipped = 0
    packs: list[ParsedPack] = []
    for line in _LINES.split(text):
        if not line.strip():
            continue
        p = parse_line(line)
        if p is None:
            skipped += 1
        elif len(packs) < MAX_PACKS:
            packs.append(p)
    return PacklistResult(PacklistFormat.TEXT, tuple(packs), skipped)


def html_to_text(html: str) -> str:
    """Remove script/style and tags, break lines on br/lines/paragraphs, decode the basic entities."""
    t = _SCRIPT.sub("", html)
    t = _BREAKS.sub("\n", t)
    t = _CELL_END.sub(" ", t)
    t = _TAG.sub("", t)
    return (
        t.replace("&nbsp;", " ")
        .replace("&lt;", "<")
        .replace("&gt;", ">")
        .replace("&quot;", '"')
        .replace("&#39;", "'")
        .replace("&amp;", "&")
    )


def _parse_json(text: str) -> PacklistResult:
    try:
        root: Any = json.loads(text)
    except ValueError:
        return PacklistResult(PacklistFormat.JSON, (), 1)
    items: list[Any]
    if isinstance(root, list):
        items = root
    elif isinstance(root, dict) and isinstance(root.get("packs"), list):
        items = root["packs"]
    else:
        items = []
    skipped = 0
    packs: list[ParsedPack] = []
    for it in items:
        p = _from_json(it) if isinstance(it, dict) else None
        if p is None:
            skipped += 1
        elif len(packs) < MAX_PACKS:
            packs.append(p)
    return PacklistResult(PacklistFormat.JSON, tuple(packs), skipped)


def _is_primitive(v: Any) -> bool:
    """Equivalent of `JsonPrimitive` (including `null`): neither object nor array."""
    return not isinstance(v, (dict, list))


def _content(v: Any) -> str | None:
    """Equivalent of `JsonPrimitive.contentOrNull`."""
    if v is None:
        return None
    if isinstance(v, bool):
        return "true" if v else "false"
    return str(v)


def _str(o: dict[str, Any], *keys: str) -> str | None:
    for k in keys:
        if k in o and _is_primitive(o[k]):
            c = _content(o[k])
            if c is not None:
                return c
    return None


def _to_long_or_none(text: str | None) -> int | None:
    if text is None or re.fullmatch(r"[+-]?\d+", text, re.ASCII) is None:
        return None
    v = int(text)
    return v if -_LONG_MAX - 1 <= v <= _LONG_MAX else None


def _from_json(o: dict[str, Any]) -> ParsedPack | None:
    raw_number = _str(o, "number", "pack", "n", "id")
    number = to_int_or_none(raw_number.strip().lstrip("#")) if raw_number is not None else None
    if number is None:
        return None
    raw_name = _str(o, "name", "file", "filename")
    name = raw_name.strip() if raw_name is not None else ""
    if not name:
        return None
    size: int | None = None
    # As on Android: the first key present with a primitive value wins (even null).
    for k in ("sizeBytes", "bytes", "size"):
        if k in o and _is_primitive(o[k]):
            content = _content(o[k])
            as_long = _to_long_or_none(content)
            if as_long is not None and as_long > 0:
                size = as_long
            elif content is not None:
                size = parse_size(content)
            break
    gets = to_int_or_none(_str(o, "gets", "downloads"))
    if number <= 0:
        return None
    return ParsedPack(number, name, size, gets, _str(o, "bot"))
