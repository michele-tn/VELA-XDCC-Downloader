package it.vela.xdcc.irc

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.random.Random

class CoreLogicTest {

    @Test
    fun nickFallbackSequenceIsBounded() {
        val f = NickFallback("vela", "vela_")
        val seq = mutableListOf(f.current)
        while (true) seq += f.next() ?: break
        assertEquals(listOf("vela", "vela_", "vela1", "vela2", "vela3", "vela4", "vela5"), seq)
        assertNull(f.next())
    }

    @Test
    fun reconnectBackoffIsExponentialWithJitterAndCap() {
        val p = ReconnectPolicy(random = Random(42))
        for (attempt in 0..30) {
            val d = p.delayFor(attempt)
            val nominal = minOf(300_000L, 5_000L shl minOf(attempt, 20))
            assertTrue("attempt $attempt: $d", d in nominal / 2..nominal)
        }
        assertTrue(p.delayFor(50) <= 300_000)
    }

    @Test
    fun stateMachineFollowsContract6() {
        val sm = ConnectionStateMachine(ReconnectPolicy(random = Random(1)))
        assertEquals(ConnState.CONNECTING, sm.handle(ConnEvent.Start).to)
        assertEquals(ConnState.REGISTERING, sm.handle(ConnEvent.SocketOpened).to)
        assertEquals(ConnState.CONNECTED, sm.handle(ConnEvent.Registered).to)
        val t = sm.handle(ConnEvent.Failure(ErrorCode.NET_TIMEOUT))
        assertEquals(ConnState.RECONNECT_WAIT, t.to)
        assertTrue(t.retryInMs!! in 2_500L..5_000L) // first attempt after a successful session: backoff reset
        assertEquals(ConnState.CONNECTING, sm.handle(ConnEvent.RetryTimerFired).to)
        val t2 = sm.handle(ConnEvent.Failure(ErrorCode.NET_CONNECT))
        assertTrue(t2.retryInMs!! in 5_000L..10_000L)
        sm.handle(ConnEvent.RetryTimerFired)
        // Throttle with a declared time: never reconnect before it.
        val t3 = sm.handle(ConnEvent.Failure(ErrorCode.IRC_THROTTLED, waitAtLeastMs = 600_000))
        assertEquals(600_000L, t3.retryInMs)
        sm.handle(ConnEvent.RetryTimerFired)
        sm.handle(ConnEvent.SocketOpened)
        assertEquals(ConnState.FAILED_FINAL, sm.handle(ConnEvent.Failure(ErrorCode.IRC_NICK_EXHAUSTED)).to)
        // Illegal events: ignored, no implicit transition.
        val ignored = sm.handle(ConnEvent.Registered)
        assertTrue(ignored.ignored)
        assertEquals(ConnState.FAILED_FINAL, sm.state)
        assertEquals(ConnState.DISCONNECTED, sm.handle(ConnEvent.UserStop).to)
        assertTrue(sm.handle(ConnEvent.UserStop).ignored)
    }

    @Test
    fun finalErrorsDoNotRetry() {
        for (code in listOf(ErrorCode.NET_TLS, ErrorCode.IRC_SASL, ErrorCode.IRC_BANNED)) {
            val sm = ConnectionStateMachine()
            sm.handle(ConnEvent.Start)
            assertEquals(code.name, ConnState.FAILED_FINAL, sm.handle(ConnEvent.Failure(code)).to)
        }
    }

    @Test
    fun xdccTextAndReplies() {
        assertEquals(XdccText.Send(123), XdccText.parse("xdcc send #123"))
        assertEquals(XdccText.Send(5), XdccText.parse("  XDCC SEND 5 "))
        assertEquals(XdccText.Cancel, XdccText.parse("xdcc cancel"))
        assertEquals(XdccText.Remove(null), XdccText.parse("xdcc remove"))
        assertNull(XdccText.parse("xdcc send #abc"))
        assertEquals(XdccReply.Queued(12), XdccReplyClassifier.classify("\u0002Queued\u0002: added to queue, position 12"))
        assertNull(XdccReplyClassifier.classify("Welcome to the channel"))
    }

    @Test
    fun sizeFormat() {
        assertEquals("512 B", SizeFormat.human(512))
        assertEquals("1.0 KB", SizeFormat.human(1024))
        assertEquals("1.5 MB", SizeFormat.human(1_572_864))
        assertEquals("5.0 GB", SizeFormat.human(5_368_709_120))
    }

    @Test
    fun rateLimiterAllowsBurstThenSpaces() {
        var now = 0L
        val l = SendRateLimiter({ now }, burst = 3, intervalMs = 1000)
        assertEquals(listOf(0L, 0L, 0L), List(3) { l.reserve() })
        assertEquals(1000L, l.reserve())
        now = 5_000
        assertEquals(0L, l.reserve())
    }
}
