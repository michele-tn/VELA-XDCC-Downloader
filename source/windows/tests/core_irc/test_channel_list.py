"""Shared fixtures for the LIST reply (RFC 2812 §3.2.6, §5.1)."""

from typing import Any

import pytest

from conftest import load_cases
from vela.core_irc import parser
from vela.core_irc.channel_list import ChannelListCollector

CASES = load_cases("channel_list.json")


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
def test_channel_list_fixture(case: dict[str, Any]) -> None:
    col = ChannelListCollector()
    for line in case["input"]:
        msg = parser.parse(line)
        assert msg is not None
        assert col.feed(msg)
    exp = case["expected"]
    assert col.complete == exp["complete"]
    assert [{"name": c.name, "users": c.users, "topic": c.topic} for c in col.channels] == exp["channels"]


def test_unrelated_message_ignored() -> None:
    msg = parser.parse(":s PRIVMSG #a :hi")
    assert msg is not None
    assert not ChannelListCollector().feed(msg)
