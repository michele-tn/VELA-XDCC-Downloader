package it.vela.xdcc.data

import android.content.Context
import android.database.sqlite.SQLiteDatabase
import androidx.room.Room
import androidx.test.core.app.ApplicationProvider
import it.vela.xdcc.data.search.FileType
import it.vela.xdcc.data.search.ParsedPack
import it.vela.xdcc.data.search.Quality
import it.vela.xdcc.data.search.QueryParser
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import java.io.File

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class IndexRepositoryTest {
    private val ctx: Context = ApplicationProvider.getApplicationContext()
    private var clock = 1_000_000_000_000L
    private val db = Room.inMemoryDatabaseBuilder(ctx, VelaDatabase::class.java).allowMainThreadQueries().build()
    private val repo = IndexRepository(db) { clock }

    @After
    fun close() = db.close()

    private fun source(channel: String = "#bots", bot: String = "Bot") = runBlocking {
        repo.addSource(SourceEntity(0, SourceKind.PACKLIST_URL.name, 1, "net", channel, bot, "https://example.invalid/p.txt", "p", true, clock, null, null, null, 0))
    }

    private fun q(text: String, f: (SearchFilter) -> SearchFilter = { it }) = f(SearchFilter(QueryParser.parse(text)))

    @Test
    fun upsertIsIdempotentAndUpdatesLastSeen() = runBlocking {
        val s = source()
        val items = listOf(ParsedPack(1, "Example.Show.S01E01.720p.ITA.mkv", 700L shl 20, 3), ParsedPack(2, "Other.flac", 30L shl 20, 0))
        assertEquals(2, repo.ingest(s, items, "Bot"))
        clock += 5_000
        assertEquals(2, repo.ingest(s, items, "bot")) // same bot, different case: same key
        val hits = repo.search(q("example"), 50, 0)
        assertEquals(1, hits.size)
        assertEquals(clock, hits[0].row.lastSeenAt)
        assertEquals(clock - 5_000, hits[0].row.firstSeenAt)
        assertEquals(2, repo.source(s)!!.packCount)
        assertEquals(1, repo.count(q("example")))
    }

    @Test
    fun searchFiltersExclusionsSortAndStaleness() = runBlocking {
        val s = source()
        repo.ingest(s, listOf(
            ParsedPack(1, "Some.Movie.2019.1080p.ITA.mkv", 2L shl 30, null),
            ParsedPack(2, "Some.Movie.2019.720p.ENG.mkv", 900L shl 20, null),
            ParsedPack(3, "Some.Movie.Soundtrack.flac", 300L shl 20, null),
            ParsedPack(4, "Some.Movie.CAM.mkv", 700L shl 20, null),
            ParsedPack(5, "Another.Some.Movie.mkv", null, null),
        ), "Bot")
        assertEquals(5, repo.count(q("some movie")))
        assertEquals(4, repo.count(q("some movie -cam")))
        assertEquals(listOf(1, 2, 4, 5), repo.search(q("movie") { it.copy(types = setOf(FileType.VIDEO), sort = SortOrder.RECENT) }, 50, 0).map { it.row.packNumber }.sorted())
        assertEquals(listOf(1), repo.search(q("movie") { it.copy(qualities = setOf(Quality.HD1080)) }, 50, 0).map { it.row.packNumber })
        assertEquals(listOf(1), repo.search(q("movie") { it.copy(sizes = setOf(SizeRange.FROM_1G_TO_5G)) }, 50, 0).map { it.row.packNumber })
        assertEquals(listOf(2), repo.search(q("movie") { it.copy(languages = setOf("EN")) }, 50, 0).map { it.row.packNumber })
        val bySize = repo.search(q("movie") { it.copy(sort = SortOrder.SIZE_DESC) }, 50, 0).map { it.row.packNumber }
        assertEquals(listOf(1, 2, 4, 3, 5), bySize)
        assertEquals(listOf(1, 2), repo.search(q("movie") { it.copy(sort = SortOrder.SIZE_DESC) }, 2, 0).map { it.row.packNumber })
        assertEquals(listOf(4, 3), repo.search(q("movie") { it.copy(sort = SortOrder.SIZE_DESC) }, 2, 2).map { it.row.packNumber })
        assertEquals(1, repo.count(q("soundt*")))
        assertEquals(1, repo.count(q("\"movie soundtrack\"")))
        // Relevance: a name starting with the first term comes first at equal freshness.
        assertEquals(5, repo.search(q("another movie"), 50, 0).first().row.packNumber)
        assertTrue(repo.search(q("movie"), 50, 0).all { it.fresh && !it.stale })
        clock += 8 * IndexRepository.DAY_MS
        assertTrue(repo.search(q("movie"), 50, 0).all { it.stale && !it.fresh })
        assertEquals(0, repo.pruneOlderThan(30))
        assertEquals(5, repo.pruneOlderThan(7))
    }

    @Test
    fun includedTermsMatchWordPrefixesButExclusionsStayExact() = runBlocking {
        // D-053: "pattern" finds "Patterns"; short terms, phrases and exclusions keep the exact-word rule.
        val s = source()
        repo.ingest(s, listOf(
            ParsedPack(1, "Design.Patterns.epub", 1, null),
            ParsedPack(2, "Pattern.Recognition.pdf", 1, null),
            ParsedPack(3, "Some.Camera.Test.mkv", 1, null),
            ParsedPack(4, "Some.Cam.Test.mkv", 1, null),
            ParsedPack(5, "TV.Series.mkv", 1, null),
            ParsedPack(6, "TVA.Show.mkv", 1, null),
        ), "Bot")
        assertEquals(setOf(1, 2), repo.search(q("pattern"), 50, 0).map { it.row.packNumber }.toSet())
        assertEquals(setOf(3, 4), repo.search(q("cam"), 50, 0).map { it.row.packNumber }.toSet())
        assertEquals(setOf(3), repo.search(q("some test -cam"), 50, 0).map { it.row.packNumber }.toSet())
        assertEquals(setOf(5), repo.search(q("tv"), 50, 0).map { it.row.packNumber }.toSet())
        assertEquals(0, repo.count(q("\"design pattern\"")))
        assertEquals(listOf(QueryParser.parse("tv pattern").include[0], QueryParser.parse("pattern*").include[0]),
            QueryParser.withWordPrefix(QueryParser.parse("tv pattern").include))
    }

    @Test
    fun numbersGluedToLettersAreFound() = runBlocking {
        // D-055, real report: "markdown monster 4.8" gave 0 because "v4.8" is indexed as "v4" and "8".
        val s = source()
        repo.ingest(s, listOf(
            ParsedPack(403, "West.Wind.Technologies.Markdown.Monster.Portable.v4.8.x64.Incl.Keyfilemaker-CORE.tar", 1, null),
        ), "Bot")
        assertEquals(1, repo.count(q("markdown monster 4.8")))
        assertEquals(1, repo.count(q("monster v4.8 x64")))
        assertEquals(0, repo.count(q("markdown 4.9"))) // every term must still be present
        assertEquals(0, repo.count(q("markdown -portable"))) // exclusions keep the whole-word rule
        assertEquals(0, repo.count(q("4.8"))) // numbers only: whole-word FTS, no full scan (CONTRACTS §7)
    }

    @Test
    fun ftsSyntaxFromUserIsNeutralised() = runBlocking {
        val s = source()
        repo.ingest(s, listOf(ParsedPack(1, "a b.mkv", 1, null)), "Bot")
        for (raw in listOf("\"", "a\" OR \"b", "NEAR(a b)", "a*b*", "-", "'; DROP TABLE packs; --", "a AND", "^a", "a:b")) {
            repo.count(q(raw)) // must not throw SQLite exceptions
        }
        assertEquals(1, repo.count(q("a")))
    }

    @Test
    fun failedIngestLeavesPreviousIndexIntact() = runBlocking {
        val s = source()
        repo.ingest(s, listOf(ParsedPack(1, "old.mkv", 1, null)), "Bot")
        val before = repo.source(s)!!
        clock += 1000
        val bad = object : AbstractList<ParsedPack>() {
            override val size = 3
            override fun get(index: Int): ParsedPack = if (index < 2) ParsedPack(10 + index, "new$index.mkv", 1, null) else error("source interrupted")
        }
        runCatching { repo.ingest(s, bad, "Bot") }.also { assertTrue(it.isFailure) }
        repo.markFailure(s, "IDX-SYNC")
        assertEquals(0, repo.count(q("new0")))
        assertEquals(1, repo.count(q("old")))
        val after = repo.source(s)!!
        assertEquals(before.lastSuccessAt, after.lastSuccessAt)
        assertEquals("IDX-SYNC", after.lastError)
    }

    @Test
    fun groupsSameFileAcrossSources() = runBlocking {
        val a = source(bot = "A")
        val b = source(channel = "#altro", bot = "B")
        repo.ingest(a, listOf(ParsedPack(1, "Same.File.mkv", 100, null), ParsedPack(2, "Nosize.mkv", null, null)), "A")
        clock += 10
        repo.ingest(b, listOf(ParsedPack(7, "same_file.mkv", 100, null), ParsedPack(8, "Nosize.mkv", null, null)), "B")
        val groups = IndexRepository.group(repo.search(q("mkv"), 50, 0))
        assertEquals(3, groups.size)
        val same = groups.single { it.size == 2 }
        assertEquals("B", same.first().row.bot) // recommended: freshest datum
    }

    @Test
    fun searchOnLargeIndexIsMeasured() = runBlocking {
        val s = source()
        val words = listOf("alpha", "beta", "gamma", "delta", "epsilon", "zeta", "theta", "kappa", "lambda", "omicron")
        val total = System.getProperty("vela.bench")?.toIntOrNull() ?: 20_000
        val items = (1..total).map { i -> ParsedPack(i, "${words[i % 10]}.${words[(i / 10) % 10]}.${i}.${if (i % 3 == 0) "1080p" else "720p"}.mkv", (i % 5000L + 1) shl 20, null) }
        val t0 = System.nanoTime()
        repo.ingest(s, items, "Bot")
        val ingestMs = (System.nanoTime() - t0) / 1_000_000
        val times = (1..5).map {
            val t = System.nanoTime()
            val hits = repo.search(q("alpha gamma 1080p") { it.copy(sort = SortOrder.RELEVANCE) }, 100, 0)
            val n = repo.count(q("alpha gamma 1080p"))
            assertTrue(hits.isNotEmpty() && n > 0)
            (System.nanoTime() - t) / 1_000_000
        }
        println("INDEX-BENCH records=$total ingest=${ingestMs}ms query+count(ms)=$times (JVM Robolectric, host SQLite; not the reference device)")
    }

    @Test
    fun migration1To2PreservesProfilesAndMatchesSchema() {
        val name = "migr-test.db"
        ctx.deleteDatabase(name)
        val file = ctx.getDatabasePath(name).apply { parentFile?.mkdirs() }
        val v1 = Json.parseToJsonElement(File("schemas/it.vela.xdcc.data.VelaDatabase/1.json").readText()).jsonObject["database"]!!.jsonObject
        SQLiteDatabase.openOrCreateDatabase(file, null).use { raw ->
            for (e in v1["entities"]!!.jsonArray) {
                val o = e.jsonObject
                raw.execSQL(o["createSql"]!!.jsonPrimitive.content.replace("\${TABLE_NAME}", o["tableName"]!!.jsonPrimitive.content))
            }
            for (sq in v1["setupQueries"]!!.jsonArray) raw.execSQL(sq.jsonPrimitive.content)
            raw.execSQL("INSERT INTO server_profiles (name,host,port,tls,nick,alt_nick,username,realname,sasl_account,auto_join,secrets_blob,created_at) VALUES ('Network','irc.example.invalid',6697,1,NULL,NULL,'u','r',NULL,'#c',NULL,1)")
            raw.version = 1
        }
        // Room validates the schema after migration: different tables/indexes/FTS would make opening fail.
        val migrated = Room.databaseBuilder(ctx, VelaDatabase::class.java, name).addMigrations(Migrations.M1_2, Migrations.M2_3).allowMainThreadQueries().build() // v3 (M6): chain 1→2→3
        try {
            runBlocking {
                assertEquals("Network", migrated.serverProfiles().get(1)!!.name)
                val r = IndexRepository(migrated) { clock }
                val s = r.addSource(SourceEntity(0, SourceKind.FILE_IMPORT.name, 1, "net", "", "Bot", "", "f", true, clock, null, null, null, 0))
                r.ingest(s, listOf(ParsedPack(1, "after.migration.mkv", 1, null)), "Bot")
                assertEquals(1, r.count(SearchFilter(QueryParser.parse("migration"))))
                assertFalse(migrated.downloads().all().any())
            }
        } finally {
            migrated.close()
            ctx.deleteDatabase(name)
        }
    }
}
