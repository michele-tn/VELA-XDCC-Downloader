package it.vela.xdcc.download

import it.vela.xdcc.dcc.DownloadState
import it.vela.xdcc.dcc.IpCodec
import it.vela.xdcc.dcc.OfferPolicy
import it.vela.xdcc.irc.ConnState
import it.vela.xdcc.irc.Ctcp
import it.vela.xdcc.irc.FakeIrcServer
import it.vela.xdcc.irc.IrcClient
import it.vela.xdcc.irc.IrcConfig
import it.vela.xdcc.irc.IrcMessage
import it.vela.xdcc.irc.ReconnectPolicy
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import kotlinx.coroutines.withTimeoutOrNull
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import java.io.FileOutputStream
import java.io.OutputStream
import java.io.RandomAccessFile
import java.net.InetAddress
import java.net.ServerSocket
import java.nio.file.Files
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.atomic.AtomicLong
import kotlin.concurrent.thread
import kotlin.random.Random

/**
 * CONTRACTS §5 flows with a fake IRC server and a fake DCC sender on
 * loopback (no real server): full flow, bot queue, nonexistent
 * pack, offer timeout, channel error, blocked offer,
 * unsolicited offer, resume after interruption, rejected resume,
 * recovery after the process is killed.
 */
class DownloadEngineIntegrationTest {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val dir: File = Files.createTempDirectory("vela-dl").toFile()

    @After
    fun tearDown() {
        scope.cancel()
        dir.deleteRecursively()
    }

    // ---------------------------------------------------------------- fakes

    class MemoryStore(initial: List<DownloadRecord> = emptyList()) : DownloadStore {
        val rows = java.util.concurrent.ConcurrentHashMap<Long, DownloadRecord>().apply { initial.forEach { put(it.id, it) } }
        val logs = CopyOnWriteArrayList<TransitionLog>()
        private val seq = AtomicLong(initial.maxOfOrNull { it.id } ?: 0)
        override suspend fun create(record: DownloadRecord): Long = seq.incrementAndGet().also { rows[it] = record.copy(id = it) }
        override suspend fun update(record: DownloadRecord) { rows[record.id] = record }
        override suspend fun loadAll() = rows.values.toList()
        override suspend fun log(entry: TransitionLog) { logs += entry }
        override suspend fun delete(id: Long) { rows.remove(id) }
    }

    inner class DirStorage(private val destReady: Boolean = true) : PartStorage {
        val published = File(dir, "pub").apply { mkdirs() }
        private fun part(id: Long, name: String) = File(dir, "$id-$name.part")
        override fun freeBytes(): Long? = null
        override fun partLength(downloadId: Long, fileName: String) = part(downloadId, fileName).length()
        override fun openPart(downloadId: Long, fileName: String, offset: Long): OutputStream {
            val f = part(downloadId, fileName)
            RandomAccessFile(f, "rw").use { it.setLength(offset) }
            return FileOutputStream(f, true)
        }
        override fun publish(downloadId: Long, fileName: String, expectedSize: Long?): PublishResult {
            val f = part(downloadId, fileName)
            if (expectedSize != null && f.length() != expectedSize) return PublishResult.Failed("DCC-MISMATCH", "${f.length()}")
            val dest = File(published, fileName)
            return if (f.renameTo(dest)) PublishResult.Published(dest.path) else PublishResult.Failed("FS-WRITE", fileName)
        }
        override fun deletePart(downloadId: Long, fileName: String) { part(downloadId, fileName).delete() }
        override fun destinationReady() = destReady
    }

    inner class OneNetworkGateway(port: Int) : NetworkGateway {
        val client = IrcClient(
            IrcConfig("net1", "127.0.0.1", port, false, "vela", "vela_", "vela", "VELA", versionReply = "VELA test", joinDelayMs = 10, watchdogTickMs = 50),
            scope, policy = ReconnectPolicy(50, 200, Random(3)),
        )
        val link = IrcClientLink("net1", client)
        @Volatile private var started = false
        override suspend fun ensureConnected(networkId: String): IrcLink? {
            if (!started) { started = true; client.start() }
            return withTimeoutOrNull(10_000) { client.state.first { it == ConnState.CONNECTED }; link }
        }
        override fun linkIfConnected(networkId: String) = if (client.state.value == ConnState.CONNECTED) link else null
    }

