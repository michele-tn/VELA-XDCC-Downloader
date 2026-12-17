package it.vela.xdcc.globalindex

import it.vela.xdcc.data.GlobalIndexStore
import it.vela.xdcc.data.IndexRepository
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.delay
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import java.io.ByteArrayOutputStream
import java.util.Locale

/** Result of reading one xdcc.eu search page. */
data class XdccEuPage(
    val hits: List<LiveHit>,
    val rows: Int,
    val invalid: Int,
    /** false if the page has neither a result table nor a result count (error or changed page). */
    val recognised: Boolean,
)

/**
 * Reader of the xdcc.eu search page (D-052), identical to the Windows reference
 * (`windows/src/vela/services/xdcceu_search.py`) and checked on the shared fixture
 * `fixtures/xdcceu_search.json`.
 *
 * The page is HTML: a table whose rows have seven cells: network, channel (text plus a link
 * `irc://host[:port]/channel`), bot, slot `#N`, gets `Nx`, size (`1.8M`), file name (with
 * `<span>` highlights and HTML entities). Only that table is read, as text: the page's scripts,
 * images, styles, statistics scripts and advertising are never run or loaded.
 */
object XdccEuFormat {
    const val MAX_FIELD = 512
    /** Same rule as the global index format: more than 10% invalid records = unreadable answer. */
    const val MAX_INVALID_RATIO = 0.10
    /** Networks not in [KNOWN_NETWORKS]: VELA's secure default (TLS with certificate checks). */
    const val DEFAULT_PORT = 6697
    const val DEFAULT_TLS = true

    /**
     * IRC port/TLS of networks seen in results, keyed by host (lowercase). Checked with a real
     * connection on 2026-12-17 (same table as Windows): TLS only where port 6697 presented a valid
     * certificate; the others answer only in plain text on 6667.
     */
    val KNOWN_NETWORKS: Map<String, Pair<Int, Boolean>> = mapOf(
        "irc.rizon.net" to (6697 to true),
        "irc.abjects.net" to (6697 to true),
        "irc.abandoned-irc.net" to (6697 to true),
        "irc.coreirc.net" to (6697 to true),
        "irc.simosnap.org" to (6697 to true),
        "irc.xertion.org" to (6697 to true),
        "irc.irchighway.net" to (6667 to false),
        "irc.azzurra.org" to (6667 to false),
        "irc.globalirc.it" to (6667 to false),
        "irc.openjoke.biz" to (6667 to false),
        "us.undernet.org" to (6667 to false),
        "irc.quakenet.org" to (6667 to false),
        "irc.irc-files.org" to (6667 to false),
        "irc.arabaphenix.it" to (6667 to false),
        "eu.terrachat.cl" to (6667 to false),
        "irc.williamgattone.it" to (6667 to false),
        "irc.devilirc.net" to (6667 to false),
        "irc.italian-amici.org" to (6667 to false),
    )

    private val DOTALL_I = setOf(RegexOption.DOT_MATCHES_ALL, RegexOption.IGNORE_CASE)
    private val TBODY = Regex("<tbody[^>]*>(.*?)</tbody>", DOTALL_I)
    private val ROW = Regex("<tr[^>]*>(.*?)</tr>", DOTALL_I)
    private val CELL = Regex("<td[^>]*>(.*?)</td>", DOTALL_I)
    private val IRC_LINK = Regex("""href\s*=\s*["']irc://([^/"'\s:]+)(?::(\d{1,5}))?/([^"'\s]*)["']""", RegexOption.IGNORE_CASE)
    private val TAG = Regex("<[^>]+>")
    private val BR = Regex("<br\\s*/?>", RegexOption.IGNORE_CASE)
    private val NET = Regex("^[^\\s<>]{1,64}$")
    private val SLOT = Regex("^#?(\\d{1,7})$")
    private val GETS = Regex("^(\\d{1,9})x?$", RegexOption.IGNORE_CASE)
    private val RESULTS_MARK = Regex("""class\s*=\s*['"]rescount['"]|<table[^>]*id\s*=\s*['"]table['"]""", RegexOption.IGNORE_CASE)
    private val ENTITY = Regex("&(#[0-9]+;?|#[xX][0-9a-fA-F]+;?|[A-Za-z][A-Za-z0-9]{1,31};)")

    /**
     * Named HTML entities decoded (the common ones in file names); any other named entity stays
     * as written. Numeric references are always decoded (invalid code points as U+FFFD).
     */
    private val NAMED = mapOf(
        "amp" to "&", "lt" to "<", "gt" to ">", "quot" to "\"", "apos" to "'", "nbsp" to " ",
        "ndash" to "–", "mdash" to "—", "hellip" to "…", "laquo" to "«", "raquo" to "»",
        "lsquo" to "‘", "rsquo" to "’", "ldquo" to "“", "rdquo" to "”", "middot" to "·",
        "times" to "×", "copy" to "©", "reg" to "®", "trade" to "™", "euro" to "€",
    )

