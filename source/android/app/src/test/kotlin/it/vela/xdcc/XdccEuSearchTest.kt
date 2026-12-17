package it.vela.xdcc

import android.app.Application
import android.content.Context
import androidx.datastore.preferences.core.PreferenceDataStoreFactory
import androidx.room.Room
import androidx.test.core.app.ApplicationProvider
import it.vela.xdcc.data.AppSettings
import it.vela.xdcc.data.Corpus
import it.vela.xdcc.data.DirectoryRepository
import it.vela.xdcc.data.GlobalIndexStore
import it.vela.xdcc.data.IndexRepository
import it.vela.xdcc.data.SearchFilter
import it.vela.xdcc.data.SearchMode
import it.vela.xdcc.data.SearchScope
import it.vela.xdcc.data.SecretCipher
import it.vela.xdcc.data.ServerRepository
import it.vela.xdcc.data.SettingsRepository
import it.vela.xdcc.data.SourceKind
import it.vela.xdcc.data.VelaDatabase
import it.vela.xdcc.data.global.FeedChannel
import it.vela.xdcc.data.global.FeedNetwork
import it.vela.xdcc.data.global.FeedPack
import it.vela.xdcc.data.search.QueryParser
import it.vela.xdcc.globalindex.GlobalHttp
import it.vela.xdcc.globalindex.HttpResponse
import it.vela.xdcc.globalindex.Live
import it.vela.xdcc.globalindex.LiveHit
import it.vela.xdcc.globalindex.LiveProvider
import it.vela.xdcc.globalindex.LiveResult
import it.vela.xdcc.globalindex.PwSearch
import it.vela.xdcc.globalindex.RateGate
import it.vela.xdcc.globalindex.UrlConnectionHttp
import it.vela.xdcc.globalindex.XdccEuFormat
import it.vela.xdcc.globalindex.XdccEuSearch
import it.vela.xdcc.globalindex.enabledLiveProviders
import it.vela.xdcc.search.LiveStatus
import it.vela.xdcc.search.SearchController
import it.vela.xdcc.search.SearchUi
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.async
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.boolean
import kotlinx.serialization.json.int
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.long
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import java.io.File
import java.io.IOException
import java.net.InetAddress
import java.net.ServerSocket
import java.net.Socket
import java.nio.file.Files
import java.util.Collections
import java.util.concurrent.atomic.AtomicBoolean

private object NoXeSecrets : SecretCipher {
    override fun encrypt(plain: ByteArray): ByteArray = throw AssertionError("no secret expected")
    override fun decrypt(blob: ByteArray): ByteArray = throw AssertionError("no secret expected")
}

/** Fake HTTP of xdcc.eu: one fixed answer. No real service is contacted. */
private class FakeXeHttp(
    var status: Int = 200,
    var body: String = "",
    var headers: Map<String, String> = emptyMap(),
    private val fail: Boolean = false,
) : GlobalHttp {
    val urls: MutableList<String> = Collections.synchronizedList(mutableListOf())
    val sent: MutableList<Map<String, String>> = Collections.synchronizedList(mutableListOf())

    override fun get(url: String, headers: Map<String, String>): HttpResponse {
        urls += url
        sent += headers
        if (fail) throw IOException("offline")
        return HttpResponse(status, this.headers, if (status in 200..299) body.toByteArray().inputStream() else null) {}
    }
}

/** Fake live provider for the search controller: [delayMs] then [result] (or a crash with [boom]). */
private class FakeProvider(
    override val key: String,
    private val delayMs: Long = 0,
    private val result: LiveResult = LiveResult(0),
    override val timeoutMs: Long = 5_000,
    private val boom: Boolean = false,
) : LiveProvider {
    override val label = key.uppercase()
    val calls: MutableList<String> = Collections.synchronizedList(mutableListOf())
    @Volatile var cancelled = false

    override suspend fun search(query: String): LiveResult {
        calls += query
        try {
            delay(delayMs)
        } catch (e: CancellationException) {
            cancelled = true
            throw e
        }
        if (boom) throw IllegalStateException("provider bug")
        return result
    }
}

