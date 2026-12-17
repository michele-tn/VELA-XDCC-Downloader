"""Already-parsed IRC message and prefix (RFC 2812 §2.3.1)."""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class IrcPrefix:
    """Message prefix (RFC 2812 §2.3.1: servername / nickname [ [ "!" user ] "@" host ])."""

    raw: str
    nick: str
    user: str | None
    host: str | None

    @staticmethod
    def parse(raw: str) -> IrcPrefix:
        bang = raw.find("!")
        at = raw.find("@")
        if bang >= 0 and at > bang:
            return IrcPrefix(raw, raw[:bang], raw[bang + 1 : at], raw[at + 1 :])
        if bang >= 0:
            return IrcPrefix(raw, raw[:bang], raw[bang + 1 :], None)
        if at >= 0:
            return IrcPrefix(raw, raw[:at], None, raw[at + 1 :])
        return IrcPrefix(raw, raw, None, None)


@dataclass(frozen=True, slots=True)
class IrcMessage:
    """Already-parsed IRC message.

    `tags`: IRCv3 message tags with already "unescaped" values; a tag without
    a value is the empty string (IRCv3 message-tags: missing value ≡ empty).
    `command`: command normalized to uppercase, or 3-digit numeric.
    `raw`: original line received (incoming messages only); None if
    constructed or masked.
    """

    tags: Mapping[str, str]
    prefix: IrcPrefix | None
    command: str
    params: tuple[str, ...]
    raw: str | None = None

    @property
    def is_numeric(self) -> bool:
        return len(self.command) == 3 and all(c in "0123456789" for c in self.command)

    @property
    def trailing(self) -> str | None:
        """Last parameter (often the "trailing" text) or None."""
        return self.params[-1] if self.params else None

    def wire_text(self) -> str:
        """Text to display: the exact line received, or the serialization of the one sent."""
        return self.raw if self.raw is not None else self.to_line()

    def to_line(self) -> str:
        """Serializes per RFC 2812 §2.3.1 (outgoing tags are not used by VELA)."""
        parts: list[str] = []
        if self.prefix is not None:
            parts.append(":" + self.prefix.raw + " ")
        parts.append(self.command)
        last_index = len(self.params) - 1
        for i, p in enumerate(self.params):
            parts.append(" ")
            if i == last_index and (p == "" or " " in p or p.startswith(":")):
                parts.append(":")
            parts.append(p)
        return "".join(parts)

    def with_params(self, params: tuple[str, ...]) -> IrcMessage:
        """Copy with different parameters and the original line removed (used by masking)."""
        return dataclasses.replace(self, params=params, raw=None)

    @staticmethod
    def of(command: str, *params: str) -> IrcMessage:
        return IrcMessage({}, None, command, tuple(params))