    /** DCC sender: serves [data] from [from] up to [until] and closes. */
    private fun dccSender(data: ByteArray, until: Int = data.size, onAccept: (Int) -> Int = { 0 }): ServerSocket {
        val ss = ServerSocket(0, 1, InetAddress.getLoopbackAddress())
        thread(isDaemon = true) {
            try {
                ss.accept().use { c ->
                    val start = onAccept(0)
                    c.getOutputStream().write(data, start, until - start); c.getOutputStream().flush()
                    drainAcks(c, closeEarly = until < data.size)
                }
            } catch (e: java.io.IOException) {
                System.err.println("dccSender: ${e.message}") // the receiver may close first
            }
        }
        return ss
    }

    /**
     * Like a real bot, it reads ACKs until the receiver closes: closing with
     * unread data would cause a TCP RST that may discard bytes not yet delivered.
     * With [closeEarly] it simulates an interruption: it closes after reading what has arrived.
     */
    private fun drainAcks(c: java.net.Socket, closeEarly: Boolean) {
        c.soTimeout = if (closeEarly) 300 else 5_000
        val buf = ByteArray(1024)
        try {
            while (c.getInputStream().read(buf) >= 0) {
                // ACKs discarded: only the orderly close matters.
            }
        } catch (e: java.net.SocketTimeoutException) {
            if (!closeEarly) System.err.println("dccSender: no close from the receiver")
        }
    }

    private val loopbackUint = IpCodec.dottedToUint32("127.0.0.1")!!
    private val policyLocal = OfferPolicy(allowLocalHosts = true)

    private fun request(pack: Int = 1, channel: String? = "#bots", bot: String = "Bot") =
        DownloadRequest("net1", "fake", channel, bot, pack, "file.bin", null)

    private fun engine(gw: NetworkGateway, store: DownloadStore, storage: PartStorage, policy: OfferPolicy = policyLocal, cfg: EngineConfig = fastConfig) =
        DownloadEngine(scope, gw, storage, store, { policy }, config = cfg)

    private val fastConfig = EngineConfig(connectTimeoutMs = 10_000, joinTimeoutMs = 2_000, offerTimeoutMs = 1_500, resumeTimeoutMs = 1_000, sameBotDelayMs = 50, retryBaseMs = 60_000)

    private suspend fun DownloadEngine.awaitState(id: Long, vararg states: DownloadState, ms: Long = 10_000): DownloadRecord =
        withTimeout(ms) { records.first { it[id]?.state in states }[id]!! }

    private fun offerLine(nick: String, port: Int, size: Int, name: String = "file.bin") =
        ":Bot!b@h PRIVMSG $nick :" + Ctcp.encode("DCC", "SEND $name $loopbackUint $port $size")

    // ---------------------------------------------------------------- tests

    @Test
    fun fullFlowJoinRequestOfferTransferPublish() = runBlocking {
        val data = ByteArray(300_000) { (it % 199).toByte() }
        val sender = dccSender(data)
        FakeIrcServer(bot = { nick, m, send ->
            if (m.params.getOrNull(1) == "xdcc send #1") send(offerLine(nick, sender.localPort, data.size))
        }).use { srv ->
            val store = MemoryStore()
            val storage = DirStorage()
            val e = engine(OneNetworkGateway(srv.port), store, storage)
            val id = e.enqueue(request())
            assertEquals("idempotent", id, e.enqueue(request()))
            val done = try {
                e.awaitState(id, DownloadState.COMPLETED, DownloadState.FAILED_FINAL)
            } catch (t: Throwable) {
                throw AssertionError("log: " + store.logs.joinToString("\n") + "\nrecord: " + e.records.value[id] + "\nserver: " + srv.received, t)
            }
            assertEquals(DownloadState.COMPLETED, done.state)
            assertTrue(File(storage.published, "file.bin").readBytes().contentEquals(data))
            assertEquals(null, done.errorCode)
            // Order: JOIN before the request (CONTRACTS §1).
            val join = srv.received.indexOfFirst { it == "JOIN #bots" }
            val req = srv.received.indexOfFirst { it == "PRIVMSG Bot :xdcc send #1" }
            assertTrue(join in 0 until req)
            val path = store.logs.filter { it.downloadId == id && it.to != null }.map { it.to!!.name }
            assertEquals(listOf("QUEUED_LOCAL", "CONNECTING", "JOINING", "REQUEST_SENT", "OFFER_RECEIVED", "TRANSFERRING", "COMPLETED"), path)
        }
        sender.close()
    }

