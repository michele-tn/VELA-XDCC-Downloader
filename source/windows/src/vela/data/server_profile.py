"""Server profiles: model, inline validation and random nickname (port of `ServerProfileModel.kt`).

No profile is preloaded: only the user creates them.
"""

from __future__ import annotations

import ipaddress
import re
import secrets
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any


@dataclass(frozen=True, slots=True)
class ProfileSecrets:
    """Secrets of a profile: stored only in the Credential Manager, never in clear text on disk."""

    server_password: str | None = None
    sasl_password: str | None = None
    perform_commands: tuple[str, ...] = ()
    channel_keys: MappingProxyType[str, str] = field(default_factory=lambda: MappingProxyType({}))

    @property
    def is_empty(self) -> bool:
        """True if there is no secret to store."""
        return (
            self.server_password is None
            and self.sasl_password is None
            and not self.perform_commands
            and not self.channel_keys
        )

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, ProfileSecrets):
            return NotImplemented
        return (
            self.server_password == other.server_password
            and self.sasl_password == other.sasl_password
            and self.perform_commands == other.perform_commands
            and dict(self.channel_keys) == dict(other.channel_keys)
        )

    def __hash__(self) -> int:
        return hash(
            (self.server_password, self.sasl_password, self.perform_commands, tuple(sorted(self.channel_keys.items())))
        )

    def __repr__(self) -> str:
        # Never the values in logs or exceptions (CONTRACTS §2).
        return (
            f"ProfileSecrets(server_password={'***' if self.server_password else None}, "
            f"sasl_password={'***' if self.sasl_password else None}, "
            f"perform_commands=<{len(self.perform_commands)}>, channel_keys=<{len(self.channel_keys)}>)"
        )

    @staticmethod
    def of(
        server_password: str | None = None,
        sasl_password: str | None = None,
        perform_commands: list[str] | tuple[str, ...] = (),
        channel_keys: dict[str, str] | None = None,
    ) -> ProfileSecrets:
        """Convenience constructor from ordinary lists and dicts."""
        return ProfileSecrets(
            server_password, sasl_password, tuple(perform_commands), MappingProxyType(dict(channel_keys or {}))
        )

    def to_json_dict(self) -> dict[str, Any]:
        """Serializable form (same field names as the Android model)."""
        return {
            "serverPassword": self.server_password,
            "saslPassword": self.sasl_password,
            "performCommands": list(self.perform_commands),
            "channelKeys": dict(self.channel_keys),
        }

    @staticmethod
    def from_json_dict(d: dict[str, Any]) -> ProfileSecrets:
        """Inverse of :meth:`to_json_dict`; unknown keys ignored, types verified."""
        sp = d.get("serverPassword")
        sa = d.get("saslPassword")
        pc = d.get("performCommands", [])
        ck = d.get("channelKeys", {})
        if sp is not None and not isinstance(sp, str):
            raise ValueError("invalid serverPassword")
        if sa is not None and not isinstance(sa, str):
            raise ValueError("invalid saslPassword")
        if not isinstance(pc, list) or not all(isinstance(c, str) for c in pc):
            raise ValueError("invalid performCommands")
        if not isinstance(ck, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in ck.items()):
            raise ValueError("invalid channelKeys")
        return ProfileSecrets.of(sp, sa, pc, ck)


@dataclass(frozen=True, slots=True)
class ServerProfile:
    """Profile as seen by the UI (secrets loaded only when needed).

    ``secrets_missing`` (Windows only): the profile declares secrets but the
    Credential Manager no longer contains them (removed by the user outside
    the app); the UI must ask to re-enter them.
    """

    name: str
    host: str
    port: int = 6697
    tls: bool = True
    nick: str | None = None
    alt_nick: str | None = None
    username: str = "vela"
    realname: str = "VELA"
    sasl_account: str | None = None
    auto_join: tuple[str, ...] = ()
    secrets: ProfileSecrets = field(default_factory=ProfileSecrets)
    id: int = 0
    secrets_missing: bool = False


