"""IRC connection state machine (CONTRACTS §6): states, events,
reconnection backoff and nick fallback. No I/O."""

from __future__ import annotations

import enum
import random
from dataclasses import dataclass

from vela.core_irc.errors import ErrorClass, ErrorCode


class ConnState(enum.Enum):
    """Per-network connection states (CONTRACTS §6)."""

    DISCONNECTED = "DISCONNECTED"
    CONNECTING = "CONNECTING"
    REGISTERING = "REGISTERING"
    CONNECTED = "CONNECTED"
    RECONNECT_WAIT = "RECONNECT_WAIT"
    FAILED_FINAL = "FAILED_FINAL"


# Events that drive the connection state machine.


@dataclass(frozen=True, slots=True)
class Start:
    pass


@dataclass(frozen=True, slots=True)
class SocketOpened:
    pass


@dataclass(frozen=True, slots=True)
class Registered:
    pass


@dataclass(frozen=True, slots=True)
class Failure:
    code: ErrorCode
    wait_at_least_ms: int | None = None


@dataclass(frozen=True, slots=True)
class RetryTimerFired:
    pass


@dataclass(frozen=True, slots=True)
class UserStop:
    pass


ConnEvent = Start | SocketOpened | Registered | Failure | RetryTimerFired | UserStop


@dataclass(frozen=True, slots=True)
class ConnTransition:
    """Recorded transition (previous state, event, new state, reconnection delay)."""

    from_state: ConnState
    event: ConnEvent
    to: ConnState
    retry_in_ms: int | None = None
    ignored: bool = False


class ReconnectPolicy:
    """Exponential backoff with jitter (CONTRACTS §6): base 5 s, cap 5 min.

    "Equal jitter": delay in [d/2, d], with d = min(cap, base·2^attempt).
    """

    def __init__(self, base_ms: int = 5_000, cap_ms: int = 300_000, rng: random.Random | None = None) -> None:
        self._base_ms = base_ms
        self._cap_ms = cap_ms
        # Not cryptographic: it only spreads reconnections over time.
        self._random = rng if rng is not None else random.Random()

    def delay_for(self, attempt: int) -> int:
        exp = self._cap_ms if attempt >= 20 else min(self._cap_ms, self._base_ms << attempt)
        half = exp // 2
        return half + self._random.randint(0, half)


MAX_SUFFIX_ATTEMPTS = 5


class NickFallback:
    """Nick fallback during registration (CONTRACTS §6): primary, alternative,
    then a progressive numeric suffix on the primary (max 5 attempts), then
    exhausted. Never infinite loops."""

    def __init__(self, primary: str, alternate: str | None) -> None:
        seq = [primary]
        if alternate is not None and alternate.strip() and alternate.lower() != primary.lower():
            seq.append(alternate)
        seq.extend(f"{primary}{i}" for i in range(1, MAX_SUFFIX_ATTEMPTS + 1))
        self._sequence: tuple[str, ...] = tuple(seq)
        self._index = 0

    @property
    def current(self) -> str:
        return self._sequence[self._index]

    def next(self) -> str | None:
        """Next nick after a 433, or None if the attempts are exhausted."""
        if self._index + 1 < len(self._sequence):
            self._index += 1
            return self._sequence[self._index]
        return None

    def reset(self) -> None:
        self._index = 0


_FAILABLE = frozenset({ConnState.CONNECTING, ConnState.REGISTERING, ConnState.CONNECTED})


class ConnectionStateMachine:
    """Pure connection state machine: no I/O, decisions only.

    Events not expected in the current state are ignored and recorded.
    """

    def __init__(self, policy: ReconnectPolicy | None = None) -> None:
        self._policy = policy if policy is not None else ReconnectPolicy()
        self._state = ConnState.DISCONNECTED
        self._attempt = 0

    @property
    def state(self) -> ConnState:
        return self._state

    def handle(self, event: ConnEvent) -> ConnTransition:
        from_state = self._state
        to: ConnState | None = None
        retry: int | None = None
        match event:
            case Start():
                if from_state in (ConnState.DISCONNECTED, ConnState.FAILED_FINAL):
                    self._attempt = 0
                    to = ConnState.CONNECTING
            case SocketOpened():
                if from_state == ConnState.CONNECTING:
                    to = ConnState.REGISTERING
            case Registered():
                if from_state == ConnState.REGISTERING:
                    self._attempt = 0  # backoff reset after successful registration
                    to = ConnState.CONNECTED
            case Failure(code=code, wait_at_least_ms=wait):
                if from_state in _FAILABLE:
                    if code.error_class == ErrorClass.RETRYABLE:
                        d = self._policy.delay_for(self._attempt)
                        self._attempt += 1
                        retry = max(d, wait or 0)
                        to = ConnState.RECONNECT_WAIT
                    else:
                        to = ConnState.FAILED_FINAL
            case RetryTimerFired():
                if from_state == ConnState.RECONNECT_WAIT:
                    to = ConnState.CONNECTING
            case UserStop():
                if from_state != ConnState.DISCONNECTED:
                    to = ConnState.DISCONNECTED
        if to is None:
            return ConnTransition(from_state, event, from_state, ignored=True)
        self._state = to
        return ConnTransition(from_state, event, to, retry)