    @Test
    fun botQueueThenOffer() = runBlocking {
        val data = ByteArray(5_000) { 3 }
        val sender = dccSender(data)
        FakeIrcServer(bot = { nick, m, send ->
            if (m.params.getOrNull(1) == "xdcc send #2") {
                send(":Bot!b@h NOTICE $nick :Added you to the main queue in position 2.")
                thread { Thread.sleep(400); send(offerLine(nick, sender.localPort, data.size)) }
            }
        }).use { srv ->
            val e = engine(OneNetworkGateway(srv.port), MemoryStore(), DirStorage())
            val id = e.enqueue(request(pack = 2))
            val q = e.awaitState(id, DownloadState.QUEUED_BOT)
            assertEquals(2, q.queuePosition)
            assertEquals(DownloadState.COMPLETED, e.awaitState(id, DownloadState.COMPLETED).state)
        }
        sender.close()
    }

    @Test
    fun invalidPackIsFinalWithoutRetry() = runBlocking {
        FakeIrcServer(bot = { nick, m, send ->
            if (m.command == "PRIVMSG") send(":Bot!b@h NOTICE $nick :Invalid Pack Number, Try Again")
        }).use { srv ->
            val e = engine(OneNetworkGateway(srv.port), MemoryStore(), DirStorage())
            val id = e.enqueue(request(pack = 99))
            val r = e.awaitState(id, DownloadState.FAILED_FINAL)
            assertEquals("XDCC-INVALID", r.errorCode)
            assertEquals(1, srv.received.count { it.startsWith("PRIVMSG Bot :xdcc send") })
        }
    }

    @Test
    fun offerTimeoutIsRetryable() = runBlocking {
        FakeIrcServer(bot = { _, _, _ -> }).use { srv ->
            val e = engine(OneNetworkGateway(srv.port), MemoryStore(), DirStorage())
            val id = e.enqueue(request(pack = 3))
            val r = e.awaitState(id, DownloadState.FAILED_RETRYABLE)
            assertEquals("DCC-NOOFFER", r.errorCode)
        }
    }

    /**
     * Regression (D-034, found on emulator): the retry timer that expires
     * runs the transition; the store suspends like Room. Before the
     * fix the timer cancelled itself inside fireLocked() and the
     * new request never started.
     */
    @Test
    fun retryTimerTransitionRunsItsActionsWithSuspendingStore() = runBlocking {
        FakeIrcServer(bot = { _, _, _ -> }).use { srv ->
            val store = object : DownloadStore by MemoryStore() {
                val inner = MemoryStore()
                override suspend fun create(record: DownloadRecord): Long { kotlinx.coroutines.yield(); return inner.create(record) }
                override suspend fun update(record: DownloadRecord) { kotlinx.coroutines.yield(); inner.update(record) }
                override suspend fun log(entry: TransitionLog) { kotlinx.coroutines.yield(); inner.log(entry) }
            }
            val e = engine(OneNetworkGateway(srv.port), store, DirStorage(), cfg = fastConfig.copy(offerTimeoutMs = 300, retryBaseMs = 100))
            val id = e.enqueue(request(pack = 3))
            val sent = withTimeoutOrNull(10_000) {
                while (srv.received.count { it == "PRIVMSG Bot :xdcc send #3" } < 2) kotlinx.coroutines.delay(50)
                true
            }
            assertNotNull("second request never sent; log: " + store.inner.logs.joinToString("\n") + "\nrecord: " + e.records.value[id], sent)
        }
    }

