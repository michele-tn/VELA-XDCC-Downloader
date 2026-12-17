package it.vela.xdcc.globalindex

import android.database.SQLException
import it.vela.xdcc.data.GlobalIndexStore
import it.vela.xdcc.data.IndexRepository
import it.vela.xdcc.data.global.FeedChannel
import it.vela.xdcc.data.global.FeedNetwork
import kotlinx.coroutines.delay
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import java.util.Locale

/** One valid record of a PW Search Engine answer (D-051). */
data class PwHit(
    val network: String,
    val host: String,
    val channel: String,
    val bot: String,
    val pack: Int,
    val size: Long?,
    val name: String,
)

/** PW returns the common live result (D-052); the alias keeps older call sites readable. */
typealias PwResult = LiveResult

/**
 * Parsers of the PW Search Engine line format (D-051), identical to the Windows reference
 * (`windows/src/vela/services/pw_search.py`) and checked on the shared fixture
 * `fixtures/pw_search.json`.
 *
 * Interface observed in the service's own public mIRC addon (v1.0.20, read 2026-12-16), plain
 * text over HTTP on port 8282, one record per line, fields separated by `~`:
 * - `nets.php`  -> `network~irc host`
 * - `chans.php` -> `network~#channel`
 * - `find.php?q=word` -> `network~irc host~#channel~bot~pack~size~file name`
 *   (size in human form: `757M`, `5.8G`; the file name may contain `~`).
 */
object PwFormat {
    const val MIN_QUERY = 2
    const val MAX_FIELD = 512

    private const val LABEL = "[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
    private val HOST = Regex("^(?=.{1,253}$)$LABEL(?:\\.$LABEL)+$")
    private val NET = Regex("^[^\\s~]{1,64}$")
    private val SIZE = Regex("^(\\d+(?:[.,]\\d+)?)\\s*([KMGT]?)(?:i?B)?$", RegexOption.IGNORE_CASE)
    private val UNITS = mapOf("" to 1L, "K" to 1024L, "M" to 1024L * 1024, "G" to 1024L * 1024 * 1024, "T" to 1024L * 1024 * 1024 * 1024)

    /** Bytes of a human size with 1024 units (`757M`, `5.8G`, `1.5GiB`, `0,5G`); null if unreadable. */
    fun parseSize(text: String): Long? {
        val m = SIZE.matchEntire(text.trim()) ?: return null
        val value = m.groupValues[1].replace(',', '.').toDoubleOrNull() ?: return null
        val unit = UNITS[m.groupValues[2].uppercase(Locale.ROOT)] ?: return null
        return (value * unit).toLong()
    }

    /**
     * `q` value for the service: its longest plain word (first one on ties). The service matches
     * `q` as one literal substring, so several words would miss names like `The.Matrix`; the local
     * filter then applies every word, exclusion and prefix of the VELA query to the results.
     * null if no word has at least [MIN_QUERY] characters (nothing is sent).
     */
    fun queryParam(query: String): String? {
        val cleaned = query.replace('"', ' ').replace('*', ' ')
        val words = splitWhitespace(cleaned).filter { !it.startsWith("-") && it.codePointCount(0, it.length) >= MIN_QUERY }
        if (words.isEmpty()) return null
        var best = words[0]
        for (w in words) if (w.codePointCount(0, w.length) > best.codePointCount(0, best.length)) best = w
        return quotePlus(best)
    }

    /** Same output as Python's `urllib.parse.quote_plus` (UTF-8, unreserved `A-Za-z0-9_.-~`, space as `+`). */
    fun quotePlus(s: String): String {
        val sb = StringBuilder()
        for (b in s.toByteArray(Charsets.UTF_8)) {
            val c = b.toInt() and 0xFF
            when {
                c in 'A'.code..'Z'.code || c in 'a'.code..'z'.code || c in '0'.code..'9'.code || c.toChar() in "_.-~" -> sb.append(c.toChar())
                c == ' '.code -> sb.append('+')
                else -> sb.append('%').append(String.format(Locale.ROOT, "%02X", c))
            }
        }
        return sb.toString()
    }

    private fun splitWhitespace(s: String): List<String> {
        val out = ArrayList<String>()
        val cur = StringBuilder()
        for (ch in s) {
            if (ch.isWhitespace()) {
                if (cur.isNotEmpty()) out += cur.toString()
                cur.setLength(0)
            } else {
                cur.append(ch)
            }
        }
        if (cur.isNotEmpty()) out += cur.toString()
        return out
    }

