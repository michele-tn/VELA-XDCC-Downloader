package it.vela.xdcc.irc

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.channels.BufferOverflow
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asSharedFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import java.io.IOException
import java.net.SocketTimeoutException
import java.net.UnknownHostException
import java.util.Base64
import javax.net.ssl.SSLException

data class ChannelSpec(val name: String, val key: String? = null)

data class SaslPlain(val account: String, val password: String)

/** Configuration of a connection. Credentials arrive already decrypted from the data layer and are never emitted in events. */
data class IrcConfig(
    val networkId: String,
    val host: String,
    val port: Int,
    val tls: Boolean,
    val nick: String,
    val altNick: String?,
    val username: String,
    val realname: String,
    val serverPassword: String? = null,
    val sasl: SaslPlain? = null,
    val performCommands: List<String> = emptyList(),
    val autoJoin: List<ChannelSpec> = emptyList(),
    val invisible: Boolean = true,
    val versionReply: String,
    val connectTimeoutMs: Int = 30_000,
    val idlePingMs: Long = 180_000,
    val pingTimeoutMs: Long = 60_000,
    val joinDelayMs: Long = 1_000,
    val watchdogTickMs: Long = 5_000,
    val reconnect: Boolean = true,
)

/** Typed event of the IRC engine: feeds the command panel, console and UI state. */
sealed interface IrcEvent {
    val networkId: String
    val atMs: Long

    data class State(
        override val networkId: String,
        override val atMs: Long,
        val transition: ConnTransition,
        val error: ErrorCode?,
    ) : IrcEvent

    /** [message] is already masked: no credential leaves the engine. */
    data class Traffic(
        override val networkId: String,
        override val atMs: Long,
        val direction: Direction,
        val message: IrcMessage,
        val explanation: Explanation,
        val origin: String?,
    ) : IrcEvent
}

/**
 * IRC client for one network: registration (PASS, CAP LS 302, SASL PLAIN,
 * NICK/USER), PING/PONG, nick fallback, reconnection with backoff, automatic
 * JOINs with anti-flood delay, minimal CTCP VERSION. Every outgoing
 * command produces a Traffic event **before** being written to the socket.
 */
