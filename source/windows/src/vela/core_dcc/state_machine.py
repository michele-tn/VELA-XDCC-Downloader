"""Download state machine (port of `DownloadStateMachine.kt`, CONTRACTS §1).

The CONTRACTS §1 transition table as a pure function. Returns
None for events not expected in the current state: the caller
logs and ignores them (never implicit transitions). The only mutator of the
state remains the download engine, which applies the returned actions.

Integrations approved in DECISIONS D-003 (points 7, 8, 9, 10) and D-017:
missing channel, offer/NOTICE in WAITING_RESUME, recovery after kill for
all states, user cancellation from every non-terminal state.

The enums are `StrEnum` with a value equal to the Kotlin name: they are saved and
read back (`DownloadState("QUEUED_LOCAL")`) with the same texts as Android
and the shared fixtures.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class DownloadState(StrEnum):
    """Download states (CONTRACTS §1, binding enum)."""

    QUEUED_LOCAL = "QUEUED_LOCAL"
    CONNECTING = "CONNECTING"
    JOINING = "JOINING"
    REQUEST_SENT = "REQUEST_SENT"
    QUEUED_BOT = "QUEUED_BOT"
    OFFER_RECEIVED = "OFFER_RECEIVED"
    TRANSFERRING = "TRANSFERRING"
    PAUSED_USER = "PAUSED_USER"
    PAUSED_NETWORK = "PAUSED_NETWORK"
    WAITING_RESUME = "WAITING_RESUME"
    COMPLETED = "COMPLETED"
    FAILED_RETRYABLE = "FAILED_RETRYABLE"
    FAILED_FINAL = "FAILED_FINAL"
    CANCELLED = "CANCELLED"

    @property
    def terminal(self) -> bool:
        """True for final states, which ignore every event."""
        return self in (DownloadState.COMPLETED, DownloadState.FAILED_FINAL, DownloadState.CANCELLED)


class DownloadEvent(StrEnum):
    """Events entering the state machine: user commands, IRC/DCC events, timers."""

    SLOT_AVAILABLE = "SLOT_AVAILABLE"
    USER_CANCEL = "USER_CANCEL"
    REGISTERED = "REGISTERED"
    NETWORK_ERROR = "NETWORK_ERROR"
    JOIN_CONFIRMED = "JOIN_CONFIRMED"
    CHANNEL_ERROR = "CHANNEL_ERROR"
    QUEUE_NOTICE = "QUEUE_NOTICE"
    OFFER_RECEIVED = "OFFER_RECEIVED"
    INVALID_PACK_NOTICE = "INVALID_PACK_NOTICE"
    OFFER_TIMEOUT = "OFFER_TIMEOUT"
    DISCONNECTED = "DISCONNECTED"
    VALIDATION_OK = "VALIDATION_OK"
    VALIDATION_FAILED = "VALIDATION_FAILED"
    TRANSFER_COMPLETE = "TRANSFER_COMPLETE"
    USER_PAUSE = "USER_PAUSE"
    NETWORK_LOST = "NETWORK_LOST"
    DISK_FULL = "DISK_FULL"
    USER_RESUME = "USER_RESUME"
    NETWORK_BACK = "NETWORK_BACK"
    RESUME_ACCEPTED = "RESUME_ACCEPTED"
    RESUME_REJECTED = "RESUME_REJECTED"
    RETRY = "RETRY"
    PROCESS_RESTARTED = "PROCESS_RESTARTED"


class DownloadAction(StrEnum):
    """Actions the engine must execute after a transition, in order."""

    OPEN_CONNECTION = "OPEN_CONNECTION"
    SEND_JOIN = "SEND_JOIN"
    SEND_REQUEST = "SEND_REQUEST"
    SAVE_QUEUE_POSITION = "SAVE_QUEUE_POSITION"
    VALIDATE_OFFER = "VALIDATE_OFFER"
    OPEN_TRANSFER = "OPEN_TRANSFER"
    VERIFY_AND_PUBLISH = "VERIFY_AND_PUBLISH"
    CLOSE_TRANSFER_KEEP_PART = "CLOSE_TRANSFER_KEEP_PART"
    SEND_RESUME = "SEND_RESUME"
    SCHEDULE_RETRY = "SCHEDULE_RETRY"
    REMOVE_FROM_QUEUE = "REMOVE_FROM_QUEUE"
    ASK_DELETE_PART = "ASK_DELETE_PART"
    ASK_RESTART_OR_CANCEL = "ASK_RESTART_OR_CANCEL"
    NOTIFY_USER = "NOTIFY_USER"
    WARN_QUEUE_POSITION_LOST = "WARN_QUEUE_POSITION_LOST"


@dataclass(frozen=True)
class DownloadContext:
    """Context needed for conditional transitions."""

    has_channel: bool = True
    has_part: bool = False
    attempts: int = 0
    max_attempts: int = 3


@dataclass(frozen=True)
class DownloadTransition:
    """Computed transition: source state, event, target state and ordered actions."""

    from_state: DownloadState
    event: DownloadEvent
    to: DownloadState
    actions: tuple[DownloadAction, ...]


_S = DownloadState
_E = DownloadEvent
_A = DownloadAction
_DEFAULT_CONTEXT = DownloadContext()


def _t(state: DownloadState, event: DownloadEvent, to: DownloadState, *actions: DownloadAction) -> DownloadTransition:
    return DownloadTransition(state, event, to, actions)


def next_transition(
    state: DownloadState, event: DownloadEvent, ctx: DownloadContext = _DEFAULT_CONTEXT
) -> DownloadTransition | None:
    """Transition for `event` in state `state`, or None if the event must be ignored."""
    if state.terminal:
        return None
    if event is _E.PROCESS_RESTARTED:
        return _recover(state, ctx)
    if event is _E.USER_CANCEL:
        if state is _S.QUEUED_LOCAL:
            return _t(state, event, _S.CANCELLED, _A.REMOVE_FROM_QUEUE)
        if state is _S.TRANSFERRING:
            return _t(state, event, _S.CANCELLED, _A.CLOSE_TRANSFER_KEEP_PART, _A.ASK_DELETE_PART)
        return _t(state, event, _S.CANCELLED, *((_A.ASK_DELETE_PART,) if ctx.has_part else ()))

    match state:
        case _S.QUEUED_LOCAL:
            if event is _E.SLOT_AVAILABLE:
                return _t(state, event, _S.CONNECTING, _A.OPEN_CONNECTION)
        case _S.CONNECTING:
            if event is _E.REGISTERED:
                if ctx.has_channel:
                    return _t(state, event, _S.JOINING, _A.SEND_JOIN)
                return _t(state, event, _S.REQUEST_SENT, _A.SEND_REQUEST)
            if event is _E.NETWORK_ERROR:
                return _t(state, event, _S.FAILED_RETRYABLE, _A.SCHEDULE_RETRY)
        case _S.JOINING:
            if event is _E.JOIN_CONFIRMED:
                return _t(state, event, _S.REQUEST_SENT, _A.SEND_REQUEST)
            if event is _E.CHANNEL_ERROR:
                return _t(state, event, _S.FAILED_FINAL, _A.NOTIFY_USER)
            if event in (_E.NETWORK_ERROR, _E.DISCONNECTED):
                return _t(state, event, _S.FAILED_RETRYABLE, _A.SCHEDULE_RETRY)
        case _S.REQUEST_SENT:
            if event is _E.QUEUE_NOTICE:
                return _t(state, event, _S.QUEUED_BOT, _A.SAVE_QUEUE_POSITION)
            if event is _E.OFFER_RECEIVED:
                return _t(state, event, _S.OFFER_RECEIVED, _A.VALIDATE_OFFER)
            if event is _E.INVALID_PACK_NOTICE:
                return _t(state, event, _S.FAILED_FINAL, _A.NOTIFY_USER)
            if event in (_E.OFFER_TIMEOUT, _E.DISCONNECTED):
                return _t(state, event, _S.FAILED_RETRYABLE, _A.SCHEDULE_RETRY)
        case _S.QUEUED_BOT:
            if event is _E.OFFER_RECEIVED:
                return _t(state, event, _S.OFFER_RECEIVED, _A.VALIDATE_OFFER)
            if event is _E.QUEUE_NOTICE:
                return _t(state, event, _S.QUEUED_BOT, _A.SAVE_QUEUE_POSITION)
            if event is _E.DISCONNECTED:
                return _t(state, event, _S.WAITING_RESUME, _A.WARN_QUEUE_POSITION_LOST)
        case _S.OFFER_RECEIVED:
            if event is _E.VALIDATION_OK:
                return _t(state, event, _S.TRANSFERRING, _A.OPEN_TRANSFER)
            if event is _E.VALIDATION_FAILED:
                return _t(state, event, _S.FAILED_FINAL, _A.NOTIFY_USER)
        case _S.TRANSFERRING:
            if event is _E.TRANSFER_COMPLETE:
                return _t(state, event, _S.COMPLETED, _A.VERIFY_AND_PUBLISH, _A.NOTIFY_USER)
            if event is _E.USER_PAUSE:
                return _t(state, event, _S.PAUSED_USER, _A.CLOSE_TRANSFER_KEEP_PART)
            if event in (_E.NETWORK_LOST, _E.DISCONNECTED):
                return _t(state, event, _S.PAUSED_NETWORK, _A.CLOSE_TRANSFER_KEEP_PART, _A.SCHEDULE_RETRY)
            if event is _E.DISK_FULL:
                return _t(state, event, _S.PAUSED_USER, _A.CLOSE_TRANSFER_KEEP_PART, _A.NOTIFY_USER)
        case _S.PAUSED_USER:
            if event is _E.USER_RESUME:
                return _t(state, event, _S.WAITING_RESUME, _A.SEND_REQUEST)
        case _S.PAUSED_NETWORK:
            if event in (_E.NETWORK_BACK, _E.USER_RESUME):
                return _t(state, event, _S.WAITING_RESUME, _A.SEND_REQUEST)
        case _S.WAITING_RESUME:
            # D-003/8: the bot resends the offer; reply with DCC RESUME at the .part offset.
            if event is _E.OFFER_RECEIVED:
                if ctx.has_part:
                    return _t(state, event, _S.WAITING_RESUME, _A.SEND_RESUME)
                return _t(state, event, _S.OFFER_RECEIVED, _A.VALIDATE_OFFER)
            if event is _E.QUEUE_NOTICE:
                return _t(state, event, _S.QUEUED_BOT, _A.SAVE_QUEUE_POSITION)
            if event is _E.RESUME_ACCEPTED:
                return _t(state, event, _S.TRANSFERRING, _A.OPEN_TRANSFER)
            # D-003/9: refusal = ACCEPT timeout or new offer without ACCEPT.
            if event is _E.RESUME_REJECTED:
                return _t(state, event, _S.FAILED_RETRYABLE, _A.ASK_RESTART_OR_CANCEL)
            if event is _E.INVALID_PACK_NOTICE:
                return _t(state, event, _S.FAILED_FINAL, _A.NOTIFY_USER)
            if event is _E.DISCONNECTED:
                return _t(state, event, _S.PAUSED_NETWORK, _A.SCHEDULE_RETRY)
        case _S.FAILED_RETRYABLE:
            if event is _E.RETRY:
                if ctx.attempts < ctx.max_attempts:
                    return _t(state, event, _S.QUEUED_LOCAL)
                return _t(state, event, _S.FAILED_FINAL, _A.NOTIFY_USER)
        case _:
            return None
    return None


def _recover(state: DownloadState, ctx: DownloadContext) -> DownloadTransition | None:
    """Recovery after process kill (CONTRACTS §1 last row + D-003/10)."""
    e = _E.PROCESS_RESTARTED
    if state in (_S.TRANSFERRING, _S.REQUEST_SENT, _S.QUEUED_BOT):
        return _t(state, e, _S.PAUSED_NETWORK)
    if state in (_S.CONNECTING, _S.JOINING):
        return _t(state, e, _S.QUEUED_LOCAL)
    if state in (_S.OFFER_RECEIVED, _S.WAITING_RESUME):
        return _t(state, e, _S.PAUSED_NETWORK if ctx.has_part else _S.QUEUED_LOCAL)
    # QUEUED_LOCAL, PAUSED_*, FAILED_RETRYABLE stay as they are.
    return None


class DownloadStateMachine:
    """Facade with the same name as the Kotlin object: `DownloadStateMachine.next(state, event, ctx)`."""

    next = staticmethod(next_transition)
