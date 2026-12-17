package it.vela.xdcc.data

import android.content.Context
import android.database.sqlite.SQLiteDatabase
import androidx.datastore.preferences.core.PreferenceDataStoreFactory
import androidx.room.Room
import androidx.test.core.app.ApplicationProvider
import it.vela.xdcc.data.global.DataResult
import it.vela.xdcc.data.global.GlobalIndexFormat
import it.vela.xdcc.data.search.ParsedPack
import it.vela.xdcc.data.search.QueryParser
import it.vela.xdcc.irc.ChannelListResult
import it.vela.xdcc.irc.ListedChannel
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.ConscryptMode
import java.io.File
import java.io.StringReader
import java.nio.file.Files

/** Identity encryption: profiles created by the directory have no secrets (null blob), the cipher is not used. */
private object NoSecretsCipher : SecretCipher {
    override fun encrypt(plain: ByteArray): ByteArray = throw AssertionError("no secret expected")
    override fun decrypt(blob: ByteArray): ByteArray = throw AssertionError("no secret expected")
}

/** v3 migration, directory, scopes, global mode outcomes, profile resolution, consent (M6_DESIGN §1, §4). */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
@ConscryptMode(ConscryptMode.Mode.OFF)
class GlobalIndexDataTest {
    private val ctx: Context = ApplicationProvider.getApplicationContext()
    private var clock = 1_800_000_000_000L
    private val db = Room.inMemoryDatabaseBuilder(ctx, VelaDatabase::class.java).allowMainThreadQueries().build()
    private val servers = ServerRepository(db.serverProfiles(), NoSecretsCipher) { clock }
    private val directory = DirectoryRepository(db, servers) { clock }
    private val store = GlobalIndexStore(db, directory) { clock }
    private val index = IndexRepository(db) { clock }

    @After
    fun close() = db.close()

    private fun dataset(name: String): String =
        Json.parseToJsonElement(File(System.getProperty("vela.fixtures"), "global_sync.json").readText())
            .jsonObject["datasets"]!!.jsonObject[name]!!.toString()

    private suspend fun applyDoc(sourceId: Long, doc: String) {
        val summary = (GlobalIndexFormat.readData(StringReader(doc)) as DataResult.Ok).summary
        val st = store.state(sourceId)!!
        store.apply(sourceId, summary, { sink, names -> GlobalIndexFormat.readData(StringReader(doc), sink, names) }, st.copy(installedVersion = summary.version))
    }

    private fun q(text: String, corpus: Corpus) = SearchFilter(QueryParser.parse(text), corpus = corpus)

