package it.vela.xdcc

import android.app.Application
import android.content.Context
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
import it.vela.xdcc.data.SourceKind
import it.vela.xdcc.data.VelaDatabase
import it.vela.xdcc.data.search.QueryParser
import it.vela.xdcc.globalindex.GlobalHttp
import it.vela.xdcc.globalindex.HttpResponse
import it.vela.xdcc.globalindex.PwFormat
import it.vela.xdcc.globalindex.PwHit
import it.vela.xdcc.globalindex.PwResult
import it.vela.xdcc.globalindex.PwSearch
import it.vela.xdcc.irc.CommandExplainer
import it.vela.xdcc.irc.Direction
import it.vela.xdcc.irc.IrcEvent
import it.vela.xdcc.irc.IrcParser
import it.vela.xdcc.search.SearchController
import it.vela.xdcc.search.SearchUi
import it.vela.xdcc.sources.AutoSources
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.int
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.long
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import java.io.File
import java.io.IOException
import java.util.Collections

private object NoPwSecrets : SecretCipher {
    override fun encrypt(plain: ByteArray): ByteArray = throw AssertionError("no secret expected")
    override fun decrypt(blob: ByteArray): ByteArray = throw AssertionError("no secret expected")
}

/** Fake HTTP of the PW service: answers from the shared fixture by endpoint. No real service is contacted. */
private class FakePwHttp(private val doc: JsonObject, private val status: Int = 200, private val fail: Boolean = false) : GlobalHttp {
    val urls: MutableList<String> = Collections.synchronizedList(mutableListOf())
    val headers: MutableList<Map<String, String>> = Collections.synchronizedList(mutableListOf())

    override fun get(url: String, headers: Map<String, String>): HttpResponse {
        urls += url
        this.headers += headers
        if (fail) throw IOException("offline")
        val name = url.substringAfterLast('/').substringBefore(".php")
        val body = if (status == 200) doc[name]!!.jsonObject["body"]!!.jsonPrimitive.content.toByteArray() else null
        return HttpResponse(status, emptyMap(), body?.inputStream()) {}
    }

    fun endpoints(): List<String> = urls.map { it.substringAfterLast('/') }
}

/**
 * Live search on PW Search Engine (D-051): parsers on the shared fixture `pw_search.json`,
 * ingestion into the local index and directory, errors, automatic announcement sources and the
 * live hook of the search controller. Mirrors `windows/tests/services/test_pw_search.py`.
 */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35], application = Application::class)
class PwSearchTest {
    private val ctx: Context = ApplicationProvider.getApplicationContext()
    private val db = Room.inMemoryDatabaseBuilder(ctx, VelaDatabase::class.java).allowMainThreadQueries().build()
    private val directory = DirectoryRepository(db, ServerRepository(db.serverProfiles(), NoPwSecrets))
    private val store = GlobalIndexStore(db, directory)
    private val index = IndexRepository(db)
    private val doc = Json.parseToJsonElement(File(System.getProperty("vela.fixtures"), "pw_search.json").readText()).jsonObject

    @After
    fun close() = db.close()

    private fun body(name: String) = doc[name]!!.jsonObject["body"]!!.jsonPrimitive.content.toByteArray()
    private fun expected(name: String) = doc[name]!!.jsonObject["expected"]!!

    private fun client(http: GlobalHttp, sleeps: MutableList<Long> = mutableListOf()): PwSearch {
        var t = 0L
        return PwSearch(store, index, http, hostAllowed = { true }, clock = { t.also { t += 5_000 } }, sleep = { sleeps += it })
    }

    // ------------------------------------------------------------ parsers

    @Test
    fun parseNetsAndChans() {
        assertEquals(expected("nets").jsonObject.mapValues { it.value.jsonPrimitive.content }, PwFormat.parseNets(body("nets")))
        assertEquals(
            expected("chans").jsonObject.mapValues { e -> e.value.jsonArray.map { it.jsonPrimitive.content } },
            PwFormat.parseChans(body("chans")),
        )
    }

    @Test
    fun parseFindKeepsOnlyValidRecords() {
        val want = expected("find").jsonArray.map { it.jsonObject }.map { o ->
            PwHit(
                o["network"]!!.jsonPrimitive.content, o["host"]!!.jsonPrimitive.content, o["channel"]!!.jsonPrimitive.content,
                o["bot"]!!.jsonPrimitive.content, o["pack"]!!.jsonPrimitive.int,
                o["size"]!!.let { if (it is JsonNull) null else it.jsonPrimitive.long }, o["name"]!!.jsonPrimitive.content,
            )
        }
        assertEquals(want, PwFormat.parseFind(body("find")))
    }