/**
 * Live search on xdcc.eu (D-052): parser on the shared fixture `xdcceu_search.json` (same records
 * as Python), ingestion, rate limits and pauses, cancellation (also of a real HTTP read against a
 * local server on 127.0.0.1), per-provider search states and the off-by-default rule. Mirrors
 * `windows/tests/services/test_xdcceu_search.py`. No real service is contacted.
 */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35], application = Application::class)
class XdccEuSearchTest {
    private val ctx: Context = ApplicationProvider.getApplicationContext()
    private val db = Room.inMemoryDatabaseBuilder(ctx, VelaDatabase::class.java).allowMainThreadQueries().build()
    private val directory = DirectoryRepository(db, ServerRepository(db.serverProfiles(), NoXeSecrets))
    private val store = GlobalIndexStore(db, directory)
    private val index = IndexRepository(db)
    private val doc = Json.parseToJsonElement(File(System.getProperty("vela.fixtures"), "xdcceu_search.json").readText()).jsonObject

    @After
    fun close() = db.close()

    private fun body(name: String) = doc[name]!!.jsonObject["body"]!!.jsonPrimitive.content
    private fun num(name: String, field: String) = doc[name]!!.jsonObject[field]!!.jsonPrimitive.int

    private fun client(http: GlobalHttp, clock: () -> Long = { 0L }, sleep: suspend (Long) -> Unit = {}, url: String = XdccEuSearch.SEARCH_URL, allowed: Boolean = true) =
        XdccEuSearch(store, index, http, hostAllowed = { allowed }, clock = clock, sleep = sleep, searchUrl = url)

    // ------------------------------------------------------------ parser (shared fixture)

    @Test
    fun parserReadsTheSharedFixture() {
        val page = XdccEuFormat.parsePage(body("ok").toByteArray())
        assertTrue(page.recognised)
        assertEquals(num("ok", "rows"), page.rows)
        assertEquals(num("ok", "invalid"), page.invalid)
        val want = doc["ok"]!!.jsonObject["expected"]!!.jsonArray.map { it.jsonObject }.map { o ->
            LiveHit(
                o["network"]!!.jsonPrimitive.content, o["host"]!!.jsonPrimitive.content, o["port"]!!.jsonPrimitive.int,
                o["tls"]!!.jsonPrimitive.boolean, o["channel"]!!.jsonPrimitive.content, o["bot"]!!.jsonPrimitive.content,
                o["pack"]!!.jsonPrimitive.int, o["size"]!!.let { if (it is JsonNull) null else it.jsonPrimitive.long },
                o["name"]!!.jsonPrimitive.content, o["gets"]!!.let { if (it is JsonNull) null else it.jsonPrimitive.int },
            )
        }
        assertEquals(10, want.size)
        assertEquals(want, page.hits)
    }

    @Test
    fun parserCases() {
        val bad = XdccEuFormat.parsePage(body("malformed").toByteArray())
        assertEquals(listOf(num("malformed", "rows"), num("malformed", "invalid"), num("malformed", "valid")), listOf(bad.rows, bad.invalid, bad.hits.size))
        val empty = XdccEuFormat.parsePage(body("empty").toByteArray())
        assertTrue(empty.recognised)
        assertEquals(0, empty.rows)
        assertEquals(emptyList<LiveHit>(), empty.hits)
        assertFalse(XdccEuFormat.parsePage(body("error_page").toByteArray()).recognised)
    }

    @Test
    fun queryParamMatchesTheFixture() {
        val cases = doc["query"]!!.jsonObject["cases"]!!.jsonArray
        assertEquals(6, cases.size)
        for (c in cases) {
            val (text, exp) = (c as JsonArray).let { it[0].jsonPrimitive.content to it[1] }
            assertEquals("query '$text'", if (exp is JsonNull) null else exp.jsonPrimitive.content, XdccEuFormat.queryParam(text))
        }
    }

