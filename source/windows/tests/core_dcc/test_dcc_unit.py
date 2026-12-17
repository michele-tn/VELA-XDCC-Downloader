"""Unit tests of the DCC core: port of `DccUnitTest.kt`, of the non-network part of
`DccEngineUnitTest.kt` and of `ContentSafetyTest.kt`, plus the post-DNS check (CONTRACTS §15)."""

from __future__ import annotations

import dataclasses
import io
from ipaddress import ip_address

import pytest

from vela.core_dcc import ack, address_policy, content_safety, filenames, ip, validator
from vela.core_dcc.address_policy import AddressClass
from vela.core_dcc.errors import DccError, DccErrorClass
from vela.core_dcc.messages import Send
from vela.core_dcc.validator import OfferAccept, OfferAcceptPassive, OfferPolicy, OfferReject, OfferVerdict

# --- IpCodec ---------------------------------------------------------------------------------


def test_uint32_round_trip() -> None:
    assert ip.uint32_to_dotted(3405803786) == "203.0.113.10"
    assert ip.dotted_to_uint32("203.0.113.10") == 3405803786
    assert ip.dotted_to_uint32("0.0.0.0") == 0
    assert ip.dotted_to_uint32("1.2.3") is None
    assert ip.dotted_to_uint32("01234.1.1.1") is None
    assert ip.parse("host.example") is None  # host names are not literals
    assert ip.parse("[2001:db8::1%eth0]") is None  # zone id rejected


def test_ipv6_canonical_form() -> None:
    def addr(s: str) -> str:
        h = ip.parse(s)
        assert h is not None, s
        return h.address

    assert addr("2001:0DB8:0000:0000:0000:0000:0000:0001") == "2001:db8::1"
    assert addr("[::1]") == "::1"
    assert addr("2001:db8:0:1:1:1:1:1") == "2001:db8:0:1:1:1:1:1"  # a single zero: no "::" (RFC 5952 §4.2.2)
    assert addr("2001:0:0:1:0:0:0:1") == "2001:0:0:1::1"  # longest run
    mapped = ip.parse("::ffff:203.0.113.10")
    assert mapped == ip.DccHost(ip.HostFamily.IPV4, "203.0.113.10")  # as in Java: IPv4-mapped → IPv4


def test_ipv6_rejects_non_literals() -> None:
    assert ip.parse("[::1") is None
    assert ip.parse("[]") is None
    assert ip.parse("12:34:zz::1") is None
    assert ip.parse("4294967296") is None
    assert ip.parse("") is None


# --- DccAck ----------------------------------------------------------------------------------


def test_ack_is_big_endian_and_wraps_over_4gib() -> None:
    assert ack.encode(1_048_576) == bytes([0, 0x10, 0, 0])
    five_gib = 5 * 1024 * 1024 * 1024  # 5368709120 = 0x1_4000_0000
    assert ack.encode(five_gib) == bytes([0x40, 0, 0, 0])
    assert ack.decode(ack.encode(five_gib)) == five_gib & 0xFFFF_FFFF
    assert ack.encode(0xFFFF_FFFF) == b"\xff\xff\xff\xff"
    assert ack.encode(0x1_0000_0000) == b"\x00\x00\x00\x00"
    assert ack.decode(ack.encode(4_294_967_296 + 10)) == 10  # 4 GiB + 10
    with pytest.raises(ValueError):
        ack.encode(-1)
    with pytest.raises(ValueError):
        ack.decode(b"\x00\x00\x00")


# --- DccAddressPolicy ------------------------------------------------------------------------


BLOCKED = [
    "10.1.2.3", "172.16.0.1", "172.31.255.255", "192.168.1.1", "127.0.0.1", "169.254.1.1",
    "224.0.0.1", "0.0.0.0", "255.255.255.255", "::1", "fe80::1", "fc00::1", "ff02::1", "100.64.0.1",
]  # fmt: skip


@pytest.mark.parametrize("text", BLOCKED)
def test_address_policy_blocks_local_by_default(text: str) -> None:
    assert not address_policy.is_allowed(ip_address(text), allow_local_hosts=False)