    private fun lines(body: ByteArray): List<String> =
        String(body, Charsets.UTF_8).lines().filter { '~' in it }.map { it.trim() }

    fun validHost(host: String): Boolean = HOST.matches(host)

    private fun validChannel(chan: String): Boolean = (chan.startsWith("#") || chan.startsWith("&")) && ' ' !in chan

    /** Network name -> IRC host, in the order received (invalid lines ignored). */
    fun parseNets(body: ByteArray): Map<String, String> {
        val out = LinkedHashMap<String, String>()
        for (ln in lines(body)) {
            val i = ln.indexOf('~')
            val name = ln.substring(0, i).trim()
            val host = ln.substring(i + 1).trim()
            if (NET.matches(name) && validHost(host)) out[name] = host
        }
        return out
    }

    /** Network name (lowercase) -> channels in the order received. */
    fun parseChans(body: ByteArray): Map<String, List<String>> {
        val out = LinkedHashMap<String, MutableList<String>>()
        for (ln in lines(body)) {
            val i = ln.indexOf('~')
            val name = ln.substring(0, i).trim()
            val chan = ln.substring(i + 1).trim()
            if (NET.matches(name) && validChannel(chan) && chan.length <= 200) {
                out.getOrPut(name.lowercase(Locale.ROOT)) { mutableListOf() } += chan
            }
        }
        return out
    }

    /** Valid search records (at most 7 fields per line: the file name may contain `~`). */
    fun parseFind(body: ByteArray): List<PwHit> {
        val out = ArrayList<PwHit>()
        for (ln in lines(body)) {
            val f = ln.split("~", limit = 7)
            if (f.size < 7) continue
            val (net, host, chan, bot, pack) = f.take(5).map { it.trim() }
            val size = f[5].trim()
            val name = f[6].trim()
            if (!(NET.matches(net) && validHost(host) && validChannel(chan))) continue
            if (bot.isEmpty() || ' ' in bot || pack.isEmpty() || !pack.all { it in '0'..'9' } || name.isEmpty()) continue
            val number = pack.toIntOrNull() ?: continue
            if (number < 1) continue
            out += PwHit(net, host, chan.take(MAX_FIELD), bot.take(MAX_FIELD), number, parseSize(size), name.take(MAX_FIELD))
        }
        return out
    }
}

/**
 * Live search on PW Search Engine (D-051): the query typed in "Global index" mode is sent to the
 * service and the results are upserted into the local index (its own GLOBAL_LIVE source, packs
 * with `profile_id = -directory_network_id`), where filters, scopes and global downloads already work.
 *
 * The interface is not documented for third parties: the service can change it or refuse clients
 * at any time. Requests leave only on an explicit search (debounced by the caller, at least
 * [MIN_INTERVAL_MS] apart); there is no crawling. 429 (or 403 with `Retry-After`) pauses the
 * provider for the requested time and nothing is retried automatically (D-052). The networks it
 * lists accept only plain-text IRC on 6667 (checked on 2026-12-16: no valid TLS certificate), so
 * the directory networks VELA creates for them use that port; a user profile with the same host
 * keeps its own settings.
 */