    /**
     * Value of `searchkey`: the whole query, URL-encoded (the service matches several words).
     * Quotes and prefix stars of VELA's syntax are dropped; `-word` exclusions are kept (the
     * service supports them). null if fewer than 2 characters remain (nothing is sent).
     */
    fun queryParam(query: String): String? {
        val text = splitWhitespace(query.replace('"', ' ').replace('*', ' ')).joinToString(" ")
        val significant = text.replace("-", "").replace(" ", "")
        if (significant.codePointCount(0, significant.length) < 2) return null
        return quote(text)
    }

    /** Same output as Python's `urllib.parse.quote(s, safe="")` (UTF-8, unreserved `A-Za-z0-9_.-~`). */
    fun quote(s: String): String {
        val sb = StringBuilder()
        for (b in s.toByteArray(Charsets.UTF_8)) {
            val c = b.toInt() and 0xFF
            if (c in 'A'.code..'Z'.code || c in 'a'.code..'z'.code || c in '0'.code..'9'.code || c.toChar() in "_.-~") sb.append(c.toChar())
            else sb.append('%').append(String.format(Locale.ROOT, "%02X", c))
        }
        return sb.toString()
    }

    /** IRC port and TLS of a network host (unknown hosts: 6697 with TLS). */
    fun networkPortTls(host: String): Pair<Int, Boolean> = KNOWN_NETWORKS[host.lowercase(Locale.ROOT)] ?: (DEFAULT_PORT to DEFAULT_TLS)

    fun parsePage(body: ByteArray): XdccEuPage {
        val page = String(body, Charsets.UTF_8)
        val tbody = TBODY.find(page) ?: return XdccEuPage(emptyList(), 0, 0, RESULTS_MARK.containsMatchIn(page))
        val hits = ArrayList<LiveHit>()
        var rows = 0
        var invalid = 0
        for (row in ROW.findAll(tbody.groupValues[1])) {
            rows++
            val hit = row(CELL.findAll(row.groupValues[1]).map { it.groupValues[1] }.toList())
            if (hit == null) invalid++ else hits += hit
        }
        return XdccEuPage(hits, rows, invalid, true)
    }

    private fun row(cells: List<String>): LiveHit? {
        if (cells.size < 7) return null
        val network = text(cells[0])
        val link = IRC_LINK.find(cells[1])
        if (!NET.matches(network) || link == null) return null
        val host = link.groupValues[1]
        if (!PwFormat.validHost(host)) return null
        val label = text(BR.split(cells[1], 2)[0])
        val channel = if (label.startsWith("#") || label.startsWith("&")) label else "#" + unquote(link.groupValues[3])
        if (channel.length < 2 || ' ' in channel) return null
        val bot = text(cells[2])
        val slot = SLOT.matchEntire(text(cells[3]))?.groupValues?.get(1)?.toInt()
        val name = text(cells[6])
        if (bot.isEmpty() || ' ' in bot || slot == null || slot < 1 || name.isEmpty()) return null
        val gets = GETS.matchEntire(text(cells[4]))?.groupValues?.get(1)?.toInt()
        val (knownPort, tls) = networkPortTls(host)
        // An explicit port in the link wins; TLS stays from the table.
        val port = link.groups[2]?.value?.toInt() ?: knownPort
        return LiveHit(
            network.take(MAX_FIELD), host.lowercase(Locale.ROOT), port, tls, channel.take(MAX_FIELD), bot.take(MAX_FIELD), slot,
            PwFormat.parseSize(text(cells[5])), name.take(MAX_FIELD), gets,
        )
    }

    /** Text of an HTML fragment: tags removed, entities decoded, whitespace collapsed. */
    fun text(fragment: String): String = splitWhitespace(unescape(TAG.replace(fragment, ""))).joinToString(" ")

    fun unescape(s: String): String {
        if ('&' !in s) return s
        return ENTITY.replace(s) { m ->
            val ref = m.groupValues[1]
            if (ref.startsWith("#")) {
                val digits = ref.trimEnd(';')
                val n = if (digits.length > 1 && (digits[1] == 'x' || digits[1] == 'X')) digits.substring(2).toLongOrNull(16) else digits.substring(1).toLongOrNull()
                if (n == null || n == 0L || n > 0x10FFFF || n in 0xD800L..0xDFFFL) "�" else String(Character.toChars(n.toInt()))
            } else {
                NAMED[ref.trimEnd(';')] ?: m.value
            }
        }
    }

