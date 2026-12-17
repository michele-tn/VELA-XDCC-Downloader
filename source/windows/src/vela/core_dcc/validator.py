"""Validation of DCC SEND offers (port of `OfferValidator.kt`, CONTRACTS §15).

The address of an offer is always a literal (integer, IPv4 or IPv6, see
`ip`): no DNS resolution, so the connection goes exactly to the
validated IP.
"""

from __future__ import annotations

import ipaddress
from dataclasses import dataclass

from vela.core_dcc import address_policy
from vela.core_dcc.address_policy import IPAddress
from vela.core_dcc.errors import DccError
from vela.core_dcc.messages import Send


@dataclass(frozen=True)
class OfferPolicy:
    """Acceptance rules of an offer (CONTRACTS §15, DCC security)."""

    allow_local_hosts: bool = False
    min_port: int = 1024
    max_port: int = 65535
    #: Passive/reverse DCC (port 0 + token): the bot connects to a port we open.
    allow_passive: bool = True


@dataclass(frozen=True)
class OfferAccept:
    """Accepted active offer: connect exactly to `address`:`port`."""

    address: IPAddress
    port: int


@dataclass(frozen=True)
class OfferAcceptPassive:
    """Acceptable passive offer: a port is opened and communicated to the bot with the same `token`."""

    token: str


@dataclass(frozen=True)
class OfferReject:
    """Rejected offer: stable error code and detail for log/panel."""

    error: DccError
    detail: str


OfferVerdict = OfferAccept | OfferAcceptPassive | OfferReject


def validate(
    offer: Send,
    from_nick: str,
    expected_bot: str,
    free_bytes: int | None,
    policy: OfferPolicy,
) -> OfferVerdict:
    """Evaluates an offer before any connection.

    Order of checks identical to Kotlin: expected sender (case-insensitive),
    positive size and free space, passive (token only, the bot's IP is not
    contacted), port in range, address class.
    """
    if from_nick.lower() != expected_bot.lower():
        return OfferReject(DccError.UNEXPECTED_SENDER, from_nick)
    size = offer.size
    if size is not None and size <= 0:
        return OfferReject(DccError.BAD_SIZE, str(size))
    if size is not None and free_bytes is not None and size > free_bytes:
        return OfferReject(DccError.NO_SPACE, str(size))
    if offer.passive:
        # In passive mode the bot's IP is not contacted: only the token to be returned matters.
        if not policy.allow_passive or offer.token is None:
            return OfferReject(DccError.PASSIVE_UNSUPPORTED, offer.filename)
        return OfferAcceptPassive(offer.token)
    if not policy.min_port <= offer.port <= policy.max_port:
        return OfferReject(DccError.BAD_PORT, str(offer.port))
    # The literal is already normalized by `ip.parse`: no DNS resolution.
    addr = ipaddress.ip_address(offer.host.address)
    if not address_policy.is_allowed(addr, policy.allow_local_hosts):
        return OfferReject(DccError.BLOCKED_HOST, f"{offer.host.address} ({address_policy.classify(addr).name})")
    return OfferAccept(addr, offer.port)
