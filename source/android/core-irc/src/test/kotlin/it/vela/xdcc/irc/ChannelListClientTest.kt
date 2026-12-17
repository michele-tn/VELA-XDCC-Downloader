package it.vela.xdcc.irc

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** LIST on the registered connection against the fake IRC server on loopback (RFC 2812 §3.2.6). */
class ChannelListClientTest {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)

    @After
    fun tearDown() = scope.cancel()

    private fun client(port: Int) = IrcClient(
        IrcConfig(
            networkId = "fake", host = "127.0.0.1", port = port, tls = false, nick = "vela", altNick = "vela_",
            username = "vela", realname = "VELA user", versionReply = "VELA 0.1.0", watchdogTickMs = 50,
        ),
        scope,
    )

    @Test
    fun completeListIsCollected() = runBlocking {
        val lines = listOf(
            ":fake.server 321 {nick} Channel :Users  Name",
            ":fake.server 322 {nick} #files 42 :[+nt] XDCC files",
            ":fake.server 322 {nick} * 5 :",
            ":fake.server 322 {nick} #music 7 :Music only",
            ":fake.server 323 {nick} :End of /LIST",
        )
        FakeIrcServer(listReply = lines).use { srv ->
            val c = client(srv.port)
            c.start()
            withTimeout(10_000) { c.state.first { it == ConnState.CONNECTED } }
            val r = withTimeout(10_000) { c.requestChannelList(pollMs = 20) }!!
            assertTrue(r.complete)
            assertEquals(listOf(ListedChannel("#files", 42, "[+nt] XDCC files"), ListedChannel("#music", 7, "Music only")), r.channels)
            assertTrue(srv.received.contains("LIST"))
            c.stop()
        }
    }

    @Test
    fun silenceAfterSomeLinesGivesPartialResult() = runBlocking {
        FakeIrcServer(listReply = listOf(":fake.server 322 {nick} #z 9 :topic")).use { srv ->
            val c = client(srv.port)
            c.start()
            withTimeout(10_000) { c.state.first { it == ConnState.CONNECTED } }
            val r = withTimeout(10_000) { c.requestChannelList(idleTimeoutMs = 300, pollMs = 20) }!!
            assertFalse(r.complete)
            assertEquals(listOf(ListedChannel("#z", 9, "topic")), r.channels)
            c.stop()
        }
    }
}
