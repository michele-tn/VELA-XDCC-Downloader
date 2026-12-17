"""Collector for the reply to ``LIST`` (M6_DESIGN §4).

Protocol (RFC 2812):
- §3.2.6 ``LIST``: the server replies with the list of visible channels;
  private channels may appear as ``*`` (hidden name).
- §5.1 ``321 RPL_LISTSTART`` (optional, many servers do not send it),
  ``322 RPL_LIST "<channel> <# visible> :<topic>"`` for each channel,
  ``323 RPL_LISTEND ":End of LIST"``.

The collector is pure (no I/O): it receives already-parsed messages and
returns the channels. Names are compared case-insensitively: a duplicate
replaces the previous entry. Without ``323`` (timeout or disconnection) the
result is partial (``complete`` false, code ``IRC-LIST``).
"""

from __future__ import annotations

from dataclasses import dataclass

from vela.core_irc.message import IrcMessage

RPL_LISTSTART = "321"
RPL_LIST = "322"
RPL_LISTEND = "323"
MAX_CHANNELS = 50_000
_MAX_TOPIC = 512


@dataclass(frozen=True, slots=True)
class ListedChannel:
    name: str
    users: int | None
    topic: str


class ChannelListCollector:
    """Accumulates 322 lines up to 323. One instance per ``LIST`` sent."""

    def __init__(self) -> None:
        self._channels: dict[str, ListedChannel] = {}
        self.complete = False

    def feed(self, msg: IrcMessage) -> bool:
        """Processes a message; returns True if it belonged to the LIST reply."""
        if msg.command == RPL_LISTSTART:
            return True
        if msg.command == RPL_LISTEND:
            self.complete = True
            return True
        if msg.command != RPL_LIST:
            return False
        # params: <client> <channel> <# visible> [:<topic>]
        if len(msg.params) < 3:
            return True
        name = msg.params[1]
        if name == "*" or not name.startswith(("#", "&", "+", "!")):
            return True
        key = name.lower()
        if key not in self._channels and len(self._channels) >= MAX_CHANNELS:
            return True
        users = int(msg.params[2]) if msg.params[2].isdigit() else None
        topic = msg.params[3][:_MAX_TOPIC] if len(msg.params) > 3 else ""
        self._channels.pop(key, None)
        self._channels[key] = ListedChannel(name, users, topic)
        return True

    @property
    def channels(self) -> list[ListedChannel]:
        """Channels received so far, in arrival order (the last duplicate goes at the end)."""
        return list(self._channels.values())


__all__ = ["MAX_CHANNELS", "ChannelListCollector", "ListedChannel"]