    @Test
    fun retryAfterAndHtmlText() {
        assertEquals(120, Live.retryAfterSeconds("120"))
        assertEquals(3600, Live.retryAfterSeconds("999999"))
        assertEquals(3600, Live.retryAfterSeconds("99999999999999999999"))
        assertEquals(60, Live.retryAfterSeconds("Wed, 21 Oct 2026 07:28:00 GMT"))
        assertEquals(60, Live.retryAfterSeconds(null))
        assertEquals("Tom & Jerry – A", XdccEuFormat.text("Tom &amp; Jerry &#8211; <b>A</b>"))
        assertEquals("x�y &unknown; é", XdccEuFormat.text("x&#0;y &unknown; &#xE9;"))
        assertEquals("THE.SOURCE café a+b %zz", XdccEuFormat.unquote("THE.SOURCE caf%C3%A9 a+b %zz"))
    }

    // ------------------------------------------------------------ provider

    @Test
    fun searchIngestsInternationalResults() = runBlocking {
        val http = FakeXeHttp(body = body("ok"))
        val res = client(http).search("design pattern")
        assertEquals(LiveResult(10, invalid = 1), res)
        assertEquals(listOf(XdccEuSearch.SEARCH_URL + "design%20pattern"), http.urls.toList())
        assertTrue(http.sent[0]["User-Agent"].orEmpty().startsWith("VELA/"))
        val nets = db.directory().allNetworks().associateBy { it.name }
        assertEquals(Triple("irc.rizon.net", 6697, true), nets.getValue("Rizon").let { Triple(it.host, it.port, it.tls) })
        assertEquals(setOf("#moviegods"), db.directory().channelsOf(nets.getValue("Abjects").id).map { it.name }.toSet())
        val src = index.allSources().filter { it.kind == SourceKind.GLOBAL_LIVE.name }
        assertEquals(listOf(Triple("xdcc.eu", XdccEuSearch.HOMEPAGE, 10)), src.map { Triple(it.label, it.url, it.packCount) })
        val hits = index.search(SearchFilter(QueryParser.parse("design pattern"), corpus = Corpus.Global(SearchScope.GLOBALNET)), 50, 0)
        assertEquals(
            setOf(Triple("Rizon", "BK-Shelf", 1155), Triple("Rizon", "BK-Shelf", 1190), Triple("NetSample", "TS-APP|ID|P|49983", 85)),
            hits.map { Triple(it.row.network, it.row.bot, it.row.packNumber) }.toSet(),
        )
        assertEquals(emptyList<Any>(), index.search(SearchFilter(QueryParser.parse("design"), corpus = Corpus.Local), 50, 0))
    }

    @Test
    fun pwAndXdccEuKeepSeparateSources() = runBlocking {
        val pwId = PwSearch(store, index, FakeXeHttp(), hostAllowed = { true }).sourceId()
        val xeId = client(FakeXeHttp()).sourceId()
        assertTrue(pwId != xeId)
        assertEquals(xeId, client(FakeXeHttp()).sourceId())
    }

    @Test
    fun rateLimitPausesWithoutRetry() = runBlocking {
        var t = 1_000_000L
        val http = FakeXeHttp(status = 429, headers = mapOf("retry-after" to "30"))
        val c = client(http, clock = { t }, sleep = { t += it })
        assertEquals(LiveResult(0, "IDX-RATE", 30), c.search("design pattern"))
        t += 10_000
        val res = c.search("other words")
        assertEquals("IDX-RATE", res.error)
        assertEquals(20, res.retryAfterS)
        assertEquals(1, http.urls.size) // nothing sent during the pause
        t += 21_000
        http.status = 200
        http.body = body("empty")
        assertEquals(LiveResult(0), c.search("other words"))
        assertEquals(2, http.urls.size)
    }

