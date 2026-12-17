"""Conversion of DCC offer addresses (port of `IpCodec.kt`, CONTRACTS §2).

Accepted formats, as documented for CTCP DCC:

- unsigned 32-bit decimal integer, big-endian network order
  (classic form: 3405803786 = 203.0.113.10);
- dotted IPv4 (some modern clients);
- IPv6 literal, optionally in square brackets.

No DNS resolution: only literals are accepted. Host names are
rejected here and handled (if at all) by the network policy
(`address_policy.check_host`).
"""

from __future__ import annotations

import ipaddress
from dataclasses import dataclass
from enum import Enum

UINT32_MAX = 0xFFFF_FFFF
_HEX_IPV6 = frozenset("0123456789abcdefABCDEF:.")


class HostFamily(Enum):
    """Family of the address contained in a DCC offer."""

    IPV4 = "IPV4"
    IPV6 = "IPV6"


@dataclass(frozen=True)
class DccHost:
    """Literal address extracted from a DCC offer, already normalized."""

    family: HostFamily
    address: str


def _ascii_digits(s: str) -> bool:
    """True if `s` is non-empty and made only of ASCII digits (`str.isdigit` also accepts Unicode digits)."""
    return bool(s) and all("0" <= ch <= "9" for ch in s)


def parse(raw: str) -> DccHost | None:
    """Offer literal → normalized address, or None if invalid."""
    s = raw.strip()
    if not s:
        return None
    if _ascii_digits(s):
        return parse_uint32(s)
    if s.startswith("[") or ":" in s:
        return _parse_ipv6(s)
    return _parse_dotted(s)


def parse_uint32(s: str) -> DccHost | None:
    """Unsigned 32-bit integer → dotted IPv4. Rejects out-of-range values."""
    if len(s) > 10 or not _ascii_digits(s):
        return None
    v = int(s)
    if v > UINT32_MAX:
        return None
    return DccHost(HostFamily.IPV4, uint32_to_dotted(v))


def uint32_to_dotted(v: int) -> str:
    """32-bit integer → dotted form (`203.0.113.10`)."""
    return f"{(v >> 24) & 0xFF}.{(v >> 16) & 0xFF}.{(v >> 8) & 0xFF}.{v & 0xFF}"


def dotted_to_uint32(dotted: str) -> int | None:
    """Dotted IPv4 → unsigned 32-bit integer (for passive DCC replies)."""
    parts = dotted.split(".")
    if len(parts) != 4:
        return None
    acc = 0
    for p in parts:
        if len(p) > 3 or not _ascii_digits(p):
            return None
        n = int(p)
        if n > 255:
            return None
        acc = (acc << 8) | n
    return acc


def _parse_dotted(s: str) -> DccHost | None:
    v = dotted_to_uint32(s)
    return None if v is None else DccHost(HostFamily.IPV4, uint32_to_dotted(v))


def _parse_ipv6(s: str) -> DccHost | None:
    if s.startswith("["):
        if not s.endswith("]"):
            return None
        inner = s[1:-1]
    else:
        inner = s
    if not inner or len(inner) > 45:
        return None
    # Only characters allowed in an IPv6 literal (RFC 4291 §2.2), no zone id.
    if not all(ch in _HEX_IPV6 for ch in inner) or ":" not in inner:
        return None
    try:
        addr = ipaddress.IPv6Address(inner)
    except ipaddress.AddressValueError:
        return None
    mapped = addr.ipv4_mapped
    if mapped is not None:
        # As in Java (InetAddress turns ::ffff:a.b.c.d into Inet4Address): IPv4-mapped → IPv4.
        return DccHost(HostFamily.IPV4, str(mapped))
    return DccHost(HostFamily.IPV6, rfc5952(addr.packed))


def rfc5952(data: bytes) -> str:
    """Canonical IPv6 text form (RFC 5952 §4).

    Lowercase, no leading zeros, "::" on the longest run of zeros
    (at least 2 groups; on a tie the first, §4.2.3).
    """
    if len(data) != 16:
        raise ValueError("an IPv6 address is 16 bytes long")
    g = [(data[2 * i] << 8) | data[2 * i + 1] for i in range(8)]
    best_start = -1
    best_len = 0
    i = 0
    while i < 8:
        if g[i] == 0:
            j = i
            while j < 8 and g[j] == 0:
                j += 1
            if j - i > best_len and j - i >= 2:
                best_start = i
                best_len = j - i
            i = j
        else:
            i += 1
    out = ""
    i = 0
    while i < 8:
        if i == best_start:
            out += "::"
            i += best_len
            continue
        if out and not out.endswith(":"):
            out += ":"
        out += format(g[i], "x")
        i += 1
    return out
