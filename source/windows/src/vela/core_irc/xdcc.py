"""XDCC texts and commands: requests to the bot, bot replies, pasted commands.

The regular expressions use `re.ASCII` like the predefined Java classes
(Android version): `\\d` and `\\s` ASCII only, ASCII upper/lower case.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_INT_MAX = 2**31 - 1
_SIGNED_INT = re.compile(r"[+-]?[0-9]+", re.ASCII)


def _to_int_or_none(s: str) -> int | None:
    """Like Kotlin's `String.toIntOrNull()`: optional sign, digits only, within a 32-bit Int."""
    if _SIGNED_INT.fullmatch(s) is None:
        return None
    v = int(s)
    return v if -_INT_MAX - 1 <= v <= _INT_MAX else None


# ---------------------------------------------------------------- XdccText


@dataclass(frozen=True, slots=True)
class XdccSend:
    """`xdcc send #n`."""

    pack: int


@dataclass(frozen=True, slots=True)
class XdccCancel:
    """`xdcc cancel`."""


@dataclass(frozen=True, slots=True)
class XdccRemove:
    """`xdcc remove [#n]`."""

    pack: int | None


XdccText = XdccSend | XdccCancel | XdccRemove
"""XDCC request text sent to the bot in PRIVMSG (`xdcc send #n`, `xdcc cancel`, `xdcc remove`)."""

_TEXT_SEND = re.compile(r"^\s*xdcc\s+send\s+#?(\d{1,6})\s*$", re.IGNORECASE | re.ASCII)
_TEXT_CANCEL = re.compile(r"^\s*xdcc\s+cancel\s*$", re.IGNORECASE | re.ASCII)
_TEXT_REMOVE = re.compile(r"^\s*xdcc\s+remove(?:\s+#?(\d{1,6}))?\s*$", re.IGNORECASE | re.ASCII)


def parse_xdcc_text(text: str) -> XdccText | None:
    m = _TEXT_SEND.fullmatch(text)
    if m is not None:
        return XdccSend(int(m.group(1)))
    if _TEXT_CANCEL.fullmatch(text) is not None:
        return XdccCancel()
    m = _TEXT_REMOVE.fullmatch(text)
    if m is not None:
        return XdccRemove(int(m.group(1)) if m.group(1) else None)
    return None


# --------------------------------------------------------------- XdccReply


@dataclass(frozen=True, slots=True)
class XdccQueued:
    position: int | None


@dataclass(frozen=True, slots=True)
class XdccInvalidPack:
    pass


@dataclass(frozen=True, slots=True)
class XdccAlreadyQueued:
    pass


@dataclass(frozen=True, slots=True)
class XdccSending:
    pass


XdccReply = XdccQueued | XdccInvalidPack | XdccAlreadyQueued | XdccSending
"""Outcome recognized in a bot NOTICE."""

_POSITION = re.compile(r"position\s*#?\s*(\d+)", re.IGNORECASE | re.ASCII)
_COLOR = re.compile(r"\u0003(\d{1,2}(,\d{1,2})?)?", re.ASCII)
_FORMAT_CODES = re.compile("[\u0002\u000f\u0016\u001d\u001f]")


def strip_formatting(s: str) -> str:
    """Removes mIRC formatting codes (bold 0x02, colour 0x03 + digits,
    reset 0x0F, reverse 0x16, underline 0x1F)."""
    return _FORMAT_CODES.sub("", _COLOR.sub("", s))


def classify_reply(text: str) -> XdccReply | None:
    """Tolerant classifier of bot replies.

    Texts vary between bot implementations: conservative keywords (English)
    are used and, if nothing matches, None is returned (the UI shows the
    original text, with no invented interpretation). The covered formats
    are declared in the `explainer.json` fixtures as typical variants.
    """
    t = strip_formatting(text).lower()
    if "invalid pack" in t:
        return XdccInvalidPack()
    if "already" in t and ("queue" in t or "requested" in t):
        return XdccAlreadyQueued()
    if "queue" in t and ("added" in t or "position" in t):
        m = _POSITION.search(t)
        return XdccQueued(_to_int_or_none(m.group(1)) if m is not None else None)
    if "sending you pack" in t:
        return XdccSending()
    return None


# ------------------------------------------------------------- XdccCommand


@dataclass(frozen=True, slots=True)
class XdccCommand:
    """XDCC command recognized from a text pasted by the user."""

    bot: str
    packs: tuple[int, ...]


MAX_PACKS = 50
_NICK = r"[A-Za-z\[\]\\`_^{|}][A-Za-z0-9\[\]\\`_^{|}\-]{0,63}"
_CMD = re.compile(
    r"^\s*(?:/(?:msg|ctcp|privmsg)\s+)?(" + _NICK + r")\s+:?xdcc\s+(send|get|batch)\s+(.+?)\s*$",
    re.IGNORECASE | re.ASCII,
)


def parse_xdcc_command(text: str) -> XdccCommand | None:
    """Parser of the pasted XDCC command.

    Accepted forms, case-insensitive: `/msg Bot xdcc send #12`,
    `/msg Bot xdcc get 12`, `/ctcp Bot xdcc send 12`, `Bot xdcc send #12`,
    `/msg Bot xdcc batch 3,7,12-15`. The bot nick is validated with the rules
    of RFC 2812 §2.3.1 (plus `|` and `-`, commonly allowed); nothing else is
    executed or sent.
    """
    m = _CMD.fullmatch(text.strip())
    if m is None:
        return None
    packs = parse_range(m.group(3))
    if packs is None:
        return None
    is_batch = m.group(2).lower() == "batch"
    if not is_batch and len(packs) != 1:
        return None
    return XdccCommand(m.group(1), packs)


def _to_positive_int(s: str) -> int | None:
    v = _to_int_or_none(s)
    return v if v is not None and 1 <= v <= 999_999 else None


def _remove_hash(s: str) -> str:
    return s[1:] if s.startswith("#") else s


def parse_range(text: str) -> tuple[int, ...] | None:
    """List/ranges of packs "3,7,12-15" (also with `#`); None if
    invalid, empty, inverted or beyond MAX_PACKS packs."""
    out: dict[int, None] = {}
    for part in text.split(","):
        p = _remove_hash(part.strip()).strip()
        if not p:
            return None
        dash = p.find("-")
        if dash < 0:
            n = _to_positive_int(p)
            if n is None:
                return None
            out[n] = None
        else:
            a = _to_positive_int(_remove_hash(p[:dash].strip()))
            if a is None:
                return None
            b = _to_positive_int(_remove_hash(p[dash + 1 :].strip()))
            if b is None:
                return None
            if b < a or b - a >= MAX_PACKS:
                return None
            for k in range(a, b + 1):
                out[k] = None
        if len(out) > MAX_PACKS:
            return None
    return tuple(out) if out else None
