package it.vela.xdcc.download

import it.vela.xdcc.dcc.DccAddressPolicy
import it.vela.xdcc.dcc.DccError
import it.vela.xdcc.dcc.DccMessage
import it.vela.xdcc.dcc.DccParser
import it.vela.xdcc.dcc.DccReceiver
import it.vela.xdcc.dcc.DownloadAction
import it.vela.xdcc.dcc.DownloadContext
import it.vela.xdcc.dcc.DownloadEvent
import it.vela.xdcc.dcc.DownloadState
import it.vela.xdcc.dcc.DownloadStateMachine
import it.vela.xdcc.dcc.FileNames
import it.vela.xdcc.dcc.IpCodec
import it.vela.xdcc.dcc.OfferPolicy
import it.vela.xdcc.dcc.OfferValidator
import it.vela.xdcc.dcc.OfferVerdict
import it.vela.xdcc.dcc.ReceiveResult
import it.vela.xdcc.dcc.ReceiverConfig
import it.vela.xdcc.irc.ConnState
import it.vela.xdcc.irc.Ctcp
import it.vela.xdcc.irc.Direction
import it.vela.xdcc.irc.IrcEvent
import it.vela.xdcc.irc.IrcMessage
import it.vela.xdcc.irc.XdccReply
import it.vela.xdcc.irc.XdccReplyClassifier
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asSharedFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import java.io.Closeable
import java.io.IOException
import java.net.InetAddress

/**
 * The only component that mutates download state (CONTRACTS §1). The UI and
 * repositories send commands ([enqueue], [pause], [resume], [cancel],
 * [retry]); the engine applies [DownloadStateMachine], records every
 * transition ([DownloadStore.log]), persists only on state changes and
 * publishes volatile progress in [progress].
 *
 * Enforced constraints: at most [EngineConfig.maxActive] active downloads, one per
 * bot, a minimum delay between requests to the same bot, and a single
 * active request per (network, bot, pack) (CONTRACTS §9).
 */
