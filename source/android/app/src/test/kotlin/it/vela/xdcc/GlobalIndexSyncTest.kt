package it.vela.xdcc

import android.app.Application
import android.content.Context
import androidx.room.Room
import androidx.sqlite.db.SimpleSQLiteQuery
import androidx.test.core.app.ApplicationProvider
import it.vela.xdcc.data.DirectoryRepository
import it.vela.xdcc.data.GlobalIndexStore
import it.vela.xdcc.data.GlobalSyncState
import it.vela.xdcc.data.IndexRepository
import it.vela.xdcc.data.SecretCipher
import it.vela.xdcc.data.ServerRepository
import it.vela.xdcc.data.SourceKind
import it.vela.xdcc.data.VelaDatabase
import it.vela.xdcc.data.global.DataResult
import it.vela.xdcc.data.global.GlobalIndexFormat
import it.vela.xdcc.globalindex.GlobalIndexSync
import it.vela.xdcc.globalindex.GlobalSyncConfig
import it.vela.xdcc.globalindex.GlobalSyncResult
import it.vela.xdcc.globalindex.UrlConnectionHttp
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.double
import kotlinx.serialization.json.int
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.long
import kotlinx.serialization.json.put
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.StringReader
import java.net.InetAddress
import java.net.ServerSocket
import java.net.Socket
import java.nio.file.Files
import java.security.MessageDigest
import java.util.Collections
import java.util.concurrent.ConcurrentLinkedQueue
import java.util.zip.GZIPOutputStream
import kotlin.concurrent.thread
import kotlin.random.Random

private object NoSecrets : SecretCipher {
    override fun encrypt(plain: ByteArray): ByteArray = throw AssertionError("no secret expected")
    override fun decrypt(blob: ByteArray): ByteArray = throw AssertionError("no secret expected")
}

/**
 * Minimal HTTP/1.1 server on 127.0.0.1 (ephemeral port) for tests: one
 * response per connection (`Connection: close`), so a truncated
 * response really closes the socket. No real service is contacted.
 */
private class FakeHttpServer(private val handler: (path: String, headers: Map<String, String>, Socket) -> Unit) : AutoCloseable {
    private val server = ServerSocket(0, 50, InetAddress.getByName("127.0.0.1"))
    val port: Int = server.localPort
    val errors: MutableList<Throwable> = Collections.synchronizedList(mutableListOf())
    private val worker = thread(isDaemon = true) {
        while (!server.isClosed) {
            val s = try { server.accept() } catch (e: java.io.IOException) { break }
            s.use { sock ->
                try {
                    val input = sock.getInputStream().bufferedReader(Charsets.ISO_8859_1)
                    val requestLine = input.readLine() ?: return@use
                    val headers = HashMap<String, String>()
                    while (true) {
                        val l = input.readLine() ?: break
                        if (l.isEmpty()) break
                        val i = l.indexOf(':')
                        if (i > 0) headers[l.substring(0, i).trim().lowercase()] = l.substring(i + 1).trim()
                    }
                    handler(requestLine.split(' ')[1], headers, sock)
                } catch (t: Throwable) {
                    errors += t
                }
            }
        }
    }

    override fun close() {
        server.close()
        worker.join(2000)
    }

    companion object {
        fun respond(sock: Socket, status: Int, headers: Map<String, String>, body: ByteArray, declaredLength: Int = body.size) {
            val out = sock.getOutputStream()
            val sb = StringBuilder("HTTP/1.1 $status X\r\nConnection: close\r\nContent-Length: $declaredLength\r\n")
            for ((k, v) in headers) sb.append("$k: $v\r\n")
            sb.append("\r\n")
            out.write(sb.toString().toByteArray(Charsets.ISO_8859_1))
            out.write(body)
            out.flush()
        }
    }
}