class IrcClient(
    private val config: IrcConfig,
    private val scope: CoroutineScope,
    private val transportFactory: TransportFactory = SocketTransportFactory(),
    private val explainer: CommandExplainer = CommandExplainer(),
    private val clock: () -> Long = System::currentTimeMillis,
    policy: ReconnectPolicy = ReconnectPolicy(),
    private val limiter: SendRateLimiter = SendRateLimiter(clock),
) {
    private val _events = MutableSharedFlow<IrcEvent>(
        replay = 0,
        extraBufferCapacity = 2048,
        onBufferOverflow = BufferOverflow.DROP_OLDEST,
    )
    val events: SharedFlow<IrcEvent> = _events.asSharedFlow()

    private val _state = MutableStateFlow(ConnState.DISCONNECTED)
    val state: StateFlow<ConnState> = _state.asStateFlow()

    private val _nick = MutableStateFlow<String?>(null)
    val currentNick: StateFlow<String?> = _nick.asStateFlow()

    private val _channels = MutableStateFlow<Set<String>>(emptySet())
    val joinedChannels: StateFlow<Set<String>> = _channels.asStateFlow()

    private val sm = ConnectionStateMachine(policy)
    private val smLock = Any()
    private val writeMutex = Mutex()
    private var job: Job? = null

    @Volatile private var transport: IrcTransport? = null

    /** Local address of the current connection (passive DCC); null if not connected. */
    val localAddress: java.net.InetAddress? get() = transport?.localAddress
    @Volatile private var timedOut = false
    @Volatile private var lastRxMs = 0L
    @Volatile private var pingOutstanding = false
    private val versionRepliedAt = HashMap<String, Long>()
    private val listMutex = Mutex()
    @Volatile private var listAcc: ChannelListAccumulator? = null
    private val _listProgress = MutableStateFlow<Int?>(null)

    /** Channels received by the LIST in progress; null if no LIST is active. */
    val listProgress: StateFlow<Int?> = _listProgress.asStateFlow()

    fun start() {
        if (job?.isActive == true) return
        job = scope.launch(Dispatchers.IO) { runLoop() }
    }

    /** Clean exit: QUIT if connected, then close and state DISCONNECTED. */
    suspend fun stop(quitMessage: String = "") {
        if (_state.value == ConnState.CONNECTED || _state.value == ConnState.REGISTERING) {
            try {
                write(IrcMessage.of("QUIT", quitMessage), origin = null, bypassLimiter = true)
            } catch (_: IOException) {
                // The server may have already closed: we proceed with the local close anyway.
            }
        }
        transition(ConnEvent.UserStop, null)
        job?.cancel()
        transport?.close()
        transport = null
        _channels.value = emptySet()
    }

    /** Sends a command, honouring the anti-flood limiter. */
    suspend fun send(message: IrcMessage, origin: String? = null) {
        write(message, origin, bypassLimiter = false)
    }

    /** Sends a raw line typed by the user (console). */
    suspend fun sendRaw(line: String, origin: String? = null) {
        val msg = IrcParser.parse(line) ?: throw IllegalArgumentException("invalid IRC line")
        send(msg, origin)
    }

    // ------------------------------------------------------------------

    private fun transition(event: ConnEvent, error: ErrorCode?): ConnTransition {
        val t = synchronized(smLock) { sm.handle(event).also { _state.value = sm.state } }
        _events.tryEmit(IrcEvent.State(config.networkId, clock(), t, error))
        return t
    }

    private suspend fun write(message: IrcMessage, origin: String?, bypassLimiter: Boolean) {
        val t = transport ?: throw IOException("not connected")
        writeMutex.withLock {
            if (!bypassLimiter) {
                val wait = limiter.reserve()
                if (wait > 0) delay(wait)
            }
            emitTraffic(Direction.OUT, message, origin)
            withContext(Dispatchers.IO) { t.writeLine(message.toLine()) }
        }
    }

    private fun emitTraffic(direction: Direction, message: IrcMessage, origin: String?) {
        val explanation = explainer.explain(message, direction, _nick.value)
        _events.tryEmit(
            IrcEvent.Traffic(config.networkId, clock(), direction, Masker.mask(message), explanation, origin),
        )
    }

    private suspend fun runLoop() {
        transition(ConnEvent.Start, null)
        while (scope.isActive && job?.isActive != false) {
            val failure: ConnEvent.Failure = try {
                timedOut = false
                val t = withContext(Dispatchers.IO) {
                    transportFactory.open(config.host, config.port, config.tls, config.connectTimeoutMs)
                }
                transport = t
                transition(ConnEvent.SocketOpened, null)
                runSession(t)
            } catch (e: SSLException) {
                ConnEvent.Failure(ErrorCode.NET_TLS)
            } catch (e: UnknownHostException) {
                ConnEvent.Failure(ErrorCode.NET_DNS)
            } catch (e: SocketTimeoutException) {
                ConnEvent.Failure(ErrorCode.NET_TIMEOUT)
            } catch (e: IOException) {
                ConnEvent.Failure(if (timedOut) ErrorCode.NET_TIMEOUT else ErrorCode.NET_CONNECT)
            }
            transport?.close()
            transport = null
            _channels.value = emptySet()
            if (_state.value == ConnState.DISCONNECTED) return // stop() requested by the user
            val tr = transition(failure, failure.code)
            if (tr.to != ConnState.RECONNECT_WAIT) return
            if (!config.reconnect) {
                transition(ConnEvent.UserStop, null)
                return
            }
            delay(tr.retryInMs ?: 0)
            transition(ConnEvent.RetryTimerFired, null)
        }
    }

    /** Runs a session until its end; returns the reason for closing. */
    private suspend fun runSession(t: IrcTransport): ConnEvent.Failure = coroutineScope {
        val reg = Registration(NickFallback(config.nick, config.altNick))
        lastRxMs = clock()
        pingOutstanding = false
        val watchdog = launch { watchdog(t) }
        try {
            sendRegistration(reg)
            while (true) {
                val bytes = withContext(Dispatchers.IO) { t.readLine() }
                    ?: return@coroutineScope ConnEvent.Failure(if (timedOut) ErrorCode.NET_TIMEOUT else ErrorCode.NET_CLOSED)
                lastRxMs = clock()
                pingOutstanding = false
                val msg = IrcParser.parse(IrcParser.decode(bytes)) ?: continue
                val acc = listAcc
                if (acc != null && acc.onMessage(msg)) {
                    _listProgress.value = acc.size
                    // A LIST can bring tens of thousands of 322 lines: only the first ones reach the panel (500 entries)
                    // as an example, plus 321/323, so the rest of the history is not wiped.
                    if (msg.command != ChannelListAccumulator.RPL_LIST || acc.lines <= LIST_TRAFFIC_SAMPLE) emitTraffic(Direction.IN, msg, null)
                    continue
                }
                emitTraffic(Direction.IN, msg, null)
                handleIncoming(msg, reg, this)?.let { return@coroutineScope it }
            }
            @Suppress("UNREACHABLE_CODE")
            ConnEvent.Failure(ErrorCode.NET_CLOSED)
        } finally {
            watchdog.cancel()
        }
    }

    private suspend fun watchdog(t: IrcTransport) {
        while (true) {
            delay(config.watchdogTickMs)
            val idle = clock() - lastRxMs
            if (idle > config.idlePingMs + config.pingTimeoutMs) {
                timedOut = true
                t.close() // unblocks the blocking read → RECONNECT_WAIT
                return
            }
            if (idle > config.idlePingMs && !pingOutstanding && _state.value == ConnState.CONNECTED) {
                pingOutstanding = true
                try {
                    write(IrcMessage.of("PING", "vela-${clock()}"), origin = null, bypassLimiter = true)
                } catch (_: IOException) {
                    // Write failed: the read will receive the error and close the session.
                }
            }
        }
    }

    private class Registration(val nicks: NickFallback) {
        val capLs = ArrayList<String>()
        var saslActive = false
    }

    private suspend fun sendRegistration(reg: Registration) {
        config.serverPassword?.let { write(IrcMessage.of("PASS", it), null, bypassLimiter = true) }
        write(IrcMessage.of("CAP", "LS", "302"), null, bypassLimiter = true)
        write(IrcMessage.of("NICK", reg.nicks.current), null, bypassLimiter = true)
        write(IrcMessage.of("USER", config.username, "0", "*", config.realname), null, bypassLimiter = true)
    }

    private suspend fun handleIncoming(m: IrcMessage, reg: Registration, session: CoroutineScope): ConnEvent.Failure? {
        val p = m.params
        when (m.command) {
            "PING" -> write(IrcMessage.of("PONG", p.lastOrNull().orEmpty()), null, bypassLimiter = true)
            "CAP" -> handleCap(p, reg)
            "AUTHENTICATE" -> if (p.firstOrNull() == "+" && reg.saslActive) sendSaslPayload()
            "903" -> {
                reg.saslActive = false
                write(IrcMessage.of("CAP", "END"), null, bypassLimiter = true)
            }
            "904", "905" -> return ConnEvent.Failure(ErrorCode.IRC_SASL)
            "432", "433" -> if (_state.value == ConnState.REGISTERING) {
                val next = reg.nicks.next() ?: return ConnEvent.Failure(ErrorCode.IRC_NICK_EXHAUSTED)
                write(IrcMessage.of("NICK", next), null, bypassLimiter = true)
            }
            "001" -> {
                _nick.value = p.firstOrNull() ?: reg.nicks.current
                transition(ConnEvent.Registered, null)
                session.launch { afterRegistration() }
            }
            "465" -> return ConnEvent.Failure(ErrorCode.IRC_BANNED)
            "439" -> limiter.slowDown()
            "ERROR" -> return ConnEvent.Failure(ErrorCode.IRC_SERVER_ERROR)
            "JOIN" -> if (isSelf(m)) p.firstOrNull()?.let { ch -> _channels.value = _channels.value + ch }
            "PART" -> if (isSelf(m)) p.firstOrNull()?.let { ch -> _channels.value = _channels.value - ch }
            "KICK" -> if (p.getOrNull(1)?.equals(_nick.value, ignoreCase = true) == true) {
                _channels.value = _channels.value - p[0]
            }
            "NICK" -> if (isSelf(m)) _nick.value = p.firstOrNull()
            "PRIVMSG" -> handleCtcpRequest(m)
        }
        return null
    }

    private fun isSelf(m: IrcMessage): Boolean =
        m.prefix?.nick?.equals(_nick.value, ignoreCase = true) == true

    /** IRCv3 capability negotiation 3.2: `CAP * LS * :...` means more lines follow. */
    private suspend fun handleCap(p: List<String>, reg: Registration) {
        when (p.getOrNull(1)?.uppercase()) {
            "LS" -> {
                val more = p.size >= 4 && p[2] == "*"
                reg.capLs += p.last().split(' ').filter { it.isNotEmpty() }.map { it.substringBefore('=') }
                if (more) return
                val wanted = buildList {
                    if (config.sasl != null && "sasl" in reg.capLs) add("sasl")
                    if ("multi-prefix" in reg.capLs) add("multi-prefix")
                    if ("server-time" in reg.capLs) add("server-time")
                }
                if (wanted.isEmpty()) write(IrcMessage.of("CAP", "END"), null, bypassLimiter = true)
                else write(IrcMessage.of("CAP", "REQ", wanted.joinToString(" ")), null, bypassLimiter = true)
            }
            "ACK" -> {
                val acked = p.last().split(' ').map { it.trim().removePrefix("-") }
                if ("sasl" in acked && config.sasl != null) {
                    reg.saslActive = true
                    write(IrcMessage.of("AUTHENTICATE", "PLAIN"), null, bypassLimiter = true)
                } else write(IrcMessage.of("CAP", "END"), null, bypassLimiter = true)
            }
            "NAK" -> write(IrcMessage.of("CAP", "END"), null, bypassLimiter = true)
        }
    }

    /** SASL PLAIN (RFC 4616), base64 in 400-byte chunks as per IRCv3 sasl-3.1. */
    private suspend fun sendSaslPayload() {
        val s = config.sasl ?: return
        val raw = "${s.account}\u0000${s.account}\u0000${s.password}".toByteArray(Charsets.UTF_8)
        val b64 = Base64.getEncoder().encodeToString(raw)
        var i = 0
        while (i < b64.length) {
            val chunk = b64.substring(i, minOf(b64.length, i + 400))
            write(IrcMessage.of("AUTHENTICATE", chunk), null, bypassLimiter = true)
            i += 400
        }
        if (b64.length % 400 == 0) write(IrcMessage.of("AUTHENTICATE", "+"), null, bypassLimiter = true)
    }

    private suspend fun afterRegistration() {
        val nick = _nick.value ?: return
        if (config.invisible) send(IrcMessage.of("MODE", nick, "+i"))
        for (cmd in config.performCommands) {
            IrcParser.parse(cmd.removePrefix("/"))?.let { send(it, origin = "perform") }
        }
        for ((i, ch) in config.autoJoin.withIndex()) {
            if (i > 0) delay(config.joinDelayMs)
            val msg = if (ch.key.isNullOrEmpty()) IrcMessage.of("JOIN", ch.name) else IrcMessage.of("JOIN", ch.name, ch.key)
            send(msg, origin = "autojoin")
        }
    }

    /**
     * Channel list (RFC 2812 §3.2.6): sends `LIST` and collects 321/322/323.
     * A declared partial end (`complete = false`) after [idleTimeoutMs] without
     * lines, on disconnection or beyond [maxChannels]. Only one LIST at a
     * time per connection: null if one is already in progress.
     */
    suspend fun requestChannelList(
        idleTimeoutMs: Long = LIST_IDLE_TIMEOUT_MS,
        maxChannels: Int = ChannelListAccumulator.MAX_CHANNELS,
        pollMs: Long = 250,
    ): ChannelListResult? {
        if (!listMutex.tryLock()) return null
        try {
            if (_state.value != ConnState.CONNECTED) return ChannelListResult(emptyList(), complete = false)
            val acc = ChannelListAccumulator(maxChannels)
            listAcc = acc
            _listProgress.value = 0
            try {
                send(IrcMessage.of("LIST"), origin = "list")
            } catch (e: IOException) {
                return ChannelListResult(emptyList(), complete = false)
            }
            var lastLines = 0
            var lastAt = clock()
            while (!acc.done && acc.size < maxChannels) {
                if (_state.value != ConnState.CONNECTED) break
                val l = acc.lines
                if (l != lastLines) {
                    lastLines = l
                    lastAt = clock()
                } else if (clock() - lastAt > idleTimeoutMs) {
                    break
                }
                delay(pollMs)
            }
            return acc.result()
        } finally {
            listAcc = null
            _listProgress.value = null
            listMutex.unlock()
        }
    }

    /** Only CTCP VERSION gets a reply (minimal and honest); every other CTCP is ignored. */
    private suspend fun handleCtcpRequest(m: IrcMessage) {
        val from = m.prefix?.nick ?: return
        val ctcp = Ctcp.parse(m.params.getOrNull(1).orEmpty()) ?: return
        if (ctcp.command != "VERSION") return
        val now = clock()
        val last = versionRepliedAt[from.lowercase()]
        if (last != null && now - last < VERSION_REPLY_INTERVAL_MS) return
        versionRepliedAt[from.lowercase()] = now
        send(IrcMessage.of("NOTICE", from, Ctcp.encode("VERSION", config.versionReply)))
    }

    companion object {
        const val VERSION_REPLY_INTERVAL_MS = 60_000L
        /** M6_DESIGN §4: 60 s without lines → partial end. */
        const val LIST_IDLE_TIMEOUT_MS = 60_000L
        const val LIST_TRAFFIC_SAMPLE = 20
    }
}

/**
 * Token-bucket anti-flood limiter: [burst] immediate messages, then one
 * every [intervalMs]. After a 439 the interval doubles for 60 s.
 */
class SendRateLimiter(
    private val clock: () -> Long,
    private val burst: Int = 5,
    private val intervalMs: Long = 1_000,
) {
    private var tokens = burst.toDouble()
    private var lastRefill = clock()
    private var slowUntil = 0L

    @Synchronized
    fun reserve(): Long {
        val now = clock()
        val interval = if (now < slowUntil) intervalMs * 2 else intervalMs
        tokens = minOf(burst.toDouble(), tokens + (now - lastRefill).toDouble() / interval)
        lastRefill = now
        tokens -= 1.0
        return if (tokens >= 0) 0L else ((-tokens) * interval).toLong()
    }

    @Synchronized
    fun slowDown() {
        slowUntil = clock() + 60_000
    }
}