    @Test
    fun errorsAreTypedAndKeepTheIndex() = runBlocking {
        val cases = listOf(
            FakeXeHttp(fail = true) to "IDX-NET",
            FakeXeHttp(status = 403) to "IDX-AUTH",
            FakeXeHttp(status = 401) to "IDX-AUTH",
            FakeXeHttp(status = 403, headers = mapOf("retry-after" to "5")) to "IDX-RATE",
            FakeXeHttp(status = 500) to "IDX-NET",
            FakeXeHttp(body = body("error_page")) to "IDX-FORMAT",
            FakeXeHttp(body = body("malformed")) to "IDX-FORMAT",
        )
        for ((http, code) in cases) {
            val res = client(http).search("design pattern")
            assertEquals(code, 0, res.hits)
            assertEquals(code, code, res.error)
            assertEquals(0, db.packs().total())
            assertEquals(code, index.allSources().single { it.kind == SourceKind.GLOBAL_LIVE.name }.lastError)
        }
    }

    @Test
    fun emptyAnswerIsNotAnErrorAndShortQuerySendsNothing() = runBlocking {
        assertEquals(LiveResult(0), client(FakeXeHttp(body = body("empty"))).search("nothing here"))
        val http = FakeXeHttp(body = body("ok"))
        assertEquals(LiveResult(0), client(http).search(" x "))
        assertEquals(emptyList<String>(), http.urls.toList())
    }

    @Test
    fun minimumIntervalBetweenRequests() = runBlocking {
        val sleeps = mutableListOf<Long>()
        val t = 5_000L // the clock does not advance: the second request must wait the whole interval
        val http = FakeXeHttp(body = body("empty"))
        val c = client(http, clock = { t }, sleep = { sleeps += it })
        c.search("first")
        c.search("second")
        assertEquals(listOf(XdccEuSearch.MIN_INTERVAL_MS), sleeps)
        assertEquals(2, http.urls.size)
    }

    @Test
    fun cancelDuringTheIntervalSendsNothing() = runBlocking {
        val http = FakeXeHttp(body = body("empty"))
        val c = XdccEuSearch(store, index, http, hostAllowed = { true }) // real clock and delay
        c.search("first")
        val started = System.nanoTime()
        val job = launch(Dispatchers.Default) { c.search("second") }
        delay(200)
        job.cancel()
        job.join()
        assertTrue(job.isCancelled)
        assertTrue((System.nanoTime() - started) / 1_000_000 < 1_000)
        assertEquals(1, http.urls.size)
    }

    @Test
    fun rateGateCooldown() {
        val gate = RateGate(0, clock = { 50_000L })
        gate.startCooldown(10)
        assertEquals(10, gate.cooldownLeftS())
    }

    // ------------------------------------------------------------ real HTTP client against a local fake server

    /** Minimal HTTP server on 127.0.0.1: one answer per connection; records the request lines. */
    private class LocalServer(private val mode: String, private val page: ByteArray) : AutoCloseable {
        val server = ServerSocket(0, 10, InetAddress.getLoopbackAddress())
        val requests: MutableList<String> = Collections.synchronizedList(mutableListOf())
        val clientGone = AtomicBoolean(false)
        private val thread = Thread {
            while (!server.isClosed) {
                val s: Socket = try {
                    server.accept()
                } catch (e: IOException) {
                    break
                }
                handle(s)
            }
        }.apply { isDaemon = true; start() }

        val base: String get() = "http://127.0.0.1:${server.localPort}/search.php?searchkey="