    /** Same as Python's `urllib.parse.unquote` (percent-escapes as UTF-8, invalid bytes as U+FFFD; `+` unchanged). */
    fun unquote(s: String): String {
        if ('%' !in s) return s
        val out = StringBuilder()
        val bytes = ByteArrayOutputStream()
        var i = 0
        fun flush() {
            if (bytes.size() > 0) out.append(String(bytes.toByteArray(), Charsets.UTF_8))
            bytes.reset()
        }
        while (i < s.length) {
            val c = s[i]
            if (c == '%' && i + 2 < s.length && s[i + 1].isHexAscii() && s[i + 2].isHexAscii()) {
                bytes.write(s.substring(i + 1, i + 3).toInt(16))
                i += 3
            } else {
                flush()
                out.append(c)
                i++
            }
        }
        flush()
        return out.toString()
    }

    private fun Char.isHexAscii(): Boolean = this in '0'..'9' || this in 'a'..'f' || this in 'A'..'F'

    /** Same as Python's `str.split()` without arguments (Unicode whitespace, no empty parts). */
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
}

/**
 * Live search on xdcc.eu (D-052): off by default, enabled only with the user's separate consent.
 *
 * The service publishes no API and no terms of use (checked 2026-12-17); its only contact is a
 * web form. `GET https://www.xdcc.eu/search.php?searchkey=<query>` answers an HTML page read by
 * [XdccEuFormat]. Requests leave only on an explicit search, at least [MIN_INTERVAL_MS] apart,
 * with VELA's own User-Agent; 429 (or 403 with `Retry-After`) pauses the provider for the
 * requested time and nothing is retried automatically. Results go into their own GLOBAL_LIVE
 * source labelled "xdcc.eu" (provenance badge "via xdcc.eu").
 */
class XdccEuSearch(
    private val store: GlobalIndexStore,
    private val index: IndexRepository,
    private val http: GlobalHttp,
    /** true if the (resolved) host is allowed (local hosts blocked as for DCC, CONTRACTS §15). */
    private val hostAllowed: suspend (String) -> Boolean,
    private val now: () -> Long = System::currentTimeMillis,
    /** Monotonic clock in ms for the spacing between requests and the pauses. */
    clock: () -> Long = { System.nanoTime() / 1_000_000 },
    sleep: suspend (Long) -> Unit = { delay(it) },
    /** Search page (replaced in tests by a local fake server; the app always uses [SEARCH_URL]). */
    private val searchUrl: String = SEARCH_URL,
) : LiveProvider {
    override val key = "xdcceu"
    override val label = PUBLISHER
    override val timeoutMs = TIMEOUT_MS

    private val lock = Mutex()
    private val gate = RateGate(MIN_INTERVAL_MS, clock, sleep)
    private val host = java.net.URI(searchUrl).host ?: HOST

    /** The index source holding xdcc.eu results (created on first use, recognised by its URL). */
    suspend fun sourceId(): Long = Live.sourceId(index, PUBLISHER, HOMEPAGE, now())

    /**
     * Sends the query; valid results are upserted into the xdcc.eu source (one transaction).
     * Cancelling the calling coroutine closes the request and stores nothing.
     */
    override suspend fun search(query: String): LiveResult {
        val q = XdccEuFormat.queryParam(query) ?: return LiveResult(0)
        return lock.withLock {
            gate.cooldownLeftS().let { if (it > 0) return@withLock LiveResult(0, "IDX-RATE", it) }
            val sid = sourceId()
            gate.waitTurn()
            val body = try {
                if (!hostAllowed(host)) throw LiveFailure("host not allowed")
                val headers = mapOf("User-Agent" to GlobalIndexSync.USER_AGENT, "Accept" to "text/html")
                Live.checkResponse(Live.fetch(http, searchUrl + q, headers, MAX_BYTES), gate)
            } catch (e: LiveRateLimited) {
                index.markFailure(sid, "IDX-RATE")
                return@withLock LiveResult(0, "IDX-RATE", e.seconds)
            } catch (e: LiveRefused) {
                index.markFailure(sid, "IDX-AUTH")
                return@withLock LiveResult(0, "IDX-AUTH")
            } catch (e: LiveFailure) {
                index.markFailure(sid, "IDX-NET")
                return@withLock LiveResult(0, "IDX-NET")
            }
            val page = XdccEuFormat.parsePage(body)
            if (!page.recognised || (page.rows > 0 && page.invalid.toDouble() / page.rows > XdccEuFormat.MAX_INVALID_RATIO)) {
                index.markFailure(sid, "IDX-FORMAT")
                return@withLock LiveResult(0, "IDX-FORMAT", invalid = page.invalid)
            }
            currentCoroutineContext().ensureActive()
            Live.storeHits(store, index, sid, page.hits, page.invalid)
        }
    }

    companion object {
        const val HOST = "www.xdcc.eu"
        const val SEARCH_URL = "https://$HOST/search.php?searchkey="
        const val HOMEPAGE = "https://$HOST/"
        const val PUBLISHER = "xdcc.eu"
        const val MIN_INTERVAL_MS = 2_000L
        /** Deadline of one live search, shown in the interface (D-052). */
        const val TIMEOUT_MS = 20_000L
        const val MAX_BYTES = 4 * 1024 * 1024
    }
}