    @Test
    fun migration2To3KeepsProfilesAndPacksAndMatchesSchema() {
        val name = "migr3-test.db"
        ctx.deleteDatabase(name)
        val file = ctx.getDatabasePath(name).apply { parentFile?.mkdirs() }
        val v2 = Json.parseToJsonElement(File("schemas/it.vela.xdcc.data.VelaDatabase/2.json").readText()).jsonObject["database"]!!.jsonObject
        SQLiteDatabase.openOrCreateDatabase(file, null).use { raw ->
            for (e in v2["entities"]!!.jsonArray) {
                val o = e.jsonObject
                val table = o["tableName"]!!.jsonPrimitive.content
                raw.execSQL(o["createSql"]!!.jsonPrimitive.content.replace("\${TABLE_NAME}", table))
                o["indices"]?.jsonArray?.forEach { i -> raw.execSQL(i.jsonObject["createSql"]!!.jsonPrimitive.content.replace("\${TABLE_NAME}", table)) }
            }
            for (sq in v2["setupQueries"]!!.jsonArray) raw.execSQL(sq.jsonPrimitive.content)
            Migrations.V2_SQL.filter { it.startsWith("CREATE TRIGGER") }.forEach(raw::execSQL)
            raw.execSQL("INSERT INTO server_profiles (name,host,port,tls,nick,alt_nick,username,realname,sasl_account,auto_join,secrets_blob,created_at) VALUES ('Network','irc.example.net',6697,1,NULL,NULL,'u','r',NULL,'#c',NULL,1)")
            raw.execSQL("INSERT INTO sources (kind,profile_id,network,channel,bot,url,label,enabled,created_at,last_attempt_at,last_success_at,last_error,pack_count) VALUES ('FILE_IMPORT',1,'Network','','Bot','','f',1,1,NULL,1,NULL,1)")
            raw.execSQL("INSERT INTO packs (source_id,profile_id,network,channel,bot,bot_key,pack_number,name,norm_name,size_bytes,gets,type,quality,languages,first_seen_at,last_seen_at) VALUES (1,1,'Network','','Bot','bot',1,'before.migration.mkv','before migration mkv',1,NULL,'VIDEO',NULL,'',1,1)")
            raw.version = 2
        }
        // Room validates the schema after migration: different tables/indexes would make opening fail.
        val migrated = Room.databaseBuilder(ctx, VelaDatabase::class.java, name).addMigrations(Migrations.M1_2, Migrations.M2_3).allowMainThreadQueries().build()
        try {
            runBlocking {
                val p = migrated.serverProfiles().get(1)!!
                assertEquals("Network", p.name)
                assertEquals(ProfileOrigin.USER, p.origin)
                assertEquals(1, IndexRepository(migrated) { clock }.count(SearchFilter(QueryParser.parse("migration"))))
                assertTrue(migrated.directory().allNetworks().isEmpty())
                assertTrue(migrated.globalSources().all().isEmpty())
            }
        } finally {
            migrated.close()
            ctx.deleteDatabase(name)
        }
    }

    @Test
    fun feedPacksUseNegativeNetworkIdsAndScopesFilterThem() = runBlocking {
        // User profile on the same network as the feed (case-insensitive host) + local source.
        val pid = servers.save(ServerProfile(name = "Mine", host = "IRC.Example.NET", autoJoin = listOf("#files")))
        directory.syncProfiles(servers.observeProfiles().first())
        val local = index.addSource(SourceEntity(0, SourceKind.PACKLIST_URL.name, pid, "Mine", "#files", "LocalBot", "https://example.invalid/p", "p", true, clock, null, null, null, 0))
        index.ingest(local, listOf(ParsedPack(9, "Ocean.Local.Copy.mkv", 1L shl 20, null)), "LocalBot")
        val g = store.addSource(SourceKind.GLOBAL_ENDPOINT, "index.example.org", "https://index.example.org/manifest.json", "2027-01")
        applyDoc(g, dataset("v3_full"))

        val nets = db.directory().allNetworks()
        assertEquals(2, nets.size) // one network per host: profile and feed coincide
        val example = nets.single { it.hostKey == "irc.example.net" }
        val other = nets.single { it.hostKey == "irc.other.example" }
        assertEquals(DirectoryOrigin.USER.name, example.origin)
        assertEquals(pid, example.profileId)
        assertEquals(DirectoryOrigin.FEED.name, other.origin)

        // LOCAL_SOURCES: only packs of profiles from non-global sources.
        assertEquals(1, index.count(q("ocean", Corpus.Local)))
        // GLOBALNET: everything.
        assertEquals(3, index.count(q("ocean", Corpus.Global(SearchScope.GLOBALNET))))
        assertEquals(1, index.count(q("astronomy", Corpus.Global(SearchScope.GLOBALNET))))
        // GLOBAL_CHANNELS on ExampleNet: feed packs (-id) and those of the linked profile.
        assertEquals(3, index.count(q("ocean", Corpus.Global(SearchScope.GLOBAL_CHANNELS, example.id))))
        assertEquals(0, index.count(q("astronomy", Corpus.Global(SearchScope.GLOBAL_CHANNELS, example.id))))
        // SINGLE_CHANNEL: case-insensitive comparison.
        assertEquals(3, index.count(q("ocean", Corpus.Global(SearchScope.SINGLE_CHANNEL, example.id, "#FILES"))))
        assertEquals(0, index.count(q("ocean", Corpus.Global(SearchScope.SINGLE_CHANNEL, example.id, "#music"))))
        assertEquals(0, index.count(q("ocean", Corpus.Global(SearchScope.GLOBAL_CHANNELS, 0))))

        // Exclusions: an excluded channel disappears from GLOBALNET and GLOBAL_CHANNELS, an excluded network from GLOBALNET.
        val files = db.directory().channel(example.id, "#files")!!
        directory.setChannelExcluded(files.id, true)
        assertEquals(0, index.count(q("ocean", Corpus.Global(SearchScope.GLOBALNET))))
        assertEquals(0, index.count(q("ocean", Corpus.Global(SearchScope.GLOBAL_CHANNELS, example.id))))
        directory.setChannelExcluded(files.id, false)
        directory.setNetworkExcluded(other.id, true)
        assertEquals(0, index.count(q("astronomy", Corpus.Global(SearchScope.GLOBALNET))))
        assertEquals(3, index.count(q("ocean", Corpus.Global(SearchScope.GLOBALNET))))
        assertEquals(1, directory.scopeCounts(SearchScope.GLOBALNET, 0, "").second.first())
        assertEquals(2, directory.scopeCounts(SearchScope.GLOBALNET, 0, "").first.first())
    }

