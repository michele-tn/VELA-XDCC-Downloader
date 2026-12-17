"""CTCP: message delimited by 0x01 inside the PRIVMSG/NOTICE text.

Reference: CTCP specification (draft "Client-to-Client Protocol", section
"Message syntax"): the trailing delimiter is optional on receipt.
"""

from __future__ import annotations

from dataclasses import dataclass

DELIM = "\u0001"


@dataclass(frozen=True, slots=True)
class CtcpMessage:
    command: str
    args: str

    @property
    def body(self) -> str:
        """Full CTCP text without delimiters, e.g. `DCC SEND a.mkv 1 2 3`."""
        return self.command if not self.args else f"{self.command} {self.args}"


def parse(text: str) -> CtcpMessage | None:
    if not text or text[0] != DELIM:
        return None
    body = text[1:]
    end = body.find(DELIM)
    if end >= 0:
        body = body[:end]
    if not body.strip():
        return None
    sp = body.find(" ")
    if sp < 0:
        return CtcpMessage(body.upper(), "")
    return CtcpMessage(body[:sp].upper(), body[sp + 1 :])


def encode(command: str, args: str = "") -> str:
    return f"{DELIM}{command}{DELIM}" if not args else f"{DELIM}{command} {args}{DELIM}"