        private fun handle(s: Socket) {
            s.use { sock ->
                val reader = sock.getInputStream().bufferedReader(Charsets.ISO_8859_1)
                val lines = generateSequence { reader.readLine() }.takeWhile { it.isNotEmpty() }.toList()
                requests += lines.joinToString("\n")
                val out = sock.getOutputStream()
                if (mode == "429") {
                    out.write("HTTP/1.1 429 Too Many Requests\r\nRetry-After: 42\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".toByteArray())
                    out.flush()
                    return
                }
                // "slow": declares a long body and trickles it; cancellation must close the connection.
                out.write("HTTP/1.1 200 OK\r\nContent-Type: text/html; charset=utf-8\r\nContent-Length: ${page.size * 50}\r\nConnection: close\r\n\r\n".toByteArray())
                try {
                    repeat(200) {
                        out.write(page, 0, 200)
                        out.flush()
                        Thread.sleep(50)
                    }
                } catch (e: IOException) {
                    clientGone.set(true)
                }
            }
        }

        override fun close() {
            server.close()
            thread.join(2_000)
        }
    }

    @Test
    fun localServer429AndUserAgent() = runBlocking {
        LocalServer("429", body("ok").toByteArray()).use { srv ->
            val c = client(UrlConnectionHttp(), url = srv.base)
            assertEquals(LiveResult(0, "IDX-RATE", 42), c.search("design pattern"))
            assertEquals(1, srv.requests.size)
            assertTrue(srv.requests[0], srv.requests[0].startsWith("GET /search.php?searchkey=design%20pattern HTTP/1.1"))
            assertTrue(srv.requests[0], srv.requests[0].lines().any { it.startsWith("User-Agent: VELA/") })
        }
    }

    @Test
    fun localServerCancelClosesTheConnection() = runBlocking {
        LocalServer("slow", body("ok").toByteArray()).use { srv ->
            val c = client(UrlConnectionHttp(), url = srv.base)
            val search = async(Dispatchers.Default) { c.search("design pattern") }
            withTimeout(5_000) { while (srv.requests.isEmpty()) delay(20) }
            delay(300)
            val started = System.nanoTime()
            search.cancel()
            try {
                search.await()
                fail("the search should have been cancelled")
            } catch (e: CancellationException) {
                // expected: the caller resumes at once with the cancellation
            }
            assertTrue((System.nanoTime() - started) / 1_000_000 < 1_000)
            // The connection was really closed: the server's writes fail well before the 10 s trickle ends.
            withTimeout(5_000) { while (!srv.clientGone.get()) delay(20) }
            assertEquals(0, db.packs().total())
        }
    }

    @Test
    fun localHostRefusedByPolicySendsNothing() = runBlocking {
        LocalServer("429", ByteArray(0)).use { srv ->
            val res = client(UrlConnectionHttp(), url = srv.base, allowed = false).search("design pattern")
            assertEquals("IDX-NET", res.error)
            assertEquals(emptyList<String>(), srv.requests.toList())
        }
    }

    // ------------------------------------------------------------ search states with fake providers (D-052)

    private fun snap(ui: SearchUi) = ui.providers.map { "${it.key}:${it.status}:${it.hits}:${it.error}" }

    private fun <T> withController(providers: () -> List<LiveProvider>, body: suspend (SearchController, MutableList<List<String>>) -> T): T = runBlocking {
        val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
        try {
            val settings = MutableStateFlow(AppSettings(searchMode = SearchMode.GLOBAL_INDEX, searchScope = SearchScope.GLOBALNET))
            val c = SearchController(scope, index, settings, index.observeTotal(), providers)
            val seen = Collections.synchronizedList(mutableListOf<List<String>>())
            scope.launch { c.ui.collect { ui -> val s = snap(ui); if (seen.lastOrNull() != s) seen += s } }
            delay(300)
            body(c, seen)
        } finally {
            scope.cancel()
        }
    }

    private suspend fun until(c: SearchController, timeoutMs: Long = 8_000, cond: (SearchUi) -> Boolean): SearchUi = withTimeout(timeoutMs) { c.ui.first(cond) }