    @Test
    fun fullMarksMissingFeedChannelsRemovedButKeepsFavorites() = runBlocking {
        val g = store.addSource(SourceKind.GLOBAL_ENDPOINT, "x", "https://index.example.org/m.json", "2027-01")
        applyDoc(g, dataset("v3_full"))
        val other = db.directory().networkByHost("irc.other.example")!!
        val dl = db.directory().channel(other.id, "#dl")!!
        directory.setFavorite(dl.id, true)
        applyDoc(g, dataset("v1_full")) // OtherNet absent: its channels stay, ExampleNet unchanged
        val example = db.directory().networkByHost("irc.example.net")!!
        assertNull(db.directory().channel(example.id, "#music")!!.removedAt)
        // v2_full with #music absent from ExampleNet: marked removed, never deleted.
        val v2 = dataset("v2_full").replace("{\"name\":\"#music\",\"removed\":false}", "{\"name\":\"#music\",\"removed\":true}")
        applyDoc(g, v2)
        assertNotNull(db.directory().channel(example.id, "#music")!!.removedAt)
        // Disable and delete: non-favorite FEED channels go away, the favorite stays.
        val removed = store.deleteAll()
        assertEquals(listOf(g), removed)
        assertEquals(0, db.packs().total())
        assertNotNull(db.directory().channel(other.id, "#dl"))
        assertNull(db.directory().networkByHost("irc.example.net"))
    }

    @Test
    fun outcomesMissingUnauthorizedStale() = runBlocking {
        assertEquals(SearchOutcome.INDEX_MISSING, index.globalOutcome(60))
        val g = store.addSource(SourceKind.GLOBAL_ENDPOINT, "x", "https://index.example.org/m.json", "2027-01")
        store.recordFailure(store.state(g)!!.copy(state = GlobalSyncState.ERROR_FINAL.name, lastError = "IDX-AUTH"))
        assertEquals(SearchOutcome.INDEX_UNAUTHORIZED, index.globalOutcome(60))
        applyDoc(g, dataset("v1_full"))
        assertEquals(SearchOutcome.OK, index.globalOutcome(60))
        clock += 23 * 3_600_000L
        assertEquals(SearchOutcome.OK, index.globalOutcome(60)) // minimum window 24 h
        clock += 2 * 3_600_000L
        assertEquals(SearchOutcome.INDEX_STALE, index.globalOutcome(60))
        assertEquals(SearchOutcome.OK, index.globalOutcome(360 * 3)) // 3 × 18 h = 54 h
    }

