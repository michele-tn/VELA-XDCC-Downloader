"""Security policy for DCC addresses (port of `DccAddressPolicy.kt`, CONTRACTS §15).

By default only public addresses. Ranges from RFC 1918 (private),
RFC 1122 (loopback/0.0.0.0), RFC 3927 (IPv4 link-local), RFC 4291 (IPv6
loopback, link-local, multicast), RFC 4193 (IPv6 ULA), RFC 6598 (CGNAT
100.64/10), RFC 5737 / RFC 3849 (documentation), RFC 2544 (198.18/15),
RFC 1112 (240/4 reserved).

The classification uses explicit byte comparisons, identical to the Kotlin
ones, and not the `is_private`/`is_reserved` properties of `ipaddress`, which
follow the IANA registry and would give results different from Android. As in
Java (`InetAddress` returns `Inet4Address` for `::ffff:a.b.c.d`), IPv4-mapped
addresses are classified as IPv4.

In addition to Kotlin (where resolution lives in the app's `LocalNetworkAccess`)
there is `check_host` here: it resolves a name and validates **every** address
returned, so a DNS name that also resolves to a LAN address is blocked
and the connection goes only to an already validated IP.
"""

from __future__ import annotations

import ipaddress
import socket
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import Enum

IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address

#: Resolver: host name → textual IP addresses. Injectable in tests (no real DNS).
Resolver = Callable[[str], Sequence[str]]


class AddressClass(Enum):
    """Address class used by the anti-SSRF/anti-probing policy (CONTRACTS §15)."""

    PUBLIC = "PUBLIC"
    PRIVATE = "PRIVATE"
    LOOPBACK = "LOOPBACK"
    LINK_LOCAL = "LINK_LOCAL"
    MULTICAST = "MULTICAST"
    RESERVED = "RESERVED"
    UNSPECIFIED = "UNSPECIFIED"


def classify(addr: IPAddress) -> AddressClass:
    """Class of the address according to the ranges documented in the module."""
    if isinstance(addr, ipaddress.IPv4Address):
        return _classify_v4(addr.packed)
    mapped = addr.ipv4_mapped
    if mapped is not None:
        return _classify_v4(mapped.packed)
    return _classify_v6(addr.packed)


def is_allowed(addr: IPAddress, allow_local_hosts: bool) -> bool:
    """True if the connection is allowed with the current setting."""
    c = classify(addr)
    if c is AddressClass.PUBLIC:
        return True
    if c in (AddressClass.PRIVATE, AddressClass.LOOPBACK, AddressClass.LINK_LOCAL):
        return allow_local_hosts
    # MULTICAST, RESERVED, UNSPECIFIED: never, not even with the switch on.
    return False


def _classify_v4(b: bytes) -> AddressClass:
    a0, a1, a2 = b[0], b[1], b[2]
    if a0 == 0:
        return AddressClass.UNSPECIFIED
    if a0 == 127:
        return AddressClass.LOOPBACK
    if a0 == 10:
        return AddressClass.PRIVATE
    if a0 == 172 and 16 <= a1 <= 31:
        return AddressClass.PRIVATE
    if a0 == 192 and a1 == 168:
        return AddressClass.PRIVATE
    if a0 == 169 and a1 == 254:
        return AddressClass.LINK_LOCAL
    if a0 == 100 and 64 <= a1 <= 127:
        return AddressClass.RESERVED
    if (a0, a1, a2) in ((192, 0, 2), (198, 51, 100), (203, 0, 113)):
        return AddressClass.RESERVED
    if a0 == 198 and 18 <= a1 <= 19:
        return AddressClass.RESERVED
    if 224 <= a0 <= 239:
        return AddressClass.MULTICAST
    if a0 >= 240:
        return AddressClass.RESERVED
    return AddressClass.PUBLIC


def _classify_v6(b: bytes) -> AddressClass:
    first, second = b[0], b[1]
    if b == bytes(16):  # :: (Inet6Address.isAnyLocalAddress)
        return AddressClass.UNSPECIFIED
    if b == bytes(15) + b"\x01":  # ::1 (isLoopbackAddress)
        return AddressClass.LOOPBACK
    if first == 0xFE and (second & 0xC0) == 0x80:  # fe80::/10 (isLinkLocalAddress)
        return AddressClass.LINK_LOCAL
    if first == 0xFF:  # ff00::/8 (isMulticastAddress)
        return AddressClass.MULTICAST
    if (first & 0xFE) == 0xFC:  # fc00::/7 ULA
        return AddressClass.PRIVATE
    if b[:4] == b"\x20\x01\x0d\xb8":  # 2001:db8::/32 documentation
        return AddressClass.RESERVED
    if first == 0xFE and (second & 0xC0) == 0xC0:  # fec0::/10 site-local (deprecated)
        return AddressClass.RESERVED
    return AddressClass.PUBLIC


@dataclass(frozen=True)
class HostCheck:
    """Outcome of resolving a host with validation of every address."""

    host: str
    #: All addresses returned by the resolver, in order and without duplicates.
    addresses: tuple[IPAddress, ...]
    #: Disallowed addresses with their class; one is enough to block the host.
    blocked: tuple[tuple[IPAddress, AddressClass], ...]

    @property
    def allowed(self) -> bool:
        """True if the name has at least one address and none is blocked."""
        return bool(self.addresses) and not self.blocked

    @property
    def connect_address(self) -> IPAddress | None:
        """Validated IP to connect to (the first one returned), or None if the host is blocked."""
        return self.addresses[0] if self.allowed else None

    @property
    def detail(self) -> str:
        """Description for log/panel: blocked addresses with their class."""
        return ", ".join(f"{a} ({c.name})" for a, c in self.blocked)


def system_resolver(host: str) -> list[str]:
    """Resolution with `socket.getaddrinfo` (blocking: call it off the GUI thread).

    An IP literal is returned as is without querying DNS.
    Resolution errors (`socket.gaierror`, a subclass of `OSError`)
    are propagated to the caller.
    """
    infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    return [str(info[4][0]) for info in infos]


def check_host(host: str, allow_local_hosts: bool, resolver: Resolver = system_resolver) -> HostCheck:
    """Resolves `host` and validates every address (CONTRACTS §15: IP validation after DNS).

    If even one of the addresses is local/reserved the host is blocked:
    otherwise a name with mixed public and LAN records would bypass the
    policy. Textual addresses that cannot be parsed are treated as
    `RESERVED` (blocked), as Kotlin does for unknown families.
    """
    addresses: list[IPAddress] = []
    blocked: list[tuple[IPAddress, AddressClass]] = []
    for text in resolver(host):
        try:
            addr = ipaddress.ip_address(text)
        except ValueError:
            # Not an IP: it cannot be validated, so it cannot be used.
            blocked.append((ipaddress.IPv4Address(0), AddressClass.RESERVED))
            continue
        if addr in addresses:
            continue
        addresses.append(addr)
        if not is_allowed(addr, allow_local_hosts):
            blocked.append((addr, classify(addr)))
    return HostCheck(host, tuple(addresses), tuple(blocked))