    @Test
    fun parseSizeAndQueryParam() {
        val sizes = doc["sizes"]!!.jsonArray
        assertTrue(sizes.size >= 5)
        for (c in sizes) {
            val (text, exp) = (c as JsonArray).let { it[0].jsonPrimitive.content to it[1] }
            assertEquals("size '$text'", if (exp is JsonNull) null else exp.jsonPrimitive.long, PwFormat.parseSize(text))
        }
        val queries = doc["queries"]!!.jsonArray
        assertEquals(7, queries.size)
        for (c in queries) {
            val (text, exp) = (c as JsonArray).let { it[0].jsonPrimitive.content to it[1] }
            assertEquals("query '$text'", if (exp is JsonNull) null else exp.jsonPrimitive.content, PwFormat.queryParam(text))
        }
    }

    // ------------------------------------------------------------ client

    @Test
    fun searchIngestsResultsAndNetworks() = runBlocking {
        val http = FakePwHttp(doc)
        val res = client(http).search("ubuntu -beta")
        assertEquals(PwResult(5), res)
        assertEquals(listOf("nets.php", "chans.php", "find.php?q=ubuntu"), http.endpoints())
        assertTrue(http.urls.all { it.startsWith(PwSearch.BASE_URL) })
        assertTrue(http.headers.all { it["User-Agent"].orEmpty().startsWith("VELA/") && it["Accept"] == "text/plain" })
        val nets = db.directory().allNetworks().associateBy { it.name }
        assertEquals(setOf("NetAlpha", "NetBeta", "NetDelta"), nets.keys)
        assertTrue(nets.values.all { it.port == 6667 && !it.tls && it.origin == "FEED" })
        assertEquals(setOf("#films", "#music"), db.directory().channelsOf(nets.getValue("NetAlpha").id).map { it.name }.toSet())
        val src = index.allSources().filter { it.kind == SourceKind.GLOBAL_LIVE.name }
        assertEquals(1, src.size)
        assertEquals(5, src[0].packCount)
        assertTrue(SourceKind.isGlobal(src[0].kind))
        val hits = index.search(SearchFilter(QueryParser.parse("ubuntu"), corpus = Corpus.Global(SearchScope.GLOBALNET)), 50, 0)
        assertEquals(listOf(Triple("NetBeta", "SW|LINUX|05", 5)), hits.map { Triple(it.row.network, it.row.bot, it.row.packNumber) })
        assertEquals(-nets.getValue("NetBeta").id, hits[0].row.profileId)
        // Local sources never see the global results.
        assertEquals(emptyList<Any>(), index.search(SearchFilter(QueryParser.parse("ubuntu"), corpus = Corpus.Local), 50, 0))
    }

    @Test
    fun secondSearchReusesDirectoryAndUpserts() = runBlocking {
        val http = FakePwHttp(doc)
        val c = client(http)
        c.search("ubuntu")
        c.search("documentary")
        assertEquals("find.php?q=documentary", http.endpoints().last())
        assertEquals(1, http.urls.count { "nets.php" in it })
        assertEquals(5, db.packs().total()) // same records: updated, not duplicated
    }

    @Test
    fun requestsAreAtLeastOneSecondApart() = runBlocking {
        var t = 0L
        val sleeps = mutableListOf<Long>()
        // The clock does not advance: every request after the first must wait the whole interval.
        PwSearch(store, index, FakePwHttp(doc), hostAllowed = { true }, clock = { t }, sleep = { sleeps += it; t += it }).search("ubuntu")
        assertEquals(listOf(PwSearch.MIN_INTERVAL_MS, PwSearch.MIN_INTERVAL_MS), sleeps)
    }

    @Test
    fun shortQuerySendsNothing() = runBlocking {
        val http = FakePwHttp(doc)
        assertEquals(PwResult(0), client(http).search(" x "))
        assertEquals(emptyList<String>(), http.urls.toList())
    }

    @Test
    fun errorsAreTypedAndKeepTheIndex() = runBlocking {
        // A previous successful search leaves packs that every error must keep.
        client(FakePwHttp(doc)).search("ubuntu")
        val before = db.packs().total()
        // 429 without Retry-After: pause of the default length, no automatic retry (D-052).
        val cases = listOf(FakePwHttp(doc, fail = true) to "IDX-NET", FakePwHttp(doc, status = 403) to "IDX-AUTH", FakePwHttp(doc, status = 429) to "IDX-RATE", FakePwHttp(doc, status = 500) to "IDX-NET")
        for ((http, code) in cases) {
            val res = client(http).search("ubuntu")
            assertEquals(code, 0, res.hits)
            assertEquals(code, code, res.error)
            if (code == "IDX-RATE") assertTrue(res.retryAfterS in 1..60) // default pause, minus the test clock's steps
            assertEquals(before, db.packs().total())
            assertEquals(code, index.allSources().single { it.kind == SourceKind.GLOBAL_LIVE.name }.lastError)
        }
        // Local hosts blocked by the host policy: nothing is sent.
        val http = FakePwHttp(doc)
        val blocked = PwSearch(store, index, http, hostAllowed = { false }, sleep = {}).search("ubuntu")
        assertEquals(PwResult(0, "IDX-NET"), blocked)
        assertEquals(emptyList<String>(), http.urls.toList())
    }