    @Test
    fun statesAreProgressiveAndPartial() {
        val fast = FakeProvider("pw", 50, LiveResult(3))
        val slow = FakeProvider("xdcceu", 800, LiveResult(0, "IDX-NET"))
        withController({ listOf(fast, slow) }) { c, seen ->
            c.query.value = "design pattern"
            until(c, 100) { it.loading } // immediate feedback, before the pause in typing ends
            delay(400)
            val first = c.ui.value // local results shown, both providers waiting for the live pause
            assertEquals(listOf(LiveStatus.WAITING, LiveStatus.WAITING), first.providers.map { it.status })
            assertTrue(first.liveRunning)
            val ui = until(c) { it.providers.isNotEmpty() && !it.liveRunning }
            assertTrue(seen.toString(), listOf("pw:DONE:3:null", "xdcceu:RUNNING:0:null") in seen) // partial result shown first
            assertEquals("IDX-NET", ui.liveError)
            assertTrue(ui.queried)
            assertEquals(listOf("pw:DONE:3:null", "xdcceu:ERROR:0:IDX-NET"), snap(ui))
        }
    }

    @Test
    fun cancelStopsProvidersAndKeepsResults() {
        val slow = FakeProvider("xdcceu", 10_000)
        withController({ listOf(slow) }) { c, _ ->
            c.query.value = "design pattern"
            until(c) { it.providers.firstOrNull()?.status == LiveStatus.RUNNING }
            val started = System.nanoTime()
            c.cancelLive()
            until(c, 1_000) { it.providers.first().status == LiveStatus.CANCELLED }
            assertTrue((System.nanoTime() - started) / 1_000_000 < 500)
            delay(100)
            assertTrue(slow.cancelled) // the provider saw the cancellation: no request left running
            assertTrue(c.ui.value.queried)
            c.refresh() // a cancelled provider is not cached: the same text runs again
            withTimeout(5_000) { while (slow.calls.size < 2) delay(20) }
            assertEquals(listOf("design pattern", "design pattern"), slow.calls.toList())
        }
    }

    @Test
    fun timeoutAndBrokenProviderAreReported() {
        val stuck = FakeProvider("pw", 10_000, timeoutMs = 300)
        val broken = FakeProvider("xdcceu", boom = true)
        withController({ listOf(stuck, broken) }) { c, _ ->
            c.query.value = "design pattern"
            val ui = until(c) { it.providers.isNotEmpty() && !it.liveRunning }
            assertEquals(listOf("pw:ERROR:0:IDX-TIMEOUT", "xdcceu:ERROR:0:IDX-SYNC"), snap(ui))
            assertTrue(stuck.cancelled)
            // A timeout is not cached: a refresh asks again.
            c.refresh()
            withTimeout(5_000) { while (stuck.calls.size < 2) delay(20) }
        }
    }

    @Test
    fun newTextReplacesTheRunningSearch() {
        val p = FakeProvider("pw", 600, LiveResult(1))
        withController({ listOf(p) }) { c, _ ->
            c.query.value = "design"
            until(c) { it.providers.firstOrNull()?.status == LiveStatus.RUNNING }
            c.query.value = "design pattern"
            until(c) { it.providers.firstOrNull()?.status == LiveStatus.DONE }
            assertEquals(listOf("design", "design pattern"), p.calls.toList())
            assertTrue(p.cancelled)
        }
    }

    // ------------------------------------------------------------ honest empty state (D-054)

