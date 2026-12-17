"""Sanitization of file names proposed by bots (port of `FileNames.kt`, CONTRACTS §2).

No paths, characters illegal on Android/Windows/FAT, Windows reserved names,
leading dots (hidden files) or trailing dots; length limited while
preserving the extension. Collisions resolved with a " (n)" suffix.

Lengths are counted in Python code points; Kotlin counts UTF-16 units:
the results coincide for all characters of the BMP plane.
"""

from __future__ import annotations

import re
from collections.abc import Callable

MAX_LENGTH = 180
FALLBACK = "download"

_ILLEGAL = re.compile(r'[\u0000-\u001F\u007F<>:"/\\|?*]')
# Java's "." excludes line terminators: same explicit set here.
_RESERVED = re.compile(r"(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(\.[^\n\r\u0085  ]*)?", re.IGNORECASE)


def sanitize(raw: str) -> str:
    """File-system-safe name derived from the one proposed by the bot."""
    # Only the last segment of any path.
    name = raw.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
    name = _ILLEGAL.sub("_", name).strip().lstrip(".").rstrip(". ")
    if not name or name == "_":
        return FALLBACK
    if _RESERVED.fullmatch(name):
        name = "_" + name
    if len(name) > MAX_LENGTH:
        ext = extension(name)
        keep = MAX_LENGTH - (len(ext) + 1 if ext else 0)
        name = name[:keep].rstrip(". ") + (f".{ext}" if ext else "")
    return name


def extension(name: str) -> str:
    """Extension without the dot; empty if absent, leading, trailing or longer than 11 characters."""
    dot = name.rfind(".")
    if dot <= 0 or dot == len(name) - 1 or len(name) - dot > 12:
        return ""
    return name[dot + 1 :]


def unique(name: str, exists: Callable[[str], bool]) -> str:
    """First free name among `name`, `name (1).ext`, `name (2).ext`, ..."""
    if not exists(name):
        return name
    ext = extension(name)
    base = name if not ext else name[: len(name) - len(ext) - 1]
    i = 1
    while True:
        candidate = f"{base} ({i})" if not ext else f"{base} ({i}).{ext}"
        if not exists(candidate):
            return candidate
        i += 1


def part_name(final_name: str) -> str:
    """Name of the partial file (always `.part`, CONTRACTS §2)."""
    return f"{final_name}.part"