    @Test
    fun downloadResolvesProfileByHostOrCreatesOneOnce() = runBlocking {
        val g = store.addSource(SourceKind.GLOBAL_ENDPOINT, "x", "https://index.example.org/m.json", "2027-01")
        applyDoc(g, dataset("v3_full"))
        val other = db.directory().networkByHost("irc.other.example")!!
        val example = db.directory().networkByHost("irc.example.net")!!
        // Existing profile with the same host (different case): reused, no creation.
        val mine = servers.save(ServerProfile(name = "Mine", host = "IRC.EXAMPLE.NET"))
        val r1 = directory.resolveProfile(-example.id)!!
        assertEquals(mine, r1.profileId)
        assertFalse(r1.created)
        // No profile for OtherNet: created by the directory, global random nick, no secrets.
        val r2 = directory.resolveProfile(-other.id)!!
        assertTrue(r2.created)
        val created = servers.get(r2.profileId)!!
        assertEquals("irc.other.example", created.host)
        assertEquals(6667, created.port)
        assertFalse(created.tls)
        assertNull(created.nick)
        assertEquals(ProfileOrigin.DIRECTORY, created.origin)
        assertEquals(r2.profileId, db.directory().network(other.id)!!.profileId)
        // Second request: same profile, no duplicate.
        val r3 = directory.resolveProfile(-other.id)!!
        assertEquals(r2.profileId, r3.profileId)
        assertFalse(r3.created)
        assertEquals(2, servers.observeProfiles().first().size)
        // Packs remain reachable by scope even after linking.
        assertEquals(1, index.count(q("astronomy", Corpus.Global(SearchScope.GLOBAL_CHANNELS, other.id))))
    }

    @Test
    fun channelListFeedsDirectoryOncePerDay() = runBlocking {
        val pid = servers.save(ServerProfile(name = "Mine", host = "irc.example.net", autoJoin = listOf("#mine")))
        directory.syncProfiles(servers.observeProfiles().first())
        assertTrue(directory.shouldAutoList(pid))
        directory.applyChannelList(pid, ChannelListResult(listOf(ListedChannel("#files", 42, "XDCC"), ListedChannel("#MINE", 3, "t")), complete = true))
        val net = directory.networkForProfile(pid)!!
        assertEquals(DirectoryOrigin.USER.name, db.directory().channel(net.id, "#mine")!!.origin) // USER > LIST
        assertEquals(42, db.directory().channel(net.id, "#files")!!.users)
        assertFalse(directory.shouldAutoList(pid))
        clock += DirectoryRepository.LIST_INTERVAL_MS
        assertTrue(directory.shouldAutoList(pid))
        // Profile deleted without feed packs: the network leaves the directory.
        servers.delete(pid)
        directory.syncProfiles(servers.observeProfiles().first())
        assertTrue(db.directory().allNetworks().isEmpty())
    }

    @Test
    fun globalModeRequiresRecordedConsent() = runBlocking {
        val dir = Files.createTempDirectory("vela-consent").toFile()
        val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
        try {
            val repo = SettingsRepository(PreferenceDataStoreFactory.create(scope = scope) { File(dir, "s.preferences_pb") })
            assertEquals(SearchMode.LOCAL_SOURCES, repo.settings.first().searchMode) // automatic default (D-048)
            assertFalse(repo.selectSearchMode(SearchMode.GLOBAL_INDEX))
            assertEquals(SearchMode.LOCAL_SOURCES, repo.settings.first().searchMode)
            // Even when written directly, global mode without consent does not activate.
            repo.update { it.copy(searchMode = SearchMode.GLOBAL_INDEX) }
            assertEquals(SearchMode.LOCAL_SOURCES, repo.settings.first().searchMode)
            repo.grantGlobalConsent(1234L)
            val s = repo.settings.first()
            assertEquals(SearchMode.GLOBAL_INDEX, s.searchMode)
            assertEquals(1234L, s.globalConsentAt)
            assertEquals(GLOBAL_CONSENT_VERSION, s.globalConsentVersion)
            assertEquals(60, s.globalIntervalMin)
            assertEquals(500, s.globalBudgetMb)
            assertTrue(s.autoChannelList)
            repo.revokeGlobalConsent()
            assertEquals(SearchMode.LOCAL_SOURCES, repo.settings.first().searchMode)
            assertEquals(0L, repo.settings.first().globalConsentAt)
        } finally {
            scope.cancel()
            dir.deleteRecursively()
        }
    }
}
