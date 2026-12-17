"""Fixtures shared with Android (CONTRACTS §10): same assertions as
`DccParserFixtureTest.kt` and `StateMachineFixtureTest.kt`."""

from __future__ import annotations

from typing import Any

import pytest

from conftest import load_cases
from vela.core_dcc import messages
from vela.core_dcc.messages import Accept, Invalid, Resume, Send
from vela.core_dcc.state_machine import (
    DownloadContext,
    DownloadEvent,
    DownloadState,
    DownloadStateMachine,
    next_transition,
)

DCC_CASES = load_cases("dcc_offer.json")
STATE_CASES = load_cases("state_transitions.json")


def test_dcc_fixture_count() -> None:
    assert len(DCC_CASES) >= 15, "empty fixtures"


@pytest.mark.parametrize("case", DCC_CASES, ids=[c["id"] for c in DCC_CASES])
def test_dcc_offer_fixture(case: dict[str, Any]) -> None:
    cid = case["id"]
    exp = case["expected"]
    got = messages.parse(case["input"])
    if exp is None:
        assert got is None, cid
        return
    kind = exp["type"]
    if kind == "SEND":
        assert isinstance(got, Send), f"{cid}: expected SEND, got {got}"
        assert got.filename == exp["filename"], cid
        assert got.host.address == exp["host"], cid
        assert got.host.family.name == exp["family"], cid
        assert got.port == exp["port"], cid
        assert got.size == exp["size"], cid
        assert got.token == exp["token"], cid
        assert got.passive == exp["passive"], cid
    elif kind in ("RESUME", "ACCEPT"):
        assert isinstance(got, Resume | Accept), f"{cid}: expected {kind}, got {got}"
        assert ("RESUME" if isinstance(got, Resume) else "ACCEPT") == kind, cid
        assert got.filename == exp["filename"], cid
        assert got.port == exp["port"], cid
        assert got.position == exp["position"], cid
        assert got.token == exp["token"], cid
    elif kind == "INVALID":
        assert isinstance(got, Invalid), f"{cid}: expected INVALID, got {got}"
        assert got.reason.name == exp["reason"], cid
    else:
        pytest.fail(f"{cid}: unknown expected type")


def _context(raw: dict[str, Any]) -> DownloadContext:
    return DownloadContext(
        has_channel=raw.get("hasChannel", True),
        has_part=raw.get("hasPart", False),
        attempts=raw.get("attempts", 0),
        max_attempts=raw.get("maxAttempts", 3),
    )


@pytest.mark.parametrize("case", STATE_CASES, ids=[c["id"] for c in STATE_CASES])
def test_state_transition_fixture(case: dict[str, Any]) -> None:
    cid = case["id"]
    inp = case["input"]
    state = DownloadState(inp["state"])
    event = DownloadEvent(inp["event"])
    exp = case["expected"]
    got = next_transition(state, event, _context(inp["context"]))
    if exp["state"] is None:
        assert got is None, f"{cid}: the event should have been ignored"
    else:
        assert got is not None, f"{cid}: missing transition"
        assert got.to.name == exp["state"], cid
        assert [a.name for a in got.actions] == exp["actions"], cid


def test_state_fixture_coverage() -> None:
    covered = {
        (c["input"]["state"], c["input"]["event"]) for c in STATE_CASES if c["expected"]["state"] is not None
    }
    assert len(covered) >= 35


def test_terminal_states_ignore_everything() -> None:
    for s in (s for s in DownloadState if s.terminal):
        for e in DownloadEvent:
            assert DownloadStateMachine.next(s, e) is None, f"{s}/{e}"


def test_every_non_terminal_state_can_be_cancelled() -> None:
    for s in (s for s in DownloadState if not s.terminal):
        t = DownloadStateMachine.next(s, DownloadEvent.USER_CANCEL)
        assert t is not None and t.to is DownloadState.CANCELLED, s.name


def test_enums_match_contract_names() -> None:
    # CONTRACTS §1: same names as the Kotlin enum (persistence and fixtures).
    assert [s.value for s in DownloadState] == [
        "QUEUED_LOCAL", "CONNECTING", "JOINING", "REQUEST_SENT", "QUEUED_BOT", "OFFER_RECEIVED", "TRANSFERRING",
        "PAUSED_USER", "PAUSED_NETWORK", "WAITING_RESUME", "COMPLETED", "FAILED_RETRYABLE", "FAILED_FINAL", "CANCELLED",
    ]  # fmt: skip
