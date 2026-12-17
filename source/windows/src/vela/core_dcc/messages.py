"""DCC messages carried via CTCP (port of `DccMessage.kt` / `DccParser`).

Reference: commonly documented DCC/CTCP specification (CTCP "DCC SEND",
"DCC RESUME", "DCC ACCEPT"; "reverse/passive DCC" extension with port 0 and
trailing token). The text parsed is the one after the 0x01 delimiter.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum

from vela.core_dcc import ip
from vela.core_dcc.ip import DccHost

_SPACES = re.compile(" +")
_SIGNED_INT = re.compile(r"[+-]?[0-9]+")
_LONG_MIN = -(2**63)
_LONG_MAX = 2**63 - 1


class DccInvalidReason(Enum):
    """Reason why a DCC message was not accepted by the parser."""

    BAD_SYNTAX = "BAD_SYNTAX"
    BAD_IP = "BAD_IP"
    BAD_PORT = "BAD_PORT"
    BAD_SIZE = "BAD_SIZE"
    UNSUPPORTED = "UNSUPPORTED"


@dataclass(frozen=True)
class Send:
    """`DCC SEND <filename> <ip> <port> [<size> [<token>]]`."""

    filename: str
    host: DccHost
    port: int
    size: int | None
    token: str | None

    @property
    def passive(self) -> bool:
        """Passive/reverse offer: the bot asks us to listen."""
        return self.port == 0 and self.token is not None


@dataclass(frozen=True)
class Resume:
    """`DCC RESUME <filename> <port> <position> [<token>]`."""

    filename: str
    port: int
    position: int
    token: str | None


@dataclass(frozen=True)
class Accept:
    """`DCC ACCEPT <filename> <port> <position> [<token>]`."""

    filename: str
    port: int
    position: int
    token: str | None


@dataclass(frozen=True)
class Invalid:
    """DCC message recognized but not acceptable, with the reason."""

    reason: DccInvalidReason


DccMessage = Send | Resume | Accept | Invalid


def parse(ctcp: str) -> DccMessage | None:
    """Parses a CTCP DCC.

    `ctcp` is the text without the 0x01 delimiters, e.g.
    `DCC SEND "a b.mkv" 3405803786 5000 1024`. Returns None if the text
    is not a CTCP DCC.
    """
    text = ctcp.strip()
    first_space = text.find(" ")
    if first_space < 0 or text[:first_space].lower() != "dcc":
        return None
    rest = text[first_space + 1 :].lstrip()
    type_end = rest.find(" ")
    if type_end < 0:
        type_end = len(rest)
    kind = rest[:type_end].upper()
    args = rest[type_end:].strip()
    if kind == "SEND":
        return _parse_send(args)
    if kind in ("RESUME", "ACCEPT"):
        return _parse_resume_accept(kind, args)
    return Invalid(DccInvalidReason.UNSUPPORTED)


def _tokens(s: str) -> list[str]:
    """Equivalent of `split(Regex(" +")).filter { it.isNotEmpty() }`: splits on spaces only."""
    return [t for t in _SPACES.split(s) if t]


def _split_filename(args: str) -> tuple[str, list[str]] | None:
    """Splits a quoted file name from the following numeric fields; None if not quoted or not closed."""
    if args.startswith('"'):
        close = args.find('"', 1)
        if close < 0:
            return None
        name = args[1:close]
        tail = args[close + 1 :].strip()
        return name, ([] if not tail else _SPACES.split(tail))
    return None


def _parse_send(args: str) -> DccMessage:
    quoted = _split_filename(args)
    if quoted is not None:
        filename, fields = quoted
    else:
        if args.startswith('"'):
            return Invalid(DccInvalidReason.BAD_SYNTAX)
        tokens = _tokens(args)
        # Unquoted name: real variants with spaces. Fields are read from the right:
        # [name...] ip port [size [token]]. The longest reading in which the
        # IP field is a valid address is chosen.
        # The form without size (n = 2) is allowed only with a single-token name,
        # otherwise an out-of-range IP would be "absorbed" into the name.
        if len(tokens) < 3:
            return Invalid(DccInvalidReason.BAD_SYNTAX)
        candidates: list[int] = []
        if len(tokens) >= 5:
            candidates.append(4)
        if len(tokens) >= 4:
            candidates.append(3)
        if len(tokens) == 3:
            candidates.append(2)
        size_ = len(tokens)
        split = next(
            (
                n
                for n in candidates
                if ip.parse(tokens[size_ - n]) is not None
                and _parse_port(tokens[size_ - n + 1]) is not None
                and (n < 3 or _parse_non_negative_long(tokens[size_ - n + 2]) is not None)
            ),
            None,
        )
        if split is None:
            n = candidates[-1]
            if ip.parse(tokens[size_ - n]) is None:
                reason = DccInvalidReason.BAD_IP
            elif _parse_port(tokens[size_ - n + 1]) is None:
                reason = DccInvalidReason.BAD_PORT
            else:
                reason = DccInvalidReason.BAD_SIZE
            return Invalid(reason)
        filename = " ".join(tokens[: size_ - split])
        fields = tokens[size_ - split :]
    if not filename or len(fields) < 2 or len(fields) > 4:
        return Invalid(DccInvalidReason.BAD_SYNTAX)
    host = ip.parse(fields[0])
    if host is None:
        return Invalid(DccInvalidReason.BAD_IP)
    port = _parse_port(fields[1])
    if port is None:
        return Invalid(DccInvalidReason.BAD_PORT)
    size: int | None = None
    if len(fields) >= 3:
        size = _parse_non_negative_long(fields[2])
        if size is None:
            return Invalid(DccInvalidReason.BAD_SIZE)
    token = fields[3] if len(fields) >= 4 else None
    if port == 0 and token is None:
        return Invalid(DccInvalidReason.BAD_PORT)
    return Send(filename, host, port, size, token)


def _parse_resume_accept(kind: str, args: str) -> DccMessage:
    quoted = _split_filename(args)
    if quoted is not None:
        filename, fields = quoted
    else:
        tokens = _tokens(args)
        # RESUME/ACCEPT: [name...] port position [token]. With 4+ tokens and a
        # non-numeric last one, the last one is the passive token.
        with_token = len(tokens) >= 4 and _to_long_or_none(tokens[-1]) is None
        n = 3 if with_token else 2
        if len(tokens) < n + 1:
            return Invalid(DccInvalidReason.BAD_SYNTAX)
        filename = " ".join(tokens[: len(tokens) - n])
        fields = tokens[len(tokens) - n :]
    if not filename or len(fields) not in (2, 3):
        return Invalid(DccInvalidReason.BAD_SYNTAX)
    port = _parse_port(fields[0])
    if port is None:
        return Invalid(DccInvalidReason.BAD_PORT)
    position = _parse_non_negative_long(fields[1])
    if position is None:
        return Invalid(DccInvalidReason.BAD_SIZE)
    token = fields[2] if len(fields) >= 3 else None
    if kind == "RESUME":
        return Resume(filename, port, position, token)
    return Accept(filename, port, position, token)


def _parse_port(s: str) -> int | None:
    if not s or len(s) > 5 or not all("0" <= ch <= "9" for ch in s):
        return None
    p = int(s)
    return p if 0 <= p <= 65535 else None


def _parse_non_negative_long(s: str) -> int | None:
    """Non-negative integer within the limits of a Kotlin `Long` (CONTRACTS §2: same limits everywhere)."""
    if not s or len(s) > 19 or not all("0" <= ch <= "9" for ch in s):
        return None
    v = int(s)
    return v if v <= _LONG_MAX else None


def _to_long_or_none(s: str) -> int | None:
    """Equivalent of Kotlin's `String.toLongOrNull()` for ASCII digits with optional sign."""
    if _SIGNED_INT.fullmatch(s) is None:
        return None
    v = int(s)
    return v if _LONG_MIN <= v <= _LONG_MAX else None