@dataclass(frozen=True, slots=True)
class FieldError:
    """Validation error of a field, with a translation key for the inline message."""

    field: str
    message_id: str


_HOST_LABEL = re.compile(r"[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?")
_SPECIAL = "[]\\`_^{|}"
_IPV6_CHARS = frozenset("0123456789abcdefABCDEF:.")


def _is_ascii_letter(c: str) -> bool:
    return "a" <= c <= "z" or "A" <= c <= "Z"


def _is_ascii_digit(c: str) -> bool:
    return "0" <= c <= "9"


def _is_dotted_ipv4(s: str) -> bool:
    """Strict dotted IPv4 (4 decimal octets 0-255), like `IpCodec.dottedToUint32`."""
    parts = s.split(".")
    if len(parts) != 4:
        return False
    return all(p and len(p) <= 3 and all(_is_ascii_digit(c) for c in p) and int(p) <= 255 for p in parts)


def _is_ipv6_literal(s: str) -> bool:
    """Literal IPv6, also in square brackets, without zone id (RFC 4291 §2.2), like `IpCodec`."""
    inner = s
    if s.startswith("["):
        if not s.endswith("]"):
            return False
        inner = s[1:-1]
    if not inner or len(inner) > 45 or ":" not in inner or not set(inner) <= _IPV6_CHARS:
        return False
    try:
        ipaddress.IPv6Address(inner)
    except ValueError:
        return False
    return True


def is_valid_host(h: str) -> bool:
    """Host name per RFC 1123 or literal IP (dotted IPv4 or IPv6); decimal integers rejected."""
    if not h or len(h) > 253:
        return False
    if all(_is_ascii_digit(c) for c in h):
        return False
    if _is_dotted_ipv4(h) or ((h.startswith("[") or ":" in h) and _is_ipv6_literal(h)):
        return True
    labels = h.rstrip(".").split(".")
    return (
        bool(labels)
        and all(_HOST_LABEL.fullmatch(lbl) for lbl in labels)
        and not all(_is_ascii_digit(c) for c in labels[-1])
    )


def is_valid_nick(n: str) -> bool:
    """Nickname per RFC 2812 §2.3.1 (initial letter or "special"), max 30 characters."""
    if not n or len(n) > 30:
        return False
    if not (_is_ascii_letter(n[0]) or n[0] in _SPECIAL):
        return False
    return all(_is_ascii_letter(c) or _is_ascii_digit(c) or c in _SPECIAL or c == "-" for c in n)


def is_valid_channel(c: str) -> bool:
    """Channel per RFC 2812 §1.3: prefix # & + !, no space, comma, BEL, colon."""
    return 2 <= len(c) <= 50 and c[0] in "#&+!" and not any(ch in " ,\u0007:" for ch in c)


def validate(p: ServerProfile) -> list[FieldError]:
    """Inline validation (error prevention): empty list = valid profile."""
    errors: list[FieldError] = []
    if not p.name.strip():
        errors.append(FieldError("name", "error_field_required"))
    if not is_valid_host(p.host):
        errors.append(FieldError("host", "error_host_invalid"))
    if not 1 <= p.port <= 65535:
        errors.append(FieldError("port", "error_port_invalid"))
    if p.nick is not None and not is_valid_nick(p.nick):
        errors.append(FieldError("nick", "error_nick_invalid"))
    if p.alt_nick is not None and p.alt_nick and not is_valid_nick(p.alt_nick):
        errors.append(FieldError("altNick", "error_nick_invalid"))
    if not p.username.strip() or any(c in {" ", "@"} or ord(c) < 0x21 for c in p.username):
        errors.append(FieldError("username", "error_username_invalid"))
    if not p.realname.strip():
        errors.append(FieldError("realname", "error_field_required"))
    if any(not is_valid_channel(c) for c in p.auto_join):
        errors.append(FieldError("autoJoin", "error_channel_invalid"))
    return errors


def random_nick() -> str:
    """Default random nickname: "u" + 7 hex digits (``secrets``), without device data."""
    return "u" + "".join(secrets.choice("0123456789abcdef") for _ in range(7))