class PwSearch(
    private val store: GlobalIndexStore,
    private val index: IndexRepository,
    private val http: GlobalHttp,
    /** true if the (resolved) host is allowed (local hosts blocked as for DCC, CONTRACTS §15). */
    private val hostAllowed: suspend (String) -> Boolean,
    private val now: () -> Long = System::currentTimeMillis,
    /** Monotonic clock in ms for the spacing between requests and the pauses. */
    clock: () -> Long = { System.nanoTime() / 1_000_000 },
    sleep: suspend (Long) -> Unit = { delay(it) },
) : LiveProvider {
    override val key = "pw"
    override val label = PUBLISHER
    override val timeoutMs = TIMEOUT_MS

    private val lock = Mutex()
    private val gate = RateGate(MIN_INTERVAL_MS, clock, sleep)
    private var directoryAt = 0L
    private var hosts: Map<String, String> = emptyMap()

    /** The index source holding PW results (created on first use, recognised by its URL). */
    suspend fun sourceId(): Long = Live.sourceId(index, PUBLISHER, HOMEPAGE, now())

    private suspend fun get(endpoint: String): ByteArray {
        gate.waitTurn()
        if (!hostAllowed(HOST)) throw LiveFailure("host not allowed")
        val headers = mapOf("User-Agent" to GlobalIndexSync.USER_AGENT, "Accept" to "text/plain")
        return Live.checkResponse(Live.fetch(http, BASE_URL + endpoint, headers, MAX_BYTES), gate)
    }

    /** Networks and channels of the service into the channel directory (at most once a day). */
    suspend fun refreshDirectory(force: Boolean = false): PwResult = lock.withLock { refreshDirectoryLocked(force) }

    private suspend fun refreshDirectoryLocked(force: Boolean): PwResult {
        if (!force && directoryAt != 0L && now() - directoryAt < DIRECTORY_MAX_AGE_MS) return PwResult(hosts.size)
        gate.cooldownLeftS().let { if (it > 0) return PwResult(0, "IDX-RATE", it) }
        val nets: Map<String, String>
        val chans: Map<String, List<String>>
        try {
            nets = PwFormat.parseNets(get("nets.php"))
            chans = PwFormat.parseChans(get("chans.php"))
        } catch (e: LiveRateLimited) {
            return PwResult(0, "IDX-RATE", e.seconds)
        } catch (e: LiveRefused) {
            return PwResult(0, "IDX-AUTH")
        } catch (e: LiveFailure) {
            return PwResult(0, "IDX-NET")
        }
        if (nets.isEmpty()) return PwResult(0, "IDX-FORMAT")
        val feed = nets.map { (n, h) -> FeedNetwork(n, h, IRC_PORT, IRC_TLS, chans[n.lowercase(Locale.ROOT)].orEmpty().map { FeedChannel(it, false) }) }
        try {
            store.applyFeed(feed)
        } catch (e: SQLException) {
            return PwResult(0, "IDX-SYNC")
        }
        hosts = nets
        directoryAt = now()
        return PwResult(nets.size)
    }

    /**
     * Sends the query; valid results are upserted into the PW source (one transaction).
     * Cancelling the calling coroutine closes the request and stores nothing.
     */
    override suspend fun search(query: String): PwResult {
        val q = PwFormat.queryParam(query) ?: return PwResult(0)
        return lock.withLock {
            gate.cooldownLeftS().let { if (it > 0) return@withLock PwResult(0, "IDX-RATE", it) }
            refreshDirectoryLocked(force = false)
            val sid = sourceId()
            // A pause requested while refreshing the directory applies to the search too: nothing is sent.
            gate.cooldownLeftS().let {
                if (it > 0) {
                    index.markFailure(sid, "IDX-RATE")
                    return@withLock PwResult(0, "IDX-RATE", it)
                }
            }
            val hits = try {
                PwFormat.parseFind(get("find.php?q=$q"))
            } catch (e: LiveRateLimited) {
                index.markFailure(sid, "IDX-RATE")
                return@withLock PwResult(0, "IDX-RATE", e.seconds)
            } catch (e: LiveRefused) {
                index.markFailure(sid, "IDX-AUTH")
                return@withLock PwResult(0, "IDX-AUTH")
            } catch (e: LiveFailure) {
                index.markFailure(sid, "IDX-NET")
                return@withLock PwResult(0, "IDX-NET")
            }
            val live = hits.map { LiveHit(it.network, it.host, IRC_PORT, IRC_TLS, it.channel, it.bot, it.pack, it.size, it.name) }
            Live.storeHits(store, index, sid, live)
        }
    }

    companion object {
        const val HOST = "www.pw-search-engine.wklm.it"
        const val BASE_URL = "http://$HOST:8282/PWSearch/"
        const val HOMEPAGE = "https://www.pw-search-engine.wklm.it/"
        const val PUBLISHER = "PW Search Engine"
        const val IRC_PORT = 6667
        const val IRC_TLS = false
        const val MIN_INTERVAL_MS = 1_000L
        /** Deadline of one live search, shown in the interface (D-052). */
        const val TIMEOUT_MS = 20_000L
        const val DIRECTORY_MAX_AGE_MS = 24L * 60 * 60 * 1000
        const val MAX_BYTES = 8 * 1024 * 1024
    }
}
