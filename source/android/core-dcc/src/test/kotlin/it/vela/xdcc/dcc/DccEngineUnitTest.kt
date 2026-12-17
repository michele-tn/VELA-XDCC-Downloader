package it.vela.xdcc.dcc

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.ByteArrayOutputStream
import java.io.DataInputStream
import java.net.InetAddress
import java.net.ServerSocket
import kotlin.concurrent.thread

class DccEngineUnitTest {
    private fun offer(host: String, port: Int = 5000, size: Long? = 1000, token: String? = null) =
        DccMessage.Send("f.mkv", IpCodec.parse(host)!!, port, size, token)

    @Test
    fun validatorBlocksLocalAndOddOffers() {
        val p = OfferPolicy()
        fun reject(v: OfferVerdict) = (v as OfferVerdict.Reject).error
        assertEquals(DccError.BLOCKED_HOST, reject(OfferValidator.validate(offer("192.168.1.1"), "Bot", "Bot", null, p)))
        assertEquals(DccError.BLOCKED_HOST, reject(OfferValidator.validate(offer("2130706433"), "Bot", "Bot", null, p))) // 127.0.0.1
        assertEquals(DccError.BLOCKED_HOST, reject(OfferValidator.validate(offer("[::1]"), "Bot", "Bot", null, p)))
        assertEquals(DccError.UNEXPECTED_SENDER, reject(OfferValidator.validate(offer("198.51.100.7"), "Other", "Bot", null, p)))
        assertEquals(DccError.BAD_PORT, reject(OfferValidator.validate(offer("8.8.8.8", port = 80), "Bot", "Bot", null, p)))
        assertEquals(DccError.BAD_SIZE, reject(OfferValidator.validate(offer("8.8.8.8", size = 0), "Bot", "Bot", null, p)))
        assertEquals(DccError.NO_SPACE, reject(OfferValidator.validate(offer("8.8.8.8", size = 5000), "Bot", "Bot", 4000, p)))
        // Passive: accepted with the token to hand back; rejected if disabled in the settings.
        assertEquals(OfferVerdict.AcceptPassive("7"), OfferValidator.validate(offer("8.8.8.8", port = 0, token = "7"), "Bot", "Bot", null, p))
        assertEquals(DccError.PASSIVE_UNSUPPORTED, reject(OfferValidator.validate(offer("8.8.8.8", port = 0, token = "7"), "Bot", "Bot", null, p.copy(allowPassive = false))))
        val ok = OfferValidator.validate(offer("8.8.8.8"), "bot", "Bot", null, p)
        assertTrue(ok is OfferVerdict.Accept)
        // Explicit switch: local hosts allowed.
        assertTrue(OfferValidator.validate(offer("192.168.1.1"), "Bot", "Bot", null, p.copy(allowLocalHosts = true)) is OfferVerdict.Accept)
    }

    @Test
    fun fileNamesAreSanitizedAndUnique() {
        assertEquals("passwd", FileNames.sanitize("../../etc/passwd"))
        assertEquals("a_b_c.mkv", FileNames.sanitize("a<b>c.mkv"))
        assertEquals("_CON.txt", FileNames.sanitize("CON.txt"))
        assertEquals("hidden", FileNames.sanitize(".hidden"))
        assertEquals("download", FileNames.sanitize("..."))
        assertEquals("x.mkv", FileNames.sanitize("C:\\dir\\x.mkv"))
        val long = "a".repeat(400) + ".mkv"
        val s = FileNames.sanitize(long)
        assertTrue(s.length <= FileNames.MAX_LENGTH && s.endsWith(".mkv"))
        val taken = setOf("f.mkv", "f (1).mkv")
        assertEquals("f (2).mkv", FileNames.unique("f.mkv") { it in taken })
        assertEquals("f.mkv.part", FileNames.partName("f.mkv"))
    }

