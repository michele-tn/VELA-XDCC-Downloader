"""Credential masking (CONTRACTS §2).

Server passwords, SASL, NickServ, channel keys and OPER never appear in the
panel, logs or exports. Always applied before any display.
"""

from __future__ import annotations

import re

from vela.core_irc.message import IrcMessage

MASK = "****"

_NICKSERV_SECRET_VERBS = frozenset({"IDENTIFY", "REGISTER", "GHOST", "RECOVER", "RELEASE", "REGAIN", "SET"})
_SASL_MECHANISMS_OR_CONTROL = frozenset(
    {"PLAIN", "EXTERNAL", "SCRAM-SHA-1", "SCRAM-SHA-256", "SCRAM-SHA-512", "+", "*"}
)
_SERVICES_TARGETS = frozenset({"NICKSERV", "NS"})
_SPACES = re.compile(" +")


def mask(message: IrcMessage) -> IrcMessage:
    p = message.params
    cmd = message.command
    masked: tuple[str, ...]
    if cmd == "PASS":
        masked = tuple(MASK for _ in p)
    elif cmd == "AUTHENTICATE":
        masked = (MASK,) if p and p[0].upper() not in _SASL_MECHANISMS_OR_CONTROL else p
    elif cmd in ("OPER", "JOIN"):
        masked = tuple(MASK if i >= 1 else v for i, v in enumerate(p))
    elif cmd == "MODE":
        masked = _mask_channel_key(p)
    elif cmd in ("PRIVMSG", "NOTICE"):
        masked = (p[0], _mask_services_text(p[1])) if len(p) >= 2 and _is_services_target(p[0]) else p
    elif cmd in ("NICKSERV", "NS"):
        masked = (_mask_services_text(" ".join(p)),) if p else p
    else:
        masked = p
    return message if masked == p else message.with_params(masked)


def mask_line(message: IrcMessage) -> str:
    return mask(message).wire_text()


def _is_services_target(target: str) -> bool:
    return target.split("@", 1)[0].upper() in _SERVICES_TARGETS


def _mask_services_text(text: str) -> str:
    words = _SPACES.split(text.strip())
    verb = words[0].upper()
    if verb not in _NICKSERV_SECRET_VERBS or len(words) < 2:
        return text
    if verb == "SET":
        return f"{words[0]} {words[1]} {MASK}" if words[1].upper() == "PASSWORD" else text
    return f"{words[0]} {MASK}"


def _mask_channel_key(p: tuple[str, ...]) -> tuple[str, ...]:
    """`MODE #channel +k key`: the key is a shared secret."""
    if len(p) < 3 or "k" not in p[1]:
        return p
    return tuple(MASK if i >= 2 else v for i, v in enumerate(p))