/** Shared fixture `global_sync.json` (M6_DESIGN §3, §7) against a local fake HTTP server. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35], application = Application::class)
class GlobalIndexSyncTest {
    private val ctx: Context = ApplicationProvider.getApplicationContext()
    private val clock = 1_800_000_000_000L
    private val db = Room.inMemoryDatabaseBuilder(ctx, VelaDatabase::class.java).allowMainThreadQueries().build()
    private val directory = DirectoryRepository(db, ServerRepository(db.serverProfiles(), NoSecrets) { clock }) { clock }
    private val store = GlobalIndexStore(db, directory) { clock }
    private val index = IndexRepository(db) { clock }
    private val dir: File = Files.createTempDirectory("vela-global").toFile()
    private val root = Json.parseToJsonElement(File(System.getProperty("vela.fixtures"), "global_sync.json").readText()).jsonObject
    private val datasets = root["datasets"]!!.jsonObject

    @After
    fun close() {
        db.close()
        dir.deleteRecursively()
    }

    private fun engine(cfg: GlobalSyncConfig, onHost: (String) -> Unit = {}) = GlobalIndexSync(
        store = store, baseDir = dir, http = UrlConnectionHttp(connectTimeoutMs = 5_000, readTimeoutMs = 5_000),
        config = { cfg },
        hostAllowed = { host, allowLocal -> onHost(host); allowLocal || host != "127.0.0.1" },
        clock = { clock }, random = Random(42),
    )

    private fun gzip(b: ByteArray): ByteArray = ByteArrayOutputStream().also { o -> GZIPOutputStream(o).use { it.write(b) } }.toByteArray()
    private fun sha(b: ByteArray) = MessageDigest.getInstance("SHA-256").digest(b).joinToString("") { "%02x".format(it) }

    private suspend fun install(sourceId: Long, name: String, etag: String?) {
        val doc = datasets[name]!!.toString()
        val summary = (GlobalIndexFormat.readData(StringReader(doc)) as DataResult.Ok).summary
        val st = store.state(sourceId)!!
        store.apply(sourceId, summary, { sink, names -> GlobalIndexFormat.readData(StringReader(doc), sink, names) }, st.copy(installedVersion = summary.version, etag = etag))
    }

    private fun countPack(p: JsonObject): Int = db.openHelper.readableDatabase.query(
        SimpleSQLiteQuery(
            "SELECT COUNT(*) FROM packs WHERE network = ? AND lower(channel) = lower(?) AND bot_key = lower(?) AND pack_number = ?",
            arrayOf<Any>(p["network"]!!.jsonPrimitive.content, p["channel"]!!.jsonPrimitive.content, p["bot"]!!.jsonPrimitive.content, p["pack"]!!.jsonPrimitive.int),
        ),
    ).use { it.moveToFirst(); it.getInt(0) }

    @Test
    fun globalSyncFixtures() = runBlocking {
        val cases = root["cases"]!!.jsonArray.map { it.jsonObject }
        assertEquals(13, cases.size)
        for (c in cases) runCase(c)
    }

    private suspend fun runCase(c: JsonObject) {
        // Each case starts from a clean database.
        db.clearAllTables()
        val id = c["id"]!!.jsonPrimitive.content
        val input = c["input"]!!.jsonObject
        val exp = c["expected"]!!.jsonObject
        val m = input["manifest"]!!.jsonObject
        val responses = input["responses"]!!.jsonArray.map { it.jsonObject }
        val fullName = m["full"]!!.jsonPrimitive.content
        val deltaName = (m["delta"] as? JsonPrimitive)?.takeIf { it !is JsonNull }?.content
        fun served(name: String, kind: String): ByteArray =
            if (responses.any { it["expect"]!!.jsonPrimitive.content == kind && it["body"]?.jsonPrimitive?.content == "corrupt" }) "not json".toByteArray()
            else gzip(datasets[name]!!.toString().toByteArray())
        val fullBytes = served(fullName, "full")
        val deltaBytes = deltaName?.let { served(it, "delta") }
        val wrongSha = responses.any { it["manifest_sha256"]?.jsonPrimitive?.content == "wrong" }
        val manifest = buildJsonObject {
            put("format", "vela-global-index-manifest")
            put("schema", m["schema"]!!.jsonPrimitive.int)
            put("publisher", "Test Index")
            put("version", m["version"]!!.jsonPrimitive.long)
            put("full", buildJsonObject {
                put("url", "data/$fullName.json.gz")
                put("sha256", if (wrongSha) sha("other".toByteArray()) else sha(fullBytes))
                put("size", fullBytes.size)
                put("packs", m["full_packs"]?.jsonPrimitive?.int ?: datasets[fullName]!!.jsonObject["packs"]!!.jsonArray.size)
            })
            if (deltaName != null && deltaBytes != null) {
                val d = datasets[deltaName]!!.jsonObject
                put("delta", buildJsonObject {
                    put("url", "data/$deltaName.json.gz")
                    put("base_version", d["base_version"]!!.jsonPrimitive.long)
                    put("sha256", sha(deltaBytes))
                    put("size", deltaBytes.size)
                    put("upserts", d["packs"]!!.jsonArray.size)
                    put("deletes", (d["deletes"] as? JsonArray)?.size ?: 0)
                })
            }
        }.toString().toByteArray()

        val queue = ConcurrentLinkedQueue(responses)
        val requests = Collections.synchronizedList(mutableListOf<String>())
        var truncatedAt = -1
        FakeHttpServer { path, headers, sock ->
            val kind = when (path) {
                "/manifest.json" -> "manifest"
                "/data/$fullName.json.gz" -> "full"
                "/data/$deltaName.json.gz" -> "delta"
                else -> "unknown:$path"
            }
            requests += kind
            val r = queue.poll() ?: throw AssertionError("$id: unexpected request $kind")
            assertEquals("$id: request", r["expect"]!!.jsonPrimitive.content, kind)
            assertTrue("$id: User-Agent", headers["user-agent"].orEmpty().startsWith("VELA/"))
            r["require_headers"]?.jsonObject?.forEach { (k, v) ->
                val want = v.jsonPrimitive.content.replace("{offset}", truncatedAt.toString())
                assertEquals("$id: header $k", want, headers[k.lowercase()])
            }
            val status = r["status"]!!.jsonPrimitive.int
            val extra = r["headers"]?.jsonObject?.mapValues { it.value.jsonPrimitive.content }.orEmpty()
            val body = when {
                status !in 200..299 -> ByteArray(0)
                kind == "manifest" -> manifest
                kind == "full" -> fullBytes
                else -> deltaBytes ?: ByteArray(0)
            }
            val frac = r["truncate_after_fraction"]?.jsonPrimitive?.double
            when {
                frac != null -> {
                    truncatedAt = (body.size * frac).toInt()
                    FakeHttpServer.respond(sock, status, extra, body.copyOf(truncatedAt), declaredLength = body.size)
                }
                status == 206 -> {
                    val rest = body.copyOfRange(truncatedAt, body.size)
                    FakeHttpServer.respond(sock, 206, extra + ("Content-Range" to "bytes $truncatedAt-${body.size - 1}/${body.size}"), rest)
                }
                else -> FakeHttpServer.respond(sock, status, extra, body)
            }
        }.use { srv ->
            val url = "http://127.0.0.1:${srv.port}/manifest.json"
            val sourceId = store.addSource(SourceKind.GLOBAL_ENDPOINT, "test", url, "2027-01")
            (input["installed"] as? JsonPrimitive)?.takeIf { it !is JsonNull }?.let { install(sourceId, it.content, input["installed_etag"]?.jsonPrimitive?.content) }
            val result = engine(GlobalSyncConfig(intervalMin = 60, budgetMb = 0, allowLocalHosts = true)).sync(sourceId)
            assertTrue("$id: server errors ${srv.errors}", srv.errors.isEmpty())
            assertTrue("$id: unconsumed responses", queue.isEmpty())
            val st = store.state(sourceId)!!
            assertEquals("$id: state", exp["state"]!!.jsonPrimitive.content, st.state)
            assertEquals("$id: outcome", GlobalSyncResult.Finished(GlobalSyncState.valueOf(st.state), st.lastError.takeIf { st.state.startsWith("ERROR") }), result)
            val wantErr = (exp["error"] as? JsonPrimitive)?.takeIf { it !is JsonNull }?.content
            if (wantErr == null) assertNull("$id: error", st.lastError) else assertEquals("$id: error", wantErr, st.lastError)
            val wantVer = (exp["installed_version"] as? JsonPrimitive)?.takeIf { it !is JsonNull }?.long
            assertEquals("$id: version", wantVer, st.installedVersion)
            assertEquals("$id: pack", exp["packs"]!!.jsonPrimitive.int, db.packs().total())
            assertEquals("$id: requests", exp["requests"]!!.jsonArray.map { it.jsonPrimitive.content }, requests.toList())
            exp["has_pack"]?.jsonArray?.forEach { assertEquals("$id: has_pack $it", 1, countPack(it.jsonObject)) }
            exp["lacks_pack"]?.jsonArray?.forEach { assertEquals("$id: lacks_pack $it", 0, countPack(it.jsonObject)) }
            exp["networks"]?.let { assertEquals("$id: networks", it.jsonPrimitive.int, db.directory().allNetworks().size) }
            exp["min_next_check_s"]?.let { min ->
                val next = st.nextCheckAt ?: throw AssertionError("$id: next_check_at missing")
                assertTrue("$id: backoff ${(next - clock) / 1000}s", next - clock >= min.jsonPrimitive.long * 1000)
            }
            exp["search_outcome"]?.let { assertEquals("$id: search outcome", it.jsonPrimitive.content, index.globalOutcome(60).name) }
            if (st.state == GlobalSyncState.IDLE.name && wantVer != null && requests.size > 1) {
                assertTrue("$id: last valid copy", File(dir, "$sourceId/last-good.json.gz").isFile)
            }
        }
    }

    @Test
    fun localHostsAreBlockedByDefault() = runBlocking {
        val hosts = mutableListOf<String>()
        val sourceId = store.addSource(SourceKind.GLOBAL_ENDPOINT, "local", "http://127.0.0.1:9/manifest.json", "2027-01")
        val r = engine(GlobalSyncConfig(60, 0, allowLocalHosts = false)) { hosts += it }.sync(sourceId)
        assertEquals(GlobalSyncResult.Finished(GlobalSyncState.ERROR_FINAL, "IDX-LOCAL"), r)
        assertEquals(listOf("127.0.0.1"), hosts)
    }

    @Test
    fun monthlyBudgetPostponesFullDownloadsUntilConfirmed() = runBlocking {
        val data = gzip(datasets["v1_full"]!!.toString().toByteArray())
        val manifest = """{"format":"vela-global-index-manifest","schema":1,"publisher":"P","version":1,
            "full":{"url":"full.json.gz","sha256":"${sha(data)}","size":${data.size},"packs":3}}""".toByteArray()
        val requests = Collections.synchronizedList(mutableListOf<String>())
        FakeHttpServer { path, _, sock ->
            requests += path
            FakeHttpServer.respond(sock, 200, emptyMap(), if (path == "/manifest.json") manifest else data)
        }.use { srv ->
            val sourceId = store.addSource(SourceKind.GLOBAL_ENDPOINT, "b", "http://127.0.0.1:${srv.port}/manifest.json", "2027-01")
            store.putState(store.state(sourceId)!!.copy(bytesMonth = 1024L * 1024, monthKey = engine(GlobalSyncConfig(60, 1, true)).monthKey(clock)))
            val e = engine(GlobalSyncConfig(intervalMin = 60, budgetMb = 1, allowLocalHosts = true))
            assertEquals(GlobalSyncResult.Finished(GlobalSyncState.ERROR_RETRYABLE, "IDX-BUDGET"), e.sync(sourceId))
            assertEquals(listOf("/manifest.json"), requests.toList())
            assertTrue((store.state(sourceId)!!.nextCheckAt ?: 0) > clock)
            assertEquals(GlobalSyncResult.Finished(GlobalSyncState.IDLE, null), e.sync(sourceId, ignoreBudget = true))
            assertEquals(3, db.packs().total())
            assertEquals(1024L * 1024 + data.size, store.state(sourceId)!!.bytesMonth)
        }
    }

    @Test
    fun importedSnapshotBecomesAGlobalSnapshotSource() = runBlocking {
        val e = engine(GlobalSyncConfig(60, 0, false))
        val bytes = gzip(datasets["v3_full"]!!.toString().toByteArray())
        assertNull(e.importSnapshot("snap.json.gz") { bytes.inputStream() })
        val src = index.allSources().single()
        assertEquals(SourceKind.GLOBAL_SNAPSHOT.name, src.kind)
        assertEquals(4, src.packCount)
        assertEquals(3L, store.state(src.id)!!.installedVersion)
        // A delta or an invalid file does not create sources.
        assertEquals("IDX-FORMAT", e.importSnapshot("d.json") { datasets["v2_delta_base1"]!!.toString().byteInputStream() })
        assertEquals("IDX-FORMAT", e.importSnapshot("x.txt") { "not json".byteInputStream() })
        assertEquals(1, index.allSources().size)
    }
}