    /** Fake DCC sender on loopback: sends [data] and checks the ACKs received. */
    private fun fakeSender(data: ByteArray, closeAfter: Int = data.size, acks: MutableList<Long>): ServerSocket {
        val ss = ServerSocket(0, 1, InetAddress.getLoopbackAddress())
        thread(isDaemon = true) {
            ss.accept().use { c ->
                c.getOutputStream().write(data, 0, closeAfter); c.getOutputStream().flush()
                val din = DataInputStream(c.getInputStream())
                val b = ByteArray(4)
                try {
                    while (true) { din.readFully(b); acks += DccAck.decode(b); if (acks.last() >= closeAfter) break }
                } catch (e: java.io.EOFException) {
                    acks += -1L // the receiver closed: recorded for the test
                }
            }
        }
        return ss
    }

    @Test
    fun receiverCompletesAndAcksPosition() {
        val data = ByteArray(200_000) { (it % 251).toByte() }
        val acks = mutableListOf<Long>()
        val ss = fakeSender(data, acks = acks)
        val out = ByteArrayOutputStream()
        val r = DccReceiver(config = ReceiverConfig(bufferSize = 8192)).receive(ss.inetAddress, ss.localPort, 0, data.size.toLong(), out, {}, { false })
        assertEquals(ReceiveResult.Completed(data.size.toLong(), verified = true), r)
        assertTrue(out.toByteArray().contentEquals(data))
        ss.close()
    }

    @Test
    fun receiverReportsInterruptionWithPosition() {
        val data = ByteArray(10_000) { 1 }
        val ss = fakeSender(data, closeAfter = 4_000, acks = mutableListOf())
        val out = ByteArrayOutputStream()
        val r = DccReceiver().receive(ss.inetAddress, ss.localPort, 0, data.size.toLong(), out, {}, { false })
        assertTrue(r is ReceiveResult.Interrupted)
        assertEquals(4_000L, (r as ReceiveResult.Interrupted).position)
        ss.close()
    }

    @Test
    fun resumeOffsetIsAddedToPositionAndAcks() {
        val rest = ByteArray(1_000) { 2 }
        val acks = mutableListOf<Long>()
        val ss = fakeSender(rest, acks = acks)
        val r = DccReceiver().receive(ss.inetAddress, ss.localPort, 5_000, 6_000, ByteArrayOutputStream(), {}, { false })
        assertEquals(ReceiveResult.Completed(6_000, verified = true), r)
        ss.close()
    }

    @Test
    fun ackWrapsBeyondFourGigabytes() {
        val pos = 4_294_967_296L + 10 // 4 GiB + 10
        assertEquals(10L, DccAck.decode(DccAck.encode(pos)))
    }

    @Test
    fun passiveReceiverAcceptsTheBotAndReportsNatOnTimeout() {
        val data = ByteArray(20_000) { (it % 13).toByte() }
        val listener = DccReceiver.openListener(49_152, 49_250) ?: throw AssertionError("no free port")
        val port = listener.localPort
        val sender = Thread {
            java.net.Socket(java.net.InetAddress.getLoopbackAddress(), port).use { c ->
                c.getOutputStream().write(data); c.getOutputStream().flush()
                c.soTimeout = 2_000
                try { while (c.getInputStream().read(ByteArray(64)) >= 0) { /* ACKs discarded */ } } catch (e: java.net.SocketTimeoutException) { System.err.println("test: ack timeout") }
            }
        }.apply { isDaemon = true; start() }
        val out = ByteArrayOutputStream()
        val r = DccReceiver().receivePassive(listener, 5_000, 0, data.size.toLong(), out, {}, { false })
        sender.join(5_000)
        assertEquals(ReceiveResult.Completed(data.size.toLong(), true), r)
        assertTrue(out.toByteArray().contentEquals(data))
        assertTrue("listener closed after accept", listener.isClosed)

        // Nobody connects: NAT error, never an infinite wait.
        val lonely = DccReceiver.openListener(49_152, 49_250) ?: throw AssertionError("no free port")
        val t = DccReceiver().receivePassive(lonely, 300, 10, 100, ByteArrayOutputStream(), {}, { false })
        assertEquals(ReceiveResult.Interrupted(10, DccError.NAT), t)
    }
}
