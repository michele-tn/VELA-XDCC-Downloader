"""Connection manager and panel log against the fake IRC server (loopback only)."""

import asyncio

from fake_irc import FakeIrcServer
from vela.core_irc.connection_sm import ConnState
from vela.core_irc.explainer import Direction
from vela.data.server_profile import ProfileSecrets, ServerProfile
from vela.services.connections import CommandLog, ConnectionManager, ConnectOptions


def test_connect_logs_masked_traffic_and_serves_as_gateway() -> None:
    async def body() -> None:
        async with FakeIrcServer() as srv:
            profile = ServerProfile(
                name="Trial", host="127.0.0.1", port=srv.port, tls=False, nick="tester", auto_join=("#bots",),
                secrets=ProfileSecrets.of(perform_commands=("PRIVMSG NickServ :IDENTIFY topsecret",)),
                id=5,
            )
            log = CommandLog(capacity=50)
            traffic: list[int] = []

            async def loader(pid: int) -> ServerProfile | None:
                return profile if pid == 5 else None

            mgr = ConnectionManager(log, lambda: ConnectOptions("ignored"), loader,
                                    on_traffic=lambda pid, _ev: traffic.append(pid))
            link = await asyncio.wait_for(mgr.ensure_connected("5"), 10)
            assert link is not None
            assert mgr.link_if_connected("5") is link
            assert mgr.connections.value[5].state is ConnState.CONNECTED
            assert mgr.active_count == 1
            assert mgr.server_name("5") == "Trial"
            await asyncio.wait_for(link.joined_channels.wait_for(lambda c: "#bots" in c), 5)
            assert await mgr.ensure_connected("99") is None
            texts = [e.wire_text for e in log.entries.value]
            assert any(e.direction is Direction.OUT and e.command == "NICK" for e in log.entries.value)
            assert all("topsecret" not in t for t in texts), "credentials never in clear in the panel"
            assert traffic and set(traffic) == {5}
            await mgr.disconnect_all()
            assert mgr.connections.value[5].state is ConnState.DISCONNECTED
            assert mgr.link_if_connected("5") is None

    asyncio.run(asyncio.wait_for(body(), 30))


def test_command_log_keeps_only_capacity_entries() -> None:
    log = CommandLog(capacity=2)
    assert log.entries.value == ()
    assert log.find(1) is None