    @Test
    fun channelErrorIsFinal() = runBlocking {
        FakeIrcServer(channelErrors = mapOf("#closed" to "474")).use { srv ->
            val e = engine(OneNetworkGateway(srv.port), MemoryStore(), DirStorage())
            val id = e.enqueue(request(channel = "#closed"))
            val r = e.awaitState(id, DownloadState.FAILED_FINAL)
            assertEquals("IRC-474", r.errorCode)
            assertFalse(srv.received.any { it.startsWith("PRIVMSG Bot") })
        }
    }

    @Test
    fun loopbackOfferBlockedByDefaultAndReported() = runBlocking {
        FakeIrcServer(bot = { nick, m, send -> if (m.command == "PRIVMSG") send(offerLine(nick, 5000, 100)) }).use { srv ->
            val e = engine(OneNetworkGateway(srv.port), MemoryStore(), DirStorage(), policy = OfferPolicy())
            val notices = CopyOnWriteArrayList<SecurityNotice>()
            val job = scope.launchCollect(e, notices)
            val id = e.enqueue(request())
            val r = e.awaitState(id, DownloadState.FAILED_FINAL)
            assertEquals("DCC-BLOCKED", r.errorCode)
            withTimeout(2_000) { while (notices.isEmpty()) kotlinx.coroutines.delay(20) }
            assertEquals("explain.security.dcc_blocked", notices.first().templateId)
            job.cancel()
        }
    }

    private fun CoroutineScope.launchCollect(e: DownloadEngine, into: MutableList<SecurityNotice>) =
        launch(start = kotlinx.coroutines.CoroutineStart.UNDISPATCHED) { e.security.collect { into += it } }

    @Test
    fun unexpectedOfferIsNeverAccepted() = runBlocking {
        FakeIrcServer(bot = { nick, m, send ->
            if (m.command == "PRIVMSG") send(":Stranger!s@h PRIVMSG $nick :" + Ctcp.encode("DCC", "SEND evil.exe $loopbackUint 5000 100"))
        }).use { srv ->
            val e = engine(OneNetworkGateway(srv.port), MemoryStore(), DirStorage())
            val notices = CopyOnWriteArrayList<SecurityNotice>()
            val job = scope.launchCollect(e, notices)
            val id = e.enqueue(request())
            e.awaitState(id, DownloadState.FAILED_RETRYABLE) // the real bot never offered: timeout
            assertEquals("explain.security.dcc_unexpected", notices.first().templateId)
            job.cancel()
        }
    }

    @Test
    fun resumeAfterInterruptionContinuesFromPartOffset() = runBlocking {
        val data = ByteArray(40_000) { (it % 7).toByte() }
        val first = dccSender(data, until = 15_000)
        var second: ServerSocket? = null
        var resumeLine: String? = null
        FakeIrcServer(bot = { nick, m, send ->
            val text = m.params.getOrNull(1) ?: ""
            when {
                text == "xdcc send #4" && second == null -> send(offerLine(nick, first.localPort, data.size))
                text == "xdcc send #4" -> send(offerLine(nick, second!!.localPort, data.size))
                text.startsWith("\u0001DCC RESUME") -> {
                    resumeLine = text
                    val off = text.trim('\u0001').split(' ').last().toInt()
                    send(":Bot!b@h PRIVMSG $nick :" + Ctcp.encode("DCC", "ACCEPT file.bin ${second!!.localPort} $off"))
                }
            }
        }).use { srv ->
            val storage = DirStorage()
            val e = engine(OneNetworkGateway(srv.port), MemoryStore(), storage)
            val id = e.enqueue(request(pack = 4))
            val paused = e.awaitState(id, DownloadState.PAUSED_NETWORK)
            assertEquals(15_000L, paused.offset)
            val ss = ServerSocket(0, 1, InetAddress.getLoopbackAddress())
            second = ss
            thread(isDaemon = true) {
                ss.accept().use { c -> c.getOutputStream().write(data, 15_000, data.size - 15_000); c.getOutputStream().flush(); drainAcks(c, false) }
            }
            e.resume(id)
            val done = e.awaitState(id, DownloadState.COMPLETED, DownloadState.FAILED_RETRYABLE, DownloadState.FAILED_FINAL)
            assertEquals(DownloadState.COMPLETED, done.state)
            assertNotNull(resumeLine)
            assertTrue(resumeLine!!.endsWith(" 15000\u0001"))
            assertTrue(File(storage.published, "file.bin").readBytes().contentEquals(data))
        }
        first.close()
        second?.close()
        Unit
    }