def test_address_policy_public_and_switch() -> None:
    assert address_policy.is_allowed(ip_address("8.8.8.8"), False)
    assert address_policy.is_allowed(ip_address("2a00:1450::1"), False)
    assert address_policy.is_allowed(ip_address("172.32.0.1"), False)  # 172.32/16 is outside 172.16/12
    # With the switch on, only private/loopback/link-local pass, never multicast or reserved.
    assert address_policy.is_allowed(ip_address("192.168.1.1"), True)
    assert address_policy.is_allowed(ip_address("127.0.0.1"), True)
    assert not address_policy.is_allowed(ip_address("224.0.0.1"), True)
    assert not address_policy.is_allowed(ip_address("0.0.0.0"), True)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("0.1.2.3", AddressClass.UNSPECIFIED),
        ("198.18.0.1", AddressClass.RESERVED),
        ("192.0.2.1", AddressClass.RESERVED),
        ("198.51.100.7", AddressClass.RESERVED),
        ("203.0.113.10", AddressClass.RESERVED),
        ("240.0.0.1", AddressClass.RESERVED),
        ("100.128.0.1", AddressClass.PUBLIC),
        ("::", AddressClass.UNSPECIFIED),
        ("2001:db8::1", AddressClass.RESERVED),
        ("fec0::1", AddressClass.RESERVED),
        ("fd12::1", AddressClass.PRIVATE),
        ("::ffff:192.168.1.1", AddressClass.PRIVATE),
        ("::ffff:127.0.0.1", AddressClass.LOOPBACK),
        ("fe80::1%3", AddressClass.LINK_LOCAL),
    ],
)
def test_address_classes(text: str, expected: AddressClass) -> None:
    assert address_policy.classify(ip_address(text)) is expected


def test_dns_resolving_to_lan_is_blocked() -> None:
    # CONTRACTS §15, mandatory test: one local address among those resolved is enough to block.
    check = address_policy.check_host("bot.example", False, lambda _h: ["8.8.8.8", "192.168.1.10"])
    assert not check.allowed
    assert check.connect_address is None
    assert check.blocked == ((ip_address("192.168.1.10"), AddressClass.PRIVATE),)
    assert "PRIVATE" in check.detail


def test_dns_public_only_is_allowed_and_connects_to_validated_ip() -> None:
    check = address_policy.check_host("bot.example", False, lambda _h: ["8.8.8.8", "8.8.8.8", "2a00:1450::1"])
    assert check.allowed
    assert check.addresses == (ip_address("8.8.8.8"), ip_address("2a00:1450::1"))
    assert check.connect_address == ip_address("8.8.8.8")


def test_dns_edge_cases() -> None:
    assert not address_policy.check_host("x", False, lambda _h: []).allowed
    assert not address_policy.check_host("x", True, lambda _h: ["not-an-ip"]).allowed
    assert address_policy.check_host("x", True, lambda _h: ["192.168.1.1"]).allowed
    assert not address_policy.check_host("x", True, lambda _h: ["224.0.0.1"]).allowed


def test_system_resolver_on_literal_does_not_need_dns() -> None:
    check = address_policy.check_host("127.0.0.1", False)
    assert not check.allowed
    assert check.blocked[0][1] is AddressClass.LOOPBACK


# --- DccError --------------------------------------------------------------------------------


def test_error_codes_are_stable() -> None:
    assert DccError.BLOCKED_HOST.code == "DCC-BLOCKED"
    assert DccError.BLOCKED_HOST.error_class is DccErrorClass.USER_ACTION
    assert DccError.NAT.code == "DCC-NAT"
    assert DccError.LISTEN.error_class is DccErrorClass.RETRYABLE
    assert DccError.WRITE.code == "FS-WRITE"
    assert len({e.code for e in DccError}) == len(DccError)


# --- OfferValidator --------------------------------------------------------------------------


def _offer(host: str, port: int = 5000, size: int | None = 1000, token: str | None = None) -> Send:
    h = ip.parse(host)
    assert h is not None
    return Send("f.mkv", h, port, size, token)


def _reject(v: OfferVerdict) -> DccError:
    assert isinstance(v, OfferReject), v
    return v.error


