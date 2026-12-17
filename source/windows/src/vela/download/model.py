"""Download model (port of `DownloadModel.kt`, CONTRACTS §1-§2).

Bytes and offsets are Python `int` (arbitrary precision, equivalent to the
`Long` required by CONTRACTS §2). Volatile progress is never
persisted per chunk: only state, offset at pause/completion and metadata.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import BinaryIO, Protocol

from vela.core_dcc.state_machine import DownloadState
from vela.core_irc.client import IrcEvent
from vela.core_irc.connection_sm import ConnState
from vela.core_irc.flow import EventStream, StateValue


@dataclass(frozen=True, slots=True)
class DownloadRequest:
    """User request: a pack of a bot on a network (profile), optional channel."""

    network_id: str
    server_name: str
    channel: str | None
    bot: str
    pack: int
    listed_name: str | None = None
    listed_size: int | None = None


@dataclass(frozen=True, slots=True)
class DownloadRecord:
    id: int
    request: DownloadRequest
    state: DownloadState
    file_name: str | None
    size: int | None
    offset: int
    queue_position: int | None
    error_code: str | None
    error_detail: str | None
    attempts: int
    created_at: int
    updated_at: int
    result_ref: str | None = None


@dataclass(frozen=True, slots=True)
class DownloadProgress:
    position: int
    bytes_per_second: int


@dataclass(frozen=True, slots=True)
class TransitionLog:
    """Diagnostic log entry (CONTRACTS §1: every transition is recorded)."""

    download_id: int
    from_state: DownloadState
    event: str
    to_state: DownloadState | None
    at_ms: int
    note: str | None


@dataclass(frozen=True, slots=True)
class Published:
    ref: str


@dataclass(frozen=True, slots=True)
class PublishFailed:
    code: str
    detail: str


PublishResult = Published | PublishFailed


class DownloadStore(Protocol):
    """Download persistence. Never called per chunk."""

    async def create(self, record: DownloadRecord) -> int: ...
    async def update(self, record: DownloadRecord) -> None: ...
    async def load_all(self) -> list[DownloadRecord]: ...
    async def log(self, entry: TransitionLog) -> None: ...
    async def delete(self, download_id: int) -> None: ...


class PartStorage(Protocol):
    """Private `.part` files and verified publication (CONTRACTS §15)."""

    def free_bytes(self) -> int | None: ...
    def part_length(self, download_id: int, file_name: str) -> int: ...
    def open_part(self, download_id: int, file_name: str, offset: int) -> BinaryIO: ...
    def publish(self, download_id: int, file_name: str, expected_size: int | None) -> PublishResult: ...
    def delete_part(self, download_id: int, file_name: str) -> None: ...
    def destination_ready(self) -> bool: ...


@dataclass(frozen=True, slots=True)
class SecurityNotice:
    """Security event for the explanations panel (CONTRACTS §15)."""

    network_id: str
    template_id: str
    args: dict[str, str]
    raw_line: str
    at_ms: int


@dataclass(frozen=True, slots=True)
class EngineConfig:
    """Timeouts and limits (CONTRACTS §1, contractual defaults as on Android)."""

    connect_timeout_ms: int = 45_000
    join_timeout_ms: int = 30_000
    offer_timeout_ms: int = 120_000
    resume_timeout_ms: int = 30_000
    same_bot_delay_ms: int = 5_000
    max_active: int = 2
    max_attempts: int = 3
    retry_base_ms: int = 5_000
    dcc_connect_timeout_ms: int = 30_000
    inactivity_timeout_ms: int = 60_000
    send_acks: bool = True
    passive_port_min: int = 49_152
    passive_port_max: int = 49_200
    passive_accept_timeout_ms: int = 60_000


@dataclass(frozen=True, slots=True)
class UnexpectedOffer:
    """Unsolicited DCC offer: never accepted automatically (CONTRACTS §15)."""

    id: int
    network_id: str
    nick: str
    file_name: str
    size: int | None
    passive: bool
    received_at: int
    expires_at: int


class IrcLink(Protocol):
    """IRC connection used by the engine (satisfied by `IrcClient`)."""

    @property
    def network_id(self) -> str: ...
    @property
    def events(self) -> EventStream[IrcEvent]: ...
    @property
    def state(self) -> StateValue[ConnState]: ...
    @property
    def joined_channels(self) -> StateValue[frozenset[str]]: ...
    @property
    def local_address(self) -> str | None:
        """Local address of the IRC connection: the one communicated to the bot in passive DCC."""
        ...
    async def send_raw(self, line: str, origin: str | None = None) -> None: ...


class NetworkGateway(Protocol):
    """Provides (opening it if needed) the connection to a network configured by the user."""

    async def ensure_connected(self, network_id: str) -> IrcLink | None: ...
    def link_if_connected(self, network_id: str) -> IrcLink | None: ...
