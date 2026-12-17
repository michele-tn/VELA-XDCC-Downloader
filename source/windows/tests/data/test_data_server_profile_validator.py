"""Server profile validation and random nickname: port of `ServerProfileValidatorTest.kt`."""

import re
from dataclasses import replace

import pytest

from vela.data.server_profile import (
    ServerProfile,
    is_valid_channel,
    is_valid_host,
    is_valid_nick,
    random_nick,
    validate,
)

OK = ServerProfile(name="Network", host="irc.example.net", auto_join=("#channel",))


def test_valid_profile_passes() -> None:
    assert validate(OK) == []


@pytest.mark.parametrize(
    "host", ["irc.example.net", "localhost", "203.0.113.10", "2001:db8::1", "[2001:db8::1]", "irc-1.example.org"]
)
def test_valid_hosts(host: str) -> None:
    assert is_valid_host(host)


@pytest.mark.parametrize(
    "host",
    [
        *("", "irc example.net", "-bad.example", "example..net", "3405803786", "1.2.3", "http://x"),
        *("fe80::1%eth0", "a" * 254, "[2001:db8::1", " 203.0.113.10"),
    ],
)
def test_invalid_hosts(host: str) -> None:
    assert not is_valid_host(host)


def test_port_nick_channel_rules() -> None:
    assert [e.field for e in validate(replace(OK, port=0))] == ["port"]
    assert [e.field for e in validate(replace(OK, port=70000))] == ["port"]
    assert is_valid_nick("vela_3fa")
    assert is_valid_nick("[away]")
    assert not is_valid_nick("1vela")
    assert not is_valid_nick("ve la")
    assert not is_valid_nick("a" * 31)
    assert is_valid_channel("#xdcc")
    assert not is_valid_channel("xdcc")
    assert not is_valid_channel("#a,b")
    assert [e.field for e in validate(replace(OK, auto_join=("#ok", "bad")))] == ["autoJoin"]


def test_all_field_errors_with_message_ids() -> None:
    bad = ServerProfile(name=" ", host="bad host", port=0, nick="1x", alt_nick="2y", username="a b", realname="")
    assert [(e.field, e.message_id) for e in validate(bad)] == [
        ("name", "error_field_required"),
        ("host", "error_host_invalid"),
        ("port", "error_port_invalid"),
        ("nick", "error_nick_invalid"),
        ("altNick", "error_nick_invalid"),
        ("username", "error_username_invalid"),
        ("realname", "error_field_required"),
    ]
    assert validate(replace(OK, alt_nick="")) == []


def test_random_nick_is_valid_and_neutral() -> None:
    for _ in range(200):
        n = random_nick()
        assert re.fullmatch(r"u[0-9a-f]{7}", n), n
        assert is_valid_nick(n)