    @Test
    fun resumeRejectedKeepsPartAndAsksUser() = runBlocking {
        val data = ByteArray(20_000) { 5 }
        val first = dccSender(data, until = 8_000)
        FakeIrcServer(bot = { nick, m, send ->
            if (m.params.getOrNull(1) == "xdcc send #5") send(offerLine(nick, first.localPort, data.size))
            // the bot does not answer the DCC RESUME: rejection by timeout (D-003/9)
        }).use { srv ->
            val storage = DirStorage()
            val e = engine(OneNetworkGateway(srv.port), MemoryStore(), storage)
            val id = e.enqueue(request(pack = 5))
            e.awaitState(id, DownloadState.PAUSED_NETWORK)
            e.resume(id)
            val r = e.awaitState(id, DownloadState.FAILED_RETRYABLE)
            assertEquals("DCC-RESUME", r.errorCode)
            assertEquals("the .part must never be silently truncated", 8_000L, storage.partLength(id, "file.bin"))
        }
        first.close()
    }

    @Test
    fun processKillRecoveryMovesTransferToPausedNetwork() = runBlocking {
        val now = System.currentTimeMillis()
        val rec = DownloadRecord(7, request(), DownloadState.TRANSFERRING, "file.bin", 100, 40, null, null, null, 0, now, now)
        val store = MemoryStore(listOf(rec, rec.copy(id = 8, state = DownloadState.JOINING, request = request(pack = 9))))
        val gw = object : NetworkGateway {
            override suspend fun ensureConnected(networkId: String): IrcLink? = null
            override fun linkIfConnected(networkId: String): IrcLink? = null
        }
        val e = DownloadEngine(scope, gw, DirStorage(), store, { policyLocal }, config = fastConfig.copy(maxActive = 0))
        e.restore()
        assertEquals(DownloadState.PAUSED_NETWORK, e.records.value[7]?.state)
        assertEquals(40L, e.records.value[7]?.offset)
        assertEquals(DownloadState.QUEUED_LOCAL, e.records.value[8]?.state)
    }

    @Test
    fun passiveDccOpensPortAndReceivesFromTheBot() = runBlocking {
        val data = ByteArray(50_000) { (it % 31).toByte() }
        FakeIrcServer(bot = { nick, m, send ->
            val text = m.params.getOrNull(1) ?: ""
            if (text == "xdcc send #6") send(":Bot!b@h PRIVMSG $nick :" + Ctcp.encode("DCC", "SEND file.bin $loopbackUint 0 ${data.size} tok42"))
            if (text.startsWith("\u0001DCC SEND")) {
                // The client communicates IP, port and token: the bot connects to it.
                val parts = text.trim('\u0001').split(' ')
                assertEquals("tok42", parts.last())
                val port = parts[4].toInt()
                thread(isDaemon = true) {
                    java.net.Socket(InetAddress.getLoopbackAddress(), port).use { c ->
                        c.getOutputStream().write(data); c.getOutputStream().flush(); drainAcks(c, false)
                    }
                }
            }
        }).use { srv ->
            val storage = DirStorage()
            val e = engine(OneNetworkGateway(srv.port), MemoryStore(), storage)
            val id = e.enqueue(request(pack = 6))
            val done = e.awaitState(id, DownloadState.COMPLETED, DownloadState.FAILED_FINAL, DownloadState.PAUSED_NETWORK)
            assertEquals(done.errorCode, DownloadState.COMPLETED, done.state)
            assertTrue(File(storage.published, "file.bin").readBytes().contentEquals(data))
        }
    }

