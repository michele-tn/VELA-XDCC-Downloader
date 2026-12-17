package it.vela.xdcc.globalindex

import android.database.SQLException
import it.vela.xdcc.data.AppSettings
import it.vela.xdcc.data.GlobalApplyException
import it.vela.xdcc.data.GlobalIndexStore
import it.vela.xdcc.data.IndexRepository
import it.vela.xdcc.data.SourceEntity
import it.vela.xdcc.data.SourceKind
import it.vela.xdcc.data.global.FeedChannel
import it.vela.xdcc.data.global.FeedNetwork
import it.vela.xdcc.data.global.FeedPack
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.asExecutor
import kotlinx.coroutines.delay
import kotlinx.coroutines.suspendCancellableCoroutine
import java.io.ByteArrayOutputStream
import java.io.IOException

/*
 * Shared pieces of the live search providers (PW Search Engine, xdcc.eu; D-051, D-052), port of
 * `windows/src/vela/services/live.py`. A provider sends at most one request per search, upserts
 * the valid results into its own GLOBAL_LIVE source and returns a [LiveResult]. Cancellation is
 * coroutine cancellation: the HTTP connection is closed at once and nothing is stored.
 */

/**
 * Outcome of one live search: [hits] valid records received and stored (0 is a valid answer:
 * nothing found); [error] `IDX-NET`, `IDX-AUTH`, `IDX-RATE`, `IDX-FORMAT` or `IDX-SYNC` (null if
 * it worked); [retryAfterS] with `IDX-RATE`, seconds before the provider accepts a new search;
 * [invalid] records discarded by the parser (diagnostics only, never results).
 */
data class LiveResult(val hits: Int, val error: String? = null, val retryAfterS: Int = 0, val invalid: Int = 0)

/** A live search service of the global mode (D-052). */
interface LiveProvider {
    /** Stable key (`pw`, `xdcceu`). */
    val key: String
    /** Name shown to the user (also the provenance label of its source). */
    val label: String
    /** Deadline of one search, enforced by the search controller and shown in the interface. */
    val timeoutMs: Long

    /** Sends the query; cancellation of the calling coroutine closes the request and stores nothing. */
    suspend fun search(query: String): LiveResult
}

/**
 * Live providers enabled by the settings (D-051, D-052), in a stable order: PW if its switch is
 * on, xdcc.eu only with its switch on **and** its separate consent (off = zero requests).
 */
fun enabledLiveProviders(s: AppSettings, pw: LiveProvider, xdccEu: LiveProvider): List<LiveProvider> = buildList {
    if (s.pwLive) add(pw)
    if (s.xdcceuEnabled) add(xdccEu)
}

/** One result of a live provider, already validated. */
data class LiveHit(
    val network: String,
    val host: String,
    val port: Int,
    val tls: Boolean,
    val channel: String,
    val bot: String,
    val pack: Int,
    val size: Long?,
    val name: String,
    val gets: Int? = null,
)

/** Body of an HTTP answer read up to a limit; [complete] false if shorter than its Content-Length. */
class LiveAnswer(val status: Int, val retryAfter: String?, val body: ByteArray, val complete: Boolean)

/** 401, or 403 without `Retry-After`: the service refuses this client. */
class LiveRefused : Exception()

/** 429, or 403 with `Retry-After`: the service asks to wait [seconds]. */
class LiveRateLimited(val seconds: Int) : Exception()

/** Network or HTTP failure (`IDX-NET`). */
class LiveFailure(message: String) : Exception(message)

object Live {
    const val MAX_COOLDOWN_S = 3600
    /** Pause after a 429/403 without `Retry-After`: the provider sends nothing until it ends. */
    const val DEFAULT_COOLDOWN_S = 60

    /** `Retry-After` in seconds (RFC 9110 §10.2.3: delay-seconds; an HTTP date counts as the default). */
    fun retryAfterSeconds(value: String?, default: Int = DEFAULT_COOLDOWN_S): Int {
        val v = value?.trim().orEmpty()
        if (v.isEmpty() || !v.all { it in '0'..'9' }) return default
        val n = v.trimStart('0').ifEmpty { "0" }
        val seconds = if (n.length > 9) MAX_COOLDOWN_S.toLong() else n.toLong()
        return seconds.coerceIn(1, MAX_COOLDOWN_S.toLong()).toInt()
    }

    /** Body of a usable answer; otherwise the typed exception (no automatic retry, D-052). */
    fun checkResponse(res: LiveAnswer, gate: RateGate): ByteArray {
        if (res.status == 429 || (res.status == 403 && res.retryAfter != null)) {
            val seconds = retryAfterSeconds(res.retryAfter)
            gate.startCooldown(seconds)
            throw LiveRateLimited(seconds)
        }
        if (res.status == 401 || res.status == 403) throw LiveRefused()
        if (res.status != 200 || !res.complete) throw LiveFailure("HTTP ${res.status}")
        return res.body
    }