    @Test
    fun narrowedScopeWithNoResultsCountsTheWholeGlobalCorpus() = runBlocking {
        // Network "Empty" has a channel but no packs; "Rizon" has the matching record.
        val sid = client(FakeXeHttp()).sourceId()
        store.applyLive(
            sid,
            listOf(
                FeedNetwork("Rizon", "irc.rizon.net", 6697, true, listOf(FeedChannel("#books", false))),
                FeedNetwork("Empty", "irc.empty.example", 6697, true, listOf(FeedChannel("#none", false))),
            ),
            listOf(FeedPack("Rizon", "#books", "BK-Shelf", 1155, "Mastering-Design-Patterns.pdf", 1L, null, null)),
        )
        val emptyNet = db.directory().allNetworks().single { it.name == "Empty" }.id
        val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
        try {
            val settings = MutableStateFlow(
                AppSettings(searchMode = SearchMode.GLOBAL_INDEX, searchScope = SearchScope.GLOBAL_CHANNELS, scopeNetworkId = emptyNet),
            )
            val unmatched = FakeProvider("pw", 0, LiveResult(8)) // records received, none with every word
            val c = SearchController(scope, index, settings, index.observeTotal(), { listOf(unmatched) })
            delay(300)
            c.query.value = "design pattern"
            var ui = until(c) { it.queried && !it.loading && it.providers.isNotEmpty() && !it.liveRunning }
            assertEquals(0, ui.total)
            assertEquals(1, ui.widerTotal)
            assertTrue(ui.receivedUnmatched)
            // Whole global corpus: the record is found, nothing to explain.
            settings.value = settings.value.copy(searchScope = SearchScope.GLOBALNET)
            ui = until(c) { it.queried && !it.loading && it.total == 1 }
            assertEquals(0, ui.widerTotal)
            assertFalse(ui.receivedUnmatched)
            // GLOBALNET with nothing found: no wider count (there is nothing wider).
            c.query.value = "nothing matches"
            ui = until(c) { it.queried && !it.loading && it.total == 0 && it.providers.isNotEmpty() && !it.liveRunning }
            assertEquals(0, ui.widerTotal)
        } finally {
            scope.cancel()
        }
    }

    // ------------------------------------------------------------ off by default (acceptance criterion 2)

    @Test
    fun defaultsKeepXdccEuOffInStoredSettings() = runBlocking {
        val dir = Files.createTempDirectory("vela-xe-settings").toFile()
        val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
        try {
            val repo = SettingsRepository(PreferenceDataStoreFactory.create(scope = scope) { File(dir, "s.preferences_pb") })
            val s = repo.settings.first()
            assertFalse(s.xdcceuLive)
            assertEquals(0L, s.xdcceuConsentAt)
            assertFalse(s.xdcceuEnabled)
            repo.update { it.copy(xdcceuLive = true) }
            assertFalse(repo.settings.first().xdcceuEnabled) // switch without consent: still off
            repo.update { it.copy(xdcceuConsentAt = 1_700_000_000_000) }
            assertTrue(repo.settings.first().xdcceuEnabled)
            repo.resetToSafeDefaults()
            repo.settings.first().let { assertFalse(it.xdcceuLive); assertEquals(1_700_000_000_000, it.xdcceuConsentAt) }
        } finally {
            scope.cancel()
            dir.deleteRecursively()
        }
    }

    @Test
    fun xdccEuOffByDefaultSendsNothing() {
        val http = FakeXeHttp(body = body("ok"))
        val xe = client(http)
        val pw = FakeProvider("pw")
        var settings = AppSettings(searchMode = SearchMode.GLOBAL_INDEX, pwLive = false)
        assertFalse(settings.xdcceuLive)
        withController({ enabledLiveProviders(settings, pw, xe) }) { c, _ ->
            c.query.value = "design pattern"
            delay(1_500)
            assertEquals(emptyList<String>(), http.urls.toList())
            settings = settings.copy(xdcceuLive = true) // switch without the separate consent: still nothing
            c.forgetLive()
            c.refresh()
            delay(1_500)
            assertEquals(emptyList<String>(), http.urls.toList())
            settings = settings.copy(xdcceuConsentAt = 1)
            assertEquals(listOf("xdcceu"), enabledLiveProviders(settings, pw, xe).map { it.key })
            c.refresh()
            val ui = until(c) { it.providers.isNotEmpty() && !it.liveRunning }
            assertEquals(listOf(XdccEuSearch.SEARCH_URL + "design%20pattern"), http.urls.toList())
            assertTrue(ui.hits.map { it.row.network }.toSet().containsAll(setOf("Rizon", "NetSample")))
            assertEquals(emptyList<String>(), pw.calls.toList())
        }
    }
}