    @Test
    fun passiveDccFromPrivateAddressFailsWithNatError() = runBlocking {
        FakeIrcServer(bot = { nick, m, send ->
            if (m.params.getOrNull(1) == "xdcc send #7") send(":Bot!b@h PRIVMSG $nick :" + Ctcp.encode("DCC", "SEND file.bin $loopbackUint 0 100 t1"))
        }).use { srv ->
            // Default policy: the local address (loopback) is not reachable from the Internet.
            val e = engine(OneNetworkGateway(srv.port), MemoryStore(), DirStorage(), policy = OfferPolicy())
            val id = e.enqueue(request(pack = 7))
            val r = e.awaitState(id, DownloadState.FAILED_FINAL)
            assertEquals("DCC-NAT", r.errorCode)
            assertFalse(srv.received.any { it.contains("\u0001DCC SEND") })
        }
    }

    @Test
    fun unexpectedOfferWaitsForUserAndCanBeAccepted() = runBlocking {
        val data = ByteArray(4_000) { 9 }
        val sender = dccSender(data)
        FakeIrcServer(bot = { nick, m, send ->
            if (m.params.getOrNull(1) == "hello") send(":Gift!g@h PRIVMSG $nick :" + Ctcp.encode("DCC", "SEND gift.bin $loopbackUint ${sender.localPort} ${data.size}"))
        }).use { srv ->
            val gw = OneNetworkGateway(srv.port)
            val storage = DirStorage()
            val e = engine(gw, MemoryStore(), storage)
            val link = gw.ensureConnected("net1")!!
            // The engine listens on the network only after the first download: activate it with any request.
            e.enqueue(request(pack = 50, bot = "Other", channel = null))
            withTimeout(5_000) { while (srv.received.none { it.startsWith("PRIVMSG Other") }) kotlinx.coroutines.delay(20) }
            link.send("PRIVMSG Gift :hello", "test")
            val offer = withTimeout(5_000) { e.unexpectedOffers.first { it.isNotEmpty() }.single() }
            assertEquals("Gift", offer.nick)
            assertTrue("never accepted on its own", e.records.value.values.none { it.request.bot == "Gift" })
            val id = e.acceptUnexpected(offer.id, "fake")!!
            assertEquals(DownloadState.COMPLETED, e.awaitState(id, DownloadState.COMPLETED, DownloadState.FAILED_FINAL).state)
            assertTrue(File(storage.published, "gift.bin").readBytes().contentEquals(data))
            assertTrue(e.unexpectedOffers.value.isEmpty())
            e.remove(id)
            assertTrue(e.records.value[id] == null)
        }
        sender.close()
    }

    @Test
    fun disallowedNetworkHoldsQueueUntilAllowed() = runBlocking {
        val data = ByteArray(3_000) { 1 }
        val sender = dccSender(data)
        FakeIrcServer(bot = { nick, m, send ->
            if (m.params.getOrNull(1) == "xdcc send #8") send(offerLine(nick, sender.localPort, data.size))
        }).use { srv ->
            val e = engine(OneNetworkGateway(srv.port), MemoryStore(), DirStorage())
            e.setNetworkAllowed(false)
            val id = e.enqueue(request(pack = 8))
            kotlinx.coroutines.delay(500)
            assertEquals(DownloadState.QUEUED_LOCAL, e.records.value[id]?.state)
            e.setNetworkAllowed(true)
            assertEquals(DownloadState.COMPLETED, e.awaitState(id, DownloadState.COMPLETED).state)
        }
        sender.close()
    }

    @Suppress("unused")
    private fun msg(line: String): IrcMessage = it.vela.xdcc.irc.IrcParser.parse(line)!!
}