def test_validator_blocks_local_and_odd_offers() -> None:
    p = OfferPolicy()
    assert _reject(validator.validate(_offer("192.168.1.1"), "Bot", "Bot", None, p)) is DccError.BLOCKED_HOST
    assert _reject(validator.validate(_offer("2130706433"), "Bot", "Bot", None, p)) is DccError.BLOCKED_HOST
    assert _reject(validator.validate(_offer("[::1]"), "Bot", "Bot", None, p)) is DccError.BLOCKED_HOST
    assert _reject(validator.validate(_offer("198.51.100.7"), "Other", "Bot", None, p)) is DccError.UNEXPECTED_SENDER
    assert _reject(validator.validate(_offer("8.8.8.8", port=80), "Bot", "Bot", None, p)) is DccError.BAD_PORT
    assert _reject(validator.validate(_offer("8.8.8.8", size=0), "Bot", "Bot", None, p)) is DccError.BAD_SIZE
    assert _reject(validator.validate(_offer("8.8.8.8", size=5000), "Bot", "Bot", 4000, p)) is DccError.NO_SPACE
    # Passive: accepted with the token to return; rejected if disabled in settings.
    passive = _offer("8.8.8.8", port=0, token="7")
    assert validator.validate(passive, "Bot", "Bot", None, p) == OfferAcceptPassive("7")
    no_passive = dataclasses.replace(p, allow_passive=False)
    assert _reject(validator.validate(passive, "Bot", "Bot", None, no_passive)) is DccError.PASSIVE_UNSUPPORTED
    ok = validator.validate(_offer("8.8.8.8"), "bot", "Bot", None, p)
    assert ok == OfferAccept(ip_address("8.8.8.8"), 5000)
    # Explicit switch: local hosts allowed.
    local = dataclasses.replace(p, allow_local_hosts=True)
    assert isinstance(validator.validate(_offer("192.168.1.1"), "Bot", "Bot", None, local), OfferAccept)


def test_validator_blocked_detail_names_the_class() -> None:
    v = validator.validate(_offer("127.0.0.1"), "Bot", "Bot", None, OfferPolicy())
    assert v == OfferReject(DccError.BLOCKED_HOST, "127.0.0.1 (LOOPBACK)")


# --- FileNames -------------------------------------------------------------------------------


def test_file_names_are_sanitized_and_unique() -> None:
    assert filenames.sanitize("../../etc/passwd") == "passwd"
    assert filenames.sanitize("a<b>c.mkv") == "a_b_c.mkv"
    assert filenames.sanitize("CON.txt") == "_CON.txt"
    assert filenames.sanitize(".hidden") == "hidden"
    assert filenames.sanitize("...") == "download"
    assert filenames.sanitize("C:\\dir\\x.mkv") == "x.mkv"
    s = filenames.sanitize("a" * 400 + ".mkv")
    assert len(s) <= filenames.MAX_LENGTH
    assert s.endswith(".mkv")
    taken = {"f.mkv", "f (1).mkv"}
    assert filenames.unique("f.mkv", lambda n: n in taken) == "f (2).mkv"
    assert filenames.unique("noext", lambda n: n == "noext") == "noext (1)"
    assert filenames.part_name("f.mkv") == "f.mkv.part"


def test_extension_rules() -> None:
    assert filenames.extension("a.mkv") == "mkv"
    assert filenames.extension(".hidden") == ""
    assert filenames.extension("trailing.") == ""
    assert filenames.extension("x.averyveryverylongext") == ""
    assert filenames.sanitize("lpt1") == "_lpt1"
    assert filenames.sanitize("nul.tar.gz") == "_nul.tar.gz"


# --- ContentSafety ---------------------------------------------------------------------------


def test_risky_and_disguised_names_are_flagged() -> None:
    assert not content_safety.assess("Film.2024.1080p.mkv").risky
    assert content_safety.assess("setup.EXE").risky
    assert content_safety.assess("setup.EXE").extension == "exe"
    d = content_safety.assess("Film.2024.mkv.exe")
    assert d.risky and d.disguised
    assert content_safety.assess("Film.mkv     .scr").disguised
    assert content_safety.assess("report.xlsm").risky
    assert not content_safety.assess("report.xlsm").disguised
    assert not content_safety.assess("noext").risky


def test_sha256_matches_known_vectors() -> None:
    # FIPS 180-2 vectors: "" and "abc".
    empty = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    abc = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    assert content_safety.sha256(io.BytesIO(b"")) == empty
    assert content_safety.sha256(io.BytesIO(b"abc")) == abc


def test_sha256_reports_progress() -> None:
    seen: list[int] = []
    content_safety.sha256(io.BytesIO(b"x" * 200_000), seen.append)
    assert seen[-1] == 200_000
    assert seen == sorted(seen)