    @Test
    fun emptyIndexWithErrorsStaysEmpty() = runBlocking {
        val res = client(FakePwHttp(doc, status = 403)).search("ubuntu")
        assertEquals(PwResult(0, "IDX-AUTH"), res)
        assertEquals(0, db.packs().total())
    }

    // ------------------------------------------------------------ automatic sources

    private fun ev(line: String): IrcEvent.Traffic {
        val m = IrcParser.parse(line)!!
        return IrcEvent.Traffic("1", 1, Direction.IN, m, CommandExplainer().explain(m, Direction.IN, "me"), null)
    }

    @Test
    fun ownJoinCreatesOneAnnouncementSource() = runBlocking {
        var enabled = true
        val auto = AutoSources(index, enabled = { enabled })
        assertEquals(false, auto.onTraffic(1, "MyNet", "Me", ev(":Other!u@h JOIN #files"))) // someone else: ignored
        assertEquals(true, auto.onTraffic(1, "MyNet", "Me", ev(":me!u@h JOIN :#Files")))
        assertEquals(false, auto.onTraffic(1, "MyNet", "Me", ev(":Me!u@h JOIN #files"))) // same channel again: no duplicate
        assertEquals(false, auto.onTraffic(1, "MyNet", "Me", ev(":Me!u@h PART #other")))
        assertEquals(false, auto.onTraffic(1, "MyNet", "Me", ev(":Me!u@h JOIN 0")))
        val own = index.allSources().filter { it.kind == SourceKind.CHANNEL_ANNOUNCE.name }
        assertEquals(listOf(listOf<Any>(1L, "MyNet", "#Files", "", "", "#Files", true)), own.map { listOf(it.profileId, it.network, it.channel, it.bot, it.url, it.label, it.enabled) })
        enabled = false
        assertEquals(false, auto.onTraffic(1, "MyNet", "Me", ev(":me!u@h JOIN #other")))
        assertEquals(1, index.allSources().count { it.kind == SourceKind.CHANNEL_ANNOUNCE.name })
        // Another profile with the same channel gets its own source.
        enabled = true
        assertEquals(true, auto.onTraffic(2, "Other", "Me", ev(":me!u@h JOIN #files")))
    }

    // ------------------------------------------------------------ live hook of the search

    private suspend fun awaitQueried(c: SearchController): SearchUi =
        withTimeout(10_000) { c.ui.first { it.queried && !it.loading && it.providers.isNotEmpty() && !it.liveRunning } }

    @Test
    fun globalModeRunsLiveSearchOncePerText() = runBlocking {
        val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
        try {
            val http = FakePwHttp(doc)
            val pw = client(http)
            var pwLive = true
            val settings = MutableStateFlow(AppSettings(searchMode = SearchMode.GLOBAL_INDEX, searchScope = SearchScope.GLOBALNET))
            val c = SearchController(scope, index, settings, index.observeTotal(), providers = { if (pwLive) listOf(pw) else emptyList() })
            delay(300)
            c.query.value = "ubuntu"
            val ui = awaitQueried(c)
            assertNull(ui.liveError)
            assertEquals(listOf("ubuntu-25.04-desktop-amd64.iso"), ui.hits.map { it.row.name })
            assertEquals(1, http.urls.count { "find.php" in it })
            c.refresh() // same text: no new request
            delay(1_000)
            assertEquals(1, http.urls.count { "find.php" in it })
            pwLive = false
            c.forgetLive()
            c.refresh()
            delay(1_000)
            assertEquals(1, http.urls.count { "find.php" in it })
            // A different text is sent again.
            pwLive = true
            c.query.value = "documentary"
            delay(2_000)
            assertEquals(2, http.urls.count { "find.php" in it })
        } finally {
            scope.cancel()
        }
    }

    @Test
    fun liveErrorReachesTheUiAndKeepsLocalResults() = runBlocking {
        val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
        try {
            val pw = client(FakePwHttp(doc, fail = true))
            val settings = MutableStateFlow(AppSettings(searchMode = SearchMode.GLOBAL_INDEX))
            val c = SearchController(scope, index, settings, index.observeTotal(), providers = { listOf(pw) })
            delay(300)
            c.query.value = "ubuntu"
            val ui = awaitQueried(c)
            assertEquals("IDX-NET", ui.liveError)
            assertEquals(0, ui.total)
        } finally {
            scope.cancel()
        }
    }

    @Test
    fun localModeNeverContactsTheService() = runBlocking {
        val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
        try {
            val http = FakePwHttp(doc)
            val pw = client(http)
            val settings = MutableStateFlow(AppSettings(searchMode = SearchMode.LOCAL_SOURCES))
            val c = SearchController(scope, index, settings, index.observeTotal(), providers = { listOf(pw) })
            delay(300)
            c.query.value = "ubuntu"
            delay(1_500)
            assertEquals(emptyList<String>(), http.urls.toList())
            assertNull(c.ui.value.liveError)
        } finally {
            scope.cancel()
        }
    }
}