    /**
     * GET of at most [maxBytes] on the IO threads. If the calling coroutine is cancelled the
     * connection is closed from here (its blocked connect/read fails at once) and the caller
     * resumes immediately with the cancellation; a late answer is discarded.
     */
    suspend fun fetch(http: GlobalHttp, url: String, headers: Map<String, String>, maxBytes: Int): LiveAnswer =
        suspendCancellableCoroutine { cont ->
            val abort = Abort()
            cont.invokeOnCancellation { abort.fire() }
            Dispatchers.IO.asExecutor().execute {
                // A cancelled continuation ignores the resume: only one of cancel/resume succeeds.
                cont.resumeWith(runCatching { blockingFetch(http, url, headers, maxBytes, abort) })
            }
        }

    private fun blockingFetch(http: GlobalHttp, url: String, headers: Map<String, String>, maxBytes: Int, abort: Abort): LiveAnswer {
        if (abort.fired) throw LiveFailure("cancelled")
        val resp = try {
            http.get(url, headers) { action -> abort.set(action) }
        } catch (e: IOException) {
            throw LiveFailure(e.javaClass.simpleName)
        }
        return resp.use { r ->
            val retry = r.header("Retry-After")
            val body = r.body ?: return@use LiveAnswer(r.status, retry, ByteArray(0), true)
            val out = ByteArrayOutputStream()
            val buf = ByteArray(16 * 1024)
            try {
                while (true) {
                    if (abort.fired) throw LiveFailure("cancelled")
                    val n = body.read(buf)
                    if (n < 0) break
                    out.write(buf, 0, n)
                    if (out.size() > maxBytes) throw LiveFailure("response over the limit")
                }
            } catch (e: IOException) {
                throw LiveFailure(e.javaClass.simpleName)
            }
            val declared = r.header("Content-Length")?.toLongOrNull()
            LiveAnswer(r.status, retry, out.toByteArray(), declared == null || out.size() >= declared)
        }
    }

    /** The GLOBAL_LIVE source of one provider, recognised by its URL (created on first use). */
    suspend fun sourceId(index: IndexRepository, label: String, url: String, now: Long): Long {
        index.allSources().firstOrNull { it.kind == SourceKind.GLOBAL_LIVE.name && it.url == url }?.let { return it.id }
        return index.addSource(SourceEntity(0, SourceKind.GLOBAL_LIVE.name, 0, label, "", "", url, label, true, now, null, null, null, 0))
    }

    /**
     * Networks/channels into the directory (by host: a user profile with the same host keeps its
     * own name, port and TLS; first port/TLS seen for a network wins) and results upserted into
     * the provider's source, in one transaction. Returns the stored records or the error result.
     */
    suspend fun storeHits(store: GlobalIndexStore, index: IndexRepository, sourceId: Long, hits: List<LiveHit>, invalid: Int = 0): LiveResult {
        val chans = LinkedHashMap<Pair<String, String>, Triple<Int, Boolean, LinkedHashSet<String>>>()
        for (h in hits) chans.getOrPut(h.network to h.host) { Triple(h.port, h.tls, LinkedHashSet()) }.third += h.channel
        val feed = chans.map { (k, v) -> FeedNetwork(k.first, k.second, v.first, v.second, v.third.map { FeedChannel(it, false) }) }
        val packs = hits.map { FeedPack(it.network, it.channel, it.bot, it.pack, it.name, it.size, it.gets, null) }
        return try {
            LiveResult(store.applyLive(sourceId, feed, packs), invalid = invalid)
        } catch (e: GlobalApplyException) {
            index.markFailure(sourceId, e.code)
            LiveResult(0, e.code)
        } catch (e: SQLException) {
            index.markFailure(sourceId, "IDX-SYNC")
            LiveResult(0, "IDX-SYNC")
        }
    }
}

/** Close action of an open connection, fired at most once (possibly before the connection exists). */
private class Abort {
    private var action: (() -> Unit)? = null
    @Volatile var fired = false
        private set

    @Synchronized fun set(a: () -> Unit) {
        if (fired) a() else action = a
    }

    @Synchronized fun fire() {
        if (fired) return
        fired = true
        action?.invoke()
    }
}

/**
 * Minimum interval between requests and service-imposed pauses (cooldown). Used under the
 * provider's lock; the clock is monotonic, in ms.
 */
class RateGate(
    private val minIntervalMs: Long,
    private val clock: () -> Long,
    private val sleep: suspend (Long) -> Unit = { delay(it) },
) {
    private var last: Long? = null
    private var cooldownUntil = 0L

    /** Seconds left of the pause (rounded up); 0 if none. */
    @Synchronized fun cooldownLeftS(): Int {
        val left = cooldownUntil - clock()
        return if (left <= 0) 0 else ((left + 999) / 1000).toInt()
    }

    @Synchronized fun startCooldown(seconds: Int) {
        cooldownUntil = clock() + seconds * 1000L
    }

    /** Suspends until the minimum interval has passed (cancellable: a cancelled wait sends nothing). */
    suspend fun waitTurn() {
        val wait = synchronized(this) { last?.let { minIntervalMs - (clock() - it) } ?: 0L }
        if (wait > 0) sleep(wait)
        synchronized(this) { last = clock() }
    }
}
