package it.vela.xdcc.irc

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.util.concurrent.CopyOnWriteArrayList
import kotlin.random.Random

class IrcClientIntegrationTest {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val events = CopyOnWriteArrayList<IrcEvent>()

    @After
    fun tearDown() = scope.cancel()

    private fun config(port: Int, sasl: SaslPlain? = null, autoJoin: List<ChannelSpec> = emptyList()) = IrcConfig(
        networkId = "fake",
        host = "127.0.0.1",
        port = port,
        tls = false,
        nick = "vela",
        altNick = "vela_",
        username = "vela",
        realname = "VELA user",
        sasl = sasl,
        autoJoin = autoJoin,
        versionReply = "VELA 0.1.0",
        joinDelayMs = 50,
        watchdogTickMs = 50,
    )

    private fun client(cfg: IrcConfig, policy: ReconnectPolicy = ReconnectPolicy(50, 200, Random(7))): IrcClient {
        val c = IrcClient(cfg, scope, policy = policy)
        scope.launch { c.events.collect { events += it } }
        return c
    }

    private fun traffic() = events.filterIsInstance<IrcEvent.Traffic>()

    @Test
    fun registersWithSaslNickFallbackPingAndJoin() = runBlocking {
        FakeIrcServer(takenNicks = setOf("vela"), saslAccount = "acct", saslPassword = "hunter2").use { srv ->
            val c = client(config(srv.port, SaslPlain("acct", "hunter2"), listOf(ChannelSpec("#test"))))
            Thread.sleep(100) // the collector must be active before the first event
            c.start()
            withTimeout(10_000) { c.joinedChannels.first { "#test" in it } }
            assertEquals(ConnState.CONNECTED, c.state.value)
            assertEquals("vela_", c.currentNick.value)
            withTimeout(5_000) { while (srv.received.none { it.startsWith("PONG") }) Thread.sleep(20) }
            assertTrue(srv.received.contains("PONG fake-token"))
            assertTrue(srv.received.contains("MODE vela_ +i"))
            assertTrue(srv.received.contains("CAP REQ :sasl multi-prefix server-time"))

            // The event collector runs on another thread: wait until it has registered the echo.
            withTimeout(5_000) { while (traffic().none { it.direction == Direction.IN && it.message.command == "JOIN" }) Thread.sleep(20) }
            val t = traffic()
            // Every outgoing command appears in the panel before the reply it provokes.
            val outJoin = t.indexOfFirst { it.direction == Direction.OUT && it.message.command == "JOIN" }
            val inJoin = t.indexOfFirst { it.direction == Direction.IN && it.message.command == "JOIN" }
            assertTrue("outgoing JOIN $outJoin, echo $inJoin", outJoin in 0 until inJoin)
            assertEquals("explain.join.in_self", t[inJoin].explanation.templateId)
            assertEquals("autojoin", t[outJoin].origin)
            // No credentials in the events.
            val dump = t.joinToString("\n") { it.explanation.maskedRaw + it.message.toLine() + it.explanation.args }
            assertFalse(dump.contains("hunter2"))
            assertTrue(t.any { it.explanation.maskedRaw == "AUTHENTICATE ****" })

            c.stop("bye")
            assertEquals(ConnState.DISCONNECTED, c.state.value)
            withTimeout(5_000) { while (srv.received.none { it.startsWith("QUIT") }) Thread.sleep(20) }
        }
    }

    @Test
    fun nickExhaustionEndsInFailedFinal() = runBlocking {
        val taken = setOf("vela", "vela_", "vela1", "vela2", "vela3", "vela4", "vela5")
        FakeIrcServer(takenNicks = taken).use { srv ->
            val c = client(config(srv.port))
            Thread.sleep(100)
            c.start()
            withTimeout(10_000) { c.state.first { it == ConnState.FAILED_FINAL } }
            // The event collector runs on another thread: wait until it has registered the failing transition.
            withTimeout(5_000) { while (events.none { it is IrcEvent.State && it.error != null }) Thread.sleep(20) }
            val err = events.filterIsInstance<IrcEvent.State>().last { it.error != null }.error
            assertEquals(ErrorCode.IRC_NICK_EXHAUSTED, err)
            assertEquals(7, srv.received.count { it.startsWith("NICK ") }) // never an infinite loop
        }
    }

    @Test
    fun reconnectsAfterServerDropsConnection() = runBlocking {
        FakeIrcServer(closeAfterWelcomeTimes = 1).use { srv ->
            val c = client(config(srv.port))
            Thread.sleep(100)
            c.start()
            withTimeout(10_000) { while (srv.welcomes < 2) Thread.sleep(20) }
            withTimeout(5_000) { c.state.first { it == ConnState.CONNECTED } }
            val states = events.filterIsInstance<IrcEvent.State>().map { it.transition.to }
            assertTrue(states.toString(), ConnState.RECONNECT_WAIT in states)
            c.stop()
        }
    }

    @Test
    fun silentServerTriggersPingThenTimeout() = runBlocking {
        FakeIrcServer(silentAfterWelcome = true).use { srv ->
            val cfg = config(srv.port).copy(idlePingMs = 300, pingTimeoutMs = 300, reconnect = false)
            val c = client(cfg)
            Thread.sleep(100)
            c.start()
            withTimeout(10_000) { c.state.first { it == ConnState.DISCONNECTED && srv.welcomes == 1 } }
            assertTrue(srv.received.any { it.startsWith("PING vela-") })
            val err = events.filterIsInstance<IrcEvent.State>().mapNotNull { it.error }
            assertTrue(err.toString(), ErrorCode.NET_TIMEOUT in err)
        }
    }
}