class DownloadEngine(
    private val scope: CoroutineScope,
    private val gateway: NetworkGateway,
    private val storage: PartStorage,
    private val store: DownloadStore,
    private val offerPolicy: () -> OfferPolicy,
    private val receiver: DccReceiver = DccReceiver(),
    config: EngineConfig = EngineConfig(),
    private val clock: () -> Long = System::currentTimeMillis,
    private val io: CoroutineDispatcher = Dispatchers.IO,
    /** Configuration read on every use (user settings); null = fixed [config]. */
    private val configProvider: (() -> EngineConfig)? = null,
) {
    private val baseConfig = config
    private val cfg: EngineConfig get() = configProvider?.invoke() ?: baseConfig
    private val mutex = Mutex()
    private val _records = MutableStateFlow<Map<Long, DownloadRecord>>(emptyMap())
    val records: StateFlow<Map<Long, DownloadRecord>> = _records.asStateFlow()
    private val _progress = MutableStateFlow<Map<Long, DownloadProgress>>(emptyMap())
    val progress: StateFlow<Map<Long, DownloadProgress>> = _progress.asStateFlow()
    private val _security = MutableSharedFlow<SecurityNotice>(extraBufferCapacity = 64)
    val security: SharedFlow<SecurityNotice> = _security.asSharedFlow()
    private val _unexpected = MutableStateFlow<List<UnexpectedOffer>>(emptyList())
    /** Unsolicited offers waiting for the user's decision. */
    val unexpectedOffers: StateFlow<List<UnexpectedOffer>> = _unexpected.asStateFlow()
    private val unexpectedRaw = HashMap<Long, DccMessage.Send>()
    private var unexpectedSeq = 0L

    /** false = network not allowed by the settings (e.g. "Wi-Fi only"): no transfer starts or continues. */
    @Volatile private var networkAllowed = true

    private class Runtime {
        var offer: DccMessage.Send? = null
        var address: InetAddress? = null
        var timer: Job? = null
        var work: Job? = null
        @Volatile var stopTransfer = false
        @Volatile var socket: Closeable? = null
        var deletePartOnCancel = false
        /** Passive DCC token to hand back to the bot. */
        var passiveToken: String? = null
    }

    private val runtime = HashMap<Long, Runtime>()
    private val watchers = HashMap<String, Job>()
    private val lastRequestAt = HashMap<String, Long>()

    private fun rt(id: Long) = runtime.getOrPut(id) { Runtime() }

    // ------------------------------------------------------------ commands

    /** Restore on process start (CONTRACTS §1 last row, §9). */
    suspend fun restore() {
        mutex.withLock {
            val all = store.loadAll()
            _records.value = all.associateBy { it.id }
            for (r in all.filter { !it.state.terminal }) fireLocked(r.id, DownloadEvent.PROCESS_RESTARTED, note = "restart")
        }
        pump()
    }

    /** Idempotent: an already active request for the same (network, bot, pack) returns the existing download. */
    suspend fun enqueue(request: DownloadRequest): Long {
        val id = mutex.withLock {
            _records.value.values.firstOrNull {
                !it.state.terminal && it.request.networkId == request.networkId &&
                    it.request.bot.equals(request.bot, ignoreCase = true) && it.request.pack == request.pack
            }?.let { return@withLock it.id }
            val now = clock()
            val draft = DownloadRecord(
                id = 0, request = request, state = DownloadState.QUEUED_LOCAL,
                fileName = request.listedName?.let(FileNames::sanitize), size = request.listedSize,
                offset = 0, queuePosition = null, errorCode = null, errorDetail = null, attempts = 0,
                createdAt = now, updatedAt = now,
            )
            val newId = store.create(draft)
            val rec = draft.copy(id = newId)
            _records.update { it + (newId to rec) }
            store.log(TransitionLog(newId, DownloadState.QUEUED_LOCAL, "ENQUEUE", DownloadState.QUEUED_LOCAL, now, null))
            newId
        }
        pump()
        return id
    }

    suspend fun pause(id: Long) = command(id, DownloadEvent.USER_PAUSE)
    suspend fun resume(id: Long) = command(id, DownloadEvent.USER_RESUME)
    /** Manual retry: the automatic attempt counter restarts from zero. */
    suspend fun retry(id: Long) {
        mutex.withLock {
            val r = _records.value[id] ?: return
            if (r.state != DownloadState.FAILED_RETRYABLE) return
            val reset = r.copy(attempts = 0)
            _records.update { it + (id to reset) }
            fireLocked(id, DownloadEvent.RETRY, note = "user")
        }
        pump()
    }

    suspend fun cancel(id: Long, deletePart: Boolean) {
        mutex.withLock { rt(id).deletePartOnCancel = deletePart }
        command(id, DownloadEvent.USER_CANCEL)
    }

    /** Removes a finished download (completed, failed, cancelled) from the list. */
    suspend fun remove(id: Long) {
        mutex.withLock {
            val r = _records.value[id] ?: return
            if (!r.state.terminal) return
            store.delete(id)
            _records.update { it - id }
            _progress.update { it - id }
            runtime.remove(id)
        }
    }

    /**
     * Whether the network is allowed or not ("Wi-Fi only" setting). If it is not,
     * running transfers are paused for network and no new download
     * starts; when the network is allowed again, those paused for network resume
     * (without consuming automatic attempts).
     */
    suspend fun setNetworkAllowed(allowed: Boolean) {
        val was = networkAllowed
        networkAllowed = allowed
        if (was == allowed) return
        if (!allowed) pauseTransfers("network not allowed") else resumeNetworkPaused()
    }

    /** The default network changed: transfers are closed cleanly and resume with RESUME. */
    suspend fun onNetworkChanged() {
        pauseTransfers("network changed")
        if (networkAllowed) resumeNetworkPaused()
    }

    private suspend fun pauseTransfers(note: String) {
        val ids = _records.value.values.filter { it.state == DownloadState.TRANSFERRING }.map { it.id }
        for (id in ids) fire(id, DownloadEvent.NETWORK_LOST, note = note)
    }

    private suspend fun resumeNetworkPaused() {
        val ids = _records.value.values.filter { it.state == DownloadState.PAUSED_NETWORK }.map { it.id }
        for (id in ids) fire(id, DownloadEvent.NETWORK_BACK, note = "network available")
        pump()
    }

    /**
     * The user accepts an unsolicited offer: it becomes a download (unknown
     * pack = 0) that still goes through security validation.
     */
    suspend fun acceptUnexpected(offerId: Long, serverName: String): Long? {
        val id = mutex.withLock {
            val info = _unexpected.value.firstOrNull { it.id == offerId } ?: return null
            val dcc = synchronized(unexpectedRaw) { unexpectedRaw.remove(offerId) } ?: return null
            _unexpected.update { l -> l.filterNot { it.id == offerId } }
            if (clock() > info.expiresAt) return null
            val now = clock()
            val draft = DownloadRecord(
                id = 0, request = DownloadRequest(info.networkId, serverName, null, info.nick, 0, dcc.filename, dcc.size),
                state = DownloadState.REQUEST_SENT, fileName = FileNames.sanitize(dcc.filename), size = dcc.size,
                offset = 0, queuePosition = null, errorCode = null, errorDetail = null, attempts = cfg.maxAttempts,
                createdAt = now, updatedAt = now,
            )
            val newId = store.create(draft)
            _records.update { it + (newId to draft.copy(id = newId)) }
            store.log(TransitionLog(newId, DownloadState.REQUEST_SENT, "USER_ACCEPTED_OFFER", DownloadState.REQUEST_SENT, now, info.nick))
            rt(newId).offer = dcc
            newId
        }
        fire(id, DownloadEvent.OFFER_RECEIVED, note = "accepted by the user")
        return id
    }

    fun rejectUnexpected(offerId: Long) {
        synchronized(unexpectedRaw) { unexpectedRaw.remove(offerId) }
        _unexpected.update { l -> l.filterNot { it.id == offerId } }
    }

    /** After a rejected resume: the user chooses to start over (the `.part` is deleted only now). */
    suspend fun restartFromZero(id: Long) {
        mutex.withLock {
            val r = _records.value[id] ?: return
            if (r.state != DownloadState.FAILED_RETRYABLE) return
            r.fileName?.let { storage.deletePart(id, it) }
            // Fresh start chosen by the user: the attempt counter restarts too (as in retry()).
            _records.update { it + (id to r.copy(attempts = 0, offset = 0)) }
            fireLocked(id, DownloadEvent.RETRY, mutate = { it.copy(offset = 0, errorCode = null, errorDetail = null) })
        }
        pump()
    }

    private suspend fun command(id: Long, e: DownloadEvent) {
        mutex.withLock { fireLocked(id, e, note = "user") }
        pump()
    }

    /** Event from outside the lock (async jobs, watcher, timers). */
    private suspend fun fire(id: Long, e: DownloadEvent, note: String? = null, mutate: (DownloadRecord) -> DownloadRecord = { it }) {
        mutex.withLock { fireLocked(id, e, note, mutate) }
        pump()
    }

    // ------------------------------------------------------------ core

    private data class Pending(val id: Long, val event: DownloadEvent, val note: String?, val mutate: (DownloadRecord) -> DownloadRecord)

    private suspend fun fireLocked(id: Long, e: DownloadEvent, note: String? = null, mutate: (DownloadRecord) -> DownloadRecord = { it }) {
        val queue = ArrayDeque<Pending>()
        queue += Pending(id, e, note, mutate)
        while (queue.isNotEmpty()) {
            val p = queue.removeFirst()
            val r = _records.value[p.id] ?: continue
            val ctx = DownloadContext(
                hasChannel = r.request.channel != null,
                hasPart = r.fileName?.let { storage.partLength(r.id, it) > 0 } ?: false,
                attempts = r.attempts,
                maxAttempts = cfg.maxAttempts,
            )
            val t = DownloadStateMachine.next(r.state, p.event, ctx)
            store.log(TransitionLog(r.id, r.state, p.event.name, t?.to, clock(), p.note ?: if (t == null) "ignored" else null))
            if (t == null) continue
            val runtimeState = rt(r.id)
            runtimeState.timer?.cancel()
            val updated = p.mutate(r).copy(state = t.to, updatedAt = clock())
            _records.update { it + (r.id to updated) }
            store.update(updated)
            if (t.to.terminal || t.to == DownloadState.PAUSED_USER || t.to == DownloadState.PAUSED_NETWORK) {
                _progress.update { it - r.id }
            }
            for (a in t.actions) execute(updated, a)?.let { queue += it }
        }
    }

    /** Runs an action; long jobs start in a coroutine and re-enter via [fire]. */
    private suspend fun execute(r: DownloadRecord, action: DownloadAction): Pending? {
        val id = r.id
        val run = rt(id)
        when (action) {
            DownloadAction.OPEN_CONNECTION -> run.work = scope.launch {
                val link = withTimeoutOrNull(cfg.connectTimeoutMs) { gateway.ensureConnected(r.request.networkId) }
                if (link == null) fire(id, DownloadEvent.NETWORK_ERROR, mutate = { it.copy(errorCode = "NET-CONNECT", errorDetail = r.request.serverName) })
                else {
                    ensureWatcher(link)
                    fire(id, DownloadEvent.REGISTERED, mutate = { it.copy(errorCode = null, errorDetail = null) })
                }
            }
            DownloadAction.SEND_JOIN -> run.work = scope.launch {
                val ok = joinChannel(r)
                if (ok == true) fire(id, DownloadEvent.JOIN_CONFIRMED)
                else if (ok == null) fire(id, DownloadEvent.NETWORK_ERROR, mutate = { it.copy(errorCode = "IRC-JOIN", errorDetail = r.request.channel) })
                // ok == false: channel error already reported by the watcher (471-475, 403).
            }
            DownloadAction.SEND_REQUEST -> run.work = scope.launch { sendRequest(id) }
            DownloadAction.WARN_QUEUE_POSITION_LOST -> {
                run.work = scope.launch { sendRequest(id) }
                return null
            }
            DownloadAction.VALIDATE_OFFER -> return validateOffer(r)
            DownloadAction.OPEN_TRANSFER -> startTransfer(r)
            DownloadAction.CLOSE_TRANSFER_KEEP_PART -> {
                run.stopTransfer = true
                runCatching { run.socket?.close() }.onFailure { store.log(TransitionLog(id, r.state, "CLOSE_SOCKET", null, clock(), it.javaClass.simpleName)) }
            }
            DownloadAction.SEND_RESUME -> return sendResume(r)
            DownloadAction.SCHEDULE_RETRY -> return scheduleRetry(r)
            DownloadAction.ASK_DELETE_PART -> if (run.deletePartOnCancel) {
                val name = r.fileName
                val transfer = run.work
                // A single writer per `.part`: it is deleted only after the transfer has closed.
                if (name != null) scope.launch(io) { transfer?.join(); storage.deletePart(id, name) }
            }
            // Publication already done and verified before TRANSFER_COMPLETE (CONTRACTS §9): nothing to do here.
            DownloadAction.VERIFY_AND_PUBLISH,
            DownloadAction.SAVE_QUEUE_POSITION,
            DownloadAction.REMOVE_FROM_QUEUE,
            DownloadAction.ASK_RESTART_OR_CANCEL,
            DownloadAction.NOTIFY_USER -> Unit
        }
        return null
    }

    // ------------------------------------------------------------ actions

    /** true = in the channel; false = channel error; null = timeout/network. */
    private suspend fun joinChannel(r: DownloadRecord): Boolean? {
        val channel = r.request.channel ?: return true
        val link = gateway.linkIfConnected(r.request.networkId) ?: return null
        if (link.joinedChannels.value.any { it.equals(channel, ignoreCase = true) }) return true
        link.send("JOIN $channel", origin = "download")
        val joined = withTimeoutOrNull(cfg.joinTimeoutMs) {
            link.joinedChannels.first { set -> set.any { it.equals(channel, ignoreCase = true) } }
        }
        if (joined != null) return true
        return if (_records.value[r.id]?.state == DownloadState.JOINING) null else false
    }

    private suspend fun sendRequest(id: Long) {
        val r = _records.value[id] ?: return
        val link = withTimeoutOrNull(cfg.connectTimeoutMs) { gateway.ensureConnected(r.request.networkId) }
        if (link == null) {
            fire(id, DownloadEvent.DISCONNECTED, mutate = { it.copy(errorCode = "NET-CONNECT") })
            return
        }
        ensureWatcher(link)
        if (r.request.pack <= 0) {
            // Unsolicited offer accepted by the user: there is no pack to request again.
            fire(id, DownloadEvent.INVALID_PACK_NOTICE, mutate = { it.copy(errorCode = "DCC-NOREPEAT", errorDetail = r.request.bot) })
            return
        }
        if (r.state == DownloadState.WAITING_RESUME && r.request.channel != null && joinChannel(r) != true) {
            fire(id, DownloadEvent.DISCONNECTED, mutate = { it.copy(errorCode = "IRC-JOIN") })
            return
        }
        // Per-bot anti-flood delay (CONTRACTS §1).
        val key = botKey(r.request)
        val wait = mutex.withLock {
            val last = lastRequestAt[key] ?: 0L
            val at = maxOf(clock(), last + cfg.sameBotDelayMs)
            lastRequestAt[key] = at
            at - clock()
        }
        if (wait > 0) delay(wait)
        try {
            link.send("PRIVMSG ${r.request.bot} :xdcc send #${r.request.pack}", origin = "download")
        } catch (e: IOException) {
            fire(id, DownloadEvent.DISCONNECTED, note = e.javaClass.simpleName, mutate = { it.copy(errorCode = "NET-CLOSED") })
            return
        }
        startTimer(id, cfg.offerTimeoutMs) { state ->
            when (state) {
                DownloadState.REQUEST_SENT -> fire(id, DownloadEvent.OFFER_TIMEOUT, mutate = { it.copy(errorCode = DccError.OFFER_TIMEOUT.code) })
                DownloadState.WAITING_RESUME -> fire(id, DownloadEvent.DISCONNECTED, mutate = { it.copy(errorCode = DccError.OFFER_TIMEOUT.code) })
                else -> Unit
            }
        }
    }

    private fun validateOffer(r: DownloadRecord): Pending {
        val run = rt(r.id)
        val offer = run.offer
        val verdict = when {
            offer == null -> OfferVerdict.Reject(DccError.BAD_SIZE, "no offer")
            !storage.destinationReady() -> OfferVerdict.Reject(DccError.NO_DESTINATION, "")
            else -> OfferValidator.validate(offer, r.request.bot, r.request.bot, storage.freeBytes(), offerPolicy())
        }
        val local = passiveCheck(r, verdict)
        if (local is OfferVerdict.Reject) {
            return Pending(r.id, DownloadEvent.VALIDATION_FAILED, local.detail) { it.copy(errorCode = local.error.code, errorDetail = local.detail) }
        }
        return when (verdict) {
            is OfferVerdict.Accept, is OfferVerdict.AcceptPassive -> {
                if (verdict is OfferVerdict.Accept) run.address = verdict.address
                if (verdict is OfferVerdict.AcceptPassive) run.passiveToken = verdict.token
                val o = offer!!
                Pending(r.id, DownloadEvent.VALIDATION_OK, null) {
                    it.copy(fileName = FileNames.sanitize(o.filename), size = o.size, offset = 0, errorCode = null, errorDetail = null, queuePosition = null)
                }
            }
            is OfferVerdict.Reject -> {
                if (verdict.error == DccError.BLOCKED_HOST || verdict.error == DccError.BAD_PORT) {
                    _security.tryEmit(
                        SecurityNotice(
                            r.request.networkId, "explain.security.dcc_blocked",
                            mapOf("bot" to r.request.bot, "detail" to verdict.detail), offer?.let { describe(it) } ?: "", clock(),
                        ),
                    )
                }
                Pending(r.id, DownloadEvent.VALIDATION_FAILED, verdict.detail) { it.copy(errorCode = verdict.error.code, errorDetail = verdict.detail) }
            }
        }
    }

    /**
     * Passive DCC: the address communicated to the bot is the local one of the
     * IRC connection. If it is not public (private network, CGNAT) the bot
     * could not reach it: a clear `DCC-NAT` error instead of a pointless
     * wait. IPv6 cannot be communicated in the integer format.
     */
    private fun passiveCheck(r: DownloadRecord, verdict: OfferVerdict): OfferVerdict? {
        if (verdict !is OfferVerdict.AcceptPassive) return null
        val addr = gateway.linkIfConnected(r.request.networkId)?.localAddress
            ?: return OfferVerdict.Reject(DccError.NAT, "unknown local address")
        if (addr !is java.net.Inet4Address) return OfferVerdict.Reject(DccError.PASSIVE_UNSUPPORTED, "IPv6 ${addr.hostAddress}")
        if (!DccAddressPolicy.isAllowed(addr, offerPolicy().allowLocalHosts)) {
            return OfferVerdict.Reject(DccError.NAT, "${addr.hostAddress} (${DccAddressPolicy.classify(addr)})")
        }
        rt(r.id).address = addr
        return null
    }

    private fun sendResume(r: DownloadRecord): Pending? {
        val run = rt(r.id)
        val offer = run.offer ?: return null
        // Even on resume the offer goes through security validation.
        val verdict = OfferValidator.validate(offer, r.request.bot, r.request.bot, null, offerPolicy())
        val failure = (verdict as? OfferVerdict.Reject) ?: passiveCheck(r, verdict) as? OfferVerdict.Reject
        if (failure != null) {
            return Pending(r.id, DownloadEvent.RESUME_REJECTED, failure.detail) { it.copy(errorCode = failure.error.code, errorDetail = failure.detail) }
        }
        when (verdict) {
            is OfferVerdict.Accept -> run.address = verdict.address
            is OfferVerdict.AcceptPassive -> run.passiveToken = verdict.token
            is OfferVerdict.Reject -> Unit
        }
        val name = FileNames.sanitize(offer.filename)
        val offset = storage.partLength(r.id, name)
        val quoted = if (offer.filename.contains(' ')) "\"${offer.filename}\"" else offer.filename
        val id = r.id
        scope.launch {
            val link = gateway.linkIfConnected(r.request.networkId)
            if (link == null) {
                fire(id, DownloadEvent.DISCONNECTED)
                return@launch
            }
            mutex.withLock {
                val cur = _records.value[id] ?: return@withLock
                val upd = cur.copy(fileName = name, size = offer.size, offset = offset)
                _records.update { it + (id to upd) }
                store.update(upd)
            }
            // In passive mode the RESUME carries port 0 and the offer token.
            val tokenPart = if (offer.passive) " ${offer.token}" else ""
            link.send("PRIVMSG ${r.request.bot} :" + Ctcp.encode("DCC", "RESUME $quoted ${offer.port} $offset$tokenPart"), origin = "download")
            startTimer(id, cfg.resumeTimeoutMs) { state ->
                if (state == DownloadState.WAITING_RESUME) {
                    fire(id, DownloadEvent.RESUME_REJECTED, mutate = { it.copy(errorCode = DccError.RESUME_REJECTED.code) })
                }
            }
        }
        return null
    }

    private fun startTransfer(r: DownloadRecord) {
        val run = rt(r.id)
        val address = run.address ?: return
        val offer = run.offer ?: return
        val name = r.fileName ?: FileNames.sanitize(offer.filename)
        val id = r.id
        run.stopTransfer = false
        val c = cfg
        val rcfg = ReceiverConfig(connectTimeoutMs = c.dccConnectTimeoutMs, inactivityTimeoutMs = c.inactivityTimeoutMs, sendAcks = c.sendAcks)
        run.work = scope.launch(io) {
            if (!networkAllowed) {
                fire(id, DownloadEvent.NETWORK_LOST, note = "network not allowed")
                return@launch
            }
            val start = r.offset
            // Passive: listening port communicated to the bot before waiting for its connection.
            val listener = if (offer.passive) {
                val l = DccReceiver.openListener(c.passivePortMin, c.passivePortMax)
                val link = gateway.linkIfConnected(r.request.networkId)
                val ip = (address as? java.net.Inet4Address)?.hostAddress?.let(IpCodec::dottedToUint32)
                if (l == null || link == null || ip == null) {
                    runCatching { l?.close() }.onFailure { store.log(TransitionLog(id, r.state, "CLOSE_LISTENER", null, clock(), it.javaClass.simpleName)) }
                    fire(id, DownloadEvent.NETWORK_LOST, mutate = { it.copy(errorCode = if (l == null) DccError.LISTEN.code else "NET-CLOSED") })
                    return@launch
                }
                val quoted = if (offer.filename.contains(' ')) "\"${offer.filename}\"" else offer.filename
                val sizePart = offer.size?.let { " $it" } ?: " 0"
                link.send("PRIVMSG ${r.request.bot} :" + Ctcp.encode("DCC", "SEND $quoted $ip ${l.localPort}$sizePart ${run.passiveToken}"), origin = "download")
                l
            } else {
                null
            }
            var lastEmit = 0L
            var lastPos = start
            val result = try {
                storage.openPart(id, name, start).use { out ->
                    val onProgress = { pos: Long ->
                            val now = clock()
                            if (now - lastEmit >= 500) {
                                val speed = if (lastEmit == 0L) 0 else (pos - lastPos) * 1000 / (now - lastEmit)
                                lastEmit = now; lastPos = pos
                                _progress.update { it + (id to DownloadProgress(pos, speed)) }
                            }
                    }
                    if (listener != null) {
                        receiver.receivePassive(listener, c.passiveAcceptTimeoutMs, start, offer.size, out, onProgress, { run.stopTransfer }, { run.socket = it }, rcfg)
                    } else {
                        receiver.receive(address, offer.port, start, offer.size, out, onProgress, { run.stopTransfer }, { run.socket = it }, rcfg)
                    }
                }
            } catch (e: IOException) {
                ReceiveResult.Interrupted(start, DccError.WRITE)
            }
            run.socket = null
            when (result) {
                is ReceiveResult.Completed -> {
                    val published = withContext(io) { storage.publish(id, name, offer.size) }
                    when (published) {
                        is PublishResult.Published -> fire(id, DownloadEvent.TRANSFER_COMPLETE, mutate = {
                            it.copy(offset = result.position, resultRef = published.ref, errorCode = if (result.verified) null else "DCC-UNVERIFIED", errorDetail = null)
                        })
                        is PublishResult.Failed -> fire(id, DownloadEvent.DISK_FULL, mutate = {
                            it.copy(offset = result.position, errorCode = published.code, errorDetail = published.detail)
                        })
                    }
                }
                is ReceiveResult.Interrupted -> {
                    val event = if (result.error == DccError.WRITE || result.error == DccError.NO_SPACE) DownloadEvent.DISK_FULL else DownloadEvent.NETWORK_LOST
                    fire(id, event, mutate = { it.copy(offset = result.position, errorCode = result.error.code) })
                }
                is ReceiveResult.Cancelled -> mutex.withLock {
                    val cur = _records.value[id] ?: return@withLock
                    val upd = cur.copy(offset = result.position)
                    _records.update { it + (id to upd) }
                    store.update(upd)
                }
            }
        }
    }

    private fun scheduleRetry(r: DownloadRecord): Pending? {
        val id = r.id
        if (r.attempts >= cfg.maxAttempts) {
            // Attempts exhausted: final error; when paused for network we stay paused and the user decides.
            return if (r.state == DownloadState.FAILED_RETRYABLE) Pending(id, DownloadEvent.RETRY, "attempts exhausted") { it } else null
        }
        val backoff = cfg.retryBaseMs shl r.attempts.coerceAtMost(6)
        val next = when (r.state) {
            DownloadState.FAILED_RETRYABLE -> DownloadEvent.RETRY
            DownloadState.PAUSED_NETWORK -> DownloadEvent.NETWORK_BACK
            else -> return null
        }
        startTimer(id, backoff) { state ->
            // With the network not allowed we keep waiting: resumption comes from setNetworkAllowed(true).
            if (state == r.state && networkAllowed) fire(id, next, note = "automatic retry", mutate = { it.copy(attempts = it.attempts + 1) })
        }
        return null
    }

    private fun startTimer(id: Long, ms: Long, onFire: suspend (DownloadState) -> Unit) {
        val run = rt(id)
        run.timer?.cancel()
        run.timer = scope.launch {
            delay(ms)
            // Expired: it is no longer a cancellable timer. Without this, fireLocked() would cancel
            // the coroutine running the transition and its actions would be lost
            // at the first suspension (verified on emulator: WAITING_RESUME without a request; D-034).
            val self = currentCoroutineContext()[Job]
            mutex.withLock { if (run.timer === self) run.timer = null }
            val state = _records.value[id]?.state ?: return@launch
            onFire(state)
        }
    }

    // ------------------------------------------------------------ scheduler

    private val activeStates = setOf(
        DownloadState.CONNECTING, DownloadState.JOINING, DownloadState.REQUEST_SENT, DownloadState.QUEUED_BOT,
        DownloadState.OFFER_RECEIVED, DownloadState.TRANSFERRING, DownloadState.WAITING_RESUME,
    )

    private fun botKey(r: DownloadRequest) = r.networkId + "|" + r.bot.lowercase()

    private suspend fun pump() {
        if (!networkAllowed) return
        mutex.withLock {
            val all = _records.value.values.sortedBy { it.createdAt }
            val active = all.filter { it.state in activeStates }.toMutableList()
            for (q in all.filter { it.state == DownloadState.QUEUED_LOCAL }) {
                if (active.size >= cfg.maxActive) break
                if (active.any { botKey(it.request) == botKey(q.request) }) continue
                fireLocked(q.id, DownloadEvent.SLOT_AVAILABLE)
                _records.value[q.id]?.let { active += it }
            }
        }
    }

    // ------------------------------------------------------------ eventi IRC

    private fun ensureWatcher(link: IrcLink): Unit = synchronized(watchers) {
        val existing = watchers[link.networkId]
        if (existing != null && existing.isActive) return
        watchers[link.networkId] = scope.launch(start = kotlinx.coroutines.CoroutineStart.UNDISPATCHED) {
            link.events.collect { ev ->
                when (ev) {
                    is IrcEvent.State -> if (ev.transition.to != ConnState.CONNECTED) onDisconnected(link.networkId)
                    is IrcEvent.Traffic -> if (ev.direction == Direction.IN) onIncoming(link, ev.message)
                }
            }
        }
    }

    private suspend fun onDisconnected(networkId: String) {
        val affected = setOf(DownloadState.JOINING, DownloadState.REQUEST_SENT, DownloadState.QUEUED_BOT, DownloadState.WAITING_RESUME)
        val ids = _records.value.values.filter { it.request.networkId == networkId && it.state in affected }.map { it.id }
        for (id in ids) fire(id, DownloadEvent.DISCONNECTED, note = "IRC connection lost")
    }

    private fun waitingFor(networkId: String, nick: String, states: Set<DownloadState>) =
        _records.value.values.firstOrNull { it.request.networkId == networkId && it.request.bot.equals(nick, ignoreCase = true) && it.state in states }

    private suspend fun onIncoming(link: IrcLink, m: IrcMessage) {
        val from = m.prefix?.nick ?: return
        val expecting = setOf(DownloadState.REQUEST_SENT, DownloadState.QUEUED_BOT, DownloadState.WAITING_RESUME)
        when (m.command) {
            "PRIVMSG", "NOTICE" -> {
                val text = m.params.getOrNull(1) ?: return
                val ctcp = Ctcp.parse(text)
                if (ctcp != null && ctcp.command.equals("DCC", ignoreCase = true)) {
                    onDcc(link, from, m, DccParser.parse("DCC " + ctcp.args), expecting)
                    return
                }
                if (m.command != "NOTICE") return
                val target = waitingFor(link.networkId, from, expecting) ?: return
                when (val reply = XdccReplyClassifier.classify(text)) {
                    is XdccReply.Queued -> fire(target.id, DownloadEvent.QUEUE_NOTICE, mutate = { it.copy(queuePosition = reply.position ?: it.queuePosition) })
                    XdccReply.AlreadyQueued -> fire(target.id, DownloadEvent.QUEUE_NOTICE)
                    XdccReply.InvalidPack -> fire(target.id, DownloadEvent.INVALID_PACK_NOTICE, mutate = { it.copy(errorCode = DccError.INVALID_PACK.code, errorDetail = text) })
                    XdccReply.Sending, null -> Unit
                }
            }
            "403", "471", "473", "474", "475" -> {
                val channel = m.params.getOrNull(1) ?: return
                val target = _records.value.values.firstOrNull {
                    it.request.networkId == link.networkId && it.state == DownloadState.JOINING && it.request.channel.equals(channel, ignoreCase = true)
                } ?: return
                fire(target.id, DownloadEvent.CHANNEL_ERROR, mutate = { it.copy(errorCode = "IRC-${m.command}", errorDetail = channel) })
            }
        }
    }

    private suspend fun onDcc(link: IrcLink, from: String, m: IrcMessage, dcc: DccMessage?, expecting: Set<DownloadState>) {
        when (dcc) {
            is DccMessage.Send -> {
                val target = waitingFor(link.networkId, from, expecting)
                if (target == null) {
                    // Unsolicited offer: never auto-accepted (CONTRACTS §15); the user decides.
                    _security.tryEmit(
                        SecurityNotice(link.networkId, "explain.security.dcc_unexpected", mapOf("nick" to from, "file" to dcc.filename), m.wireText(), clock()),
                    )
                    addUnexpected(link.networkId, from, dcc)
                    return
                }
                mutex.withLock { rt(target.id).offer = dcc }
                fire(target.id, DownloadEvent.OFFER_RECEIVED, note = describe(dcc))
            }
            is DccMessage.Accept -> {
                val target = waitingFor(link.networkId, from, setOf(DownloadState.WAITING_RESUME)) ?: return
                val offer = mutex.withLock { rt(target.id).offer }
                if (offer == null || offer.port != dcc.port) return
                fire(target.id, DownloadEvent.RESUME_ACCEPTED, mutate = { it.copy(offset = dcc.position, errorCode = null, errorDetail = null) })
            }
            else -> Unit
        }
    }

    private fun addUnexpected(networkId: String, nick: String, dcc: DccMessage.Send) {
        val now = clock()
        val offer = synchronized(unexpectedRaw) {
            val id = ++unexpectedSeq
            unexpectedRaw[id] = dcc
            UnexpectedOffer(id, networkId, nick, FileNames.sanitize(dcc.filename), dcc.size, dcc.passive, now, now + cfg.offerTimeoutMs)
        }
        // At most 20 waiting; expired ones disappear.
        _unexpected.update { l -> (l.filter { it.expiresAt > now } + offer).takeLast(MAX_UNEXPECTED) }
        scope.launch {
            delay(cfg.offerTimeoutMs)
            rejectUnexpected(offer.id)
        }
    }

    private fun describe(o: DccMessage.Send) = "DCC SEND ${o.filename} ${o.host.address} ${o.port} ${o.size ?: "?"}"

    private companion object {
        const val MAX_UNEXPECTED = 20
    }
}
