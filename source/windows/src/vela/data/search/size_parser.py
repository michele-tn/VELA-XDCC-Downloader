"""Sizes as shown in bot lists (port of `SizeParser.kt`)."""

from __future__ import annotations

import re

_SIZE = re.compile(r"\s*(\d+(?:[.,]\d+)?)\s*([KMGT]?)(?:i?B)?\s*", re.IGNORECASE | re.ASCII)

_MULTIPLIERS: dict[str, float] = {
    "": 1.0,
    "K": 1024.0,
    "M": 1024.0**2,
    "G": 1024.0**3,
    "T": 1024.0**4,
}

_MAX_BYTES = 1e15


def parse_size(text: str) -> int | None:
    """Convert "700M", "1.4G", "350 KB", "1,2GB" to bytes (binary multiples, 1024).

    As in iroffer-style lists. The value is indicative: the real size is
    the one in the DCC offer. Returns ``None`` if the text is not a
    size, if it is 0 or if it exceeds 10^15 bytes. The fractional part of
    the bytes is truncated like `Double.toLong()` on Kotlin.
    """
    m = _SIZE.fullmatch(text)
    if m is None:
        return None
    try:
        n = float(m.group(1).replace(",", "."))
    except ValueError:
        return None
    mult = _MULTIPLIERS.get(m.group(2).upper())
    if mult is None:
        return None
    v = n * mult
    if v <= 0 or v > _MAX_BYTES:
        return None
    return int(v)
