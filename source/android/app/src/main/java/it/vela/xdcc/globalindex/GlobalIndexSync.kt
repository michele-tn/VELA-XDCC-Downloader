package it.vela.xdcc.globalindex

import android.database.SQLException
import it.vela.xdcc.Brand
import it.vela.xdcc.BuildConfig
import it.vela.xdcc.data.GlobalApplyException
import it.vela.xdcc.data.GlobalIndexStore
import it.vela.xdcc.data.GlobalSourceEntity
import it.vela.xdcc.data.GlobalSyncState
import it.vela.xdcc.data.SourceKind
import it.vela.xdcc.data.global.DataResult
import it.vela.xdcc.data.global.DataSummary
import it.vela.xdcc.data.global.GlobalIndexFormat
import it.vela.xdcc.data.global.GlobalManifest
import it.vela.xdcc.data.global.LimitExceededException
import it.vela.xdcc.data.global.LimitedInputStream
import it.vela.xdcc.data.global.ManifestResult
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.withContext
import java.io.BufferedInputStream
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.FileOutputStream
import java.io.IOException
import java.io.InputStream
import java.io.Reader
import java.net.URI
import java.net.URISyntaxException
import java.security.MessageDigest
import java.time.Instant
import java.time.ZoneId
import java.time.ZonedDateTime
import java.time.format.DateTimeFormatter
import java.time.format.DateTimeParseException
import java.util.Locale
import java.util.zip.GZIPInputStream
import kotlin.random.Random

/** Settings read at every synchronization. [intervalMin] 0 = manual; [budgetMb] 0 = no limit. */
data class GlobalSyncConfig(val intervalMin: Int, val budgetMb: Int, val allowLocalHosts: Boolean)

sealed interface GlobalSyncResult {
    /** Synchronization performed: final state and error code (null if succeeded or nothing new). */
    data class Finished(val state: GlobalSyncState, val error: String?) : GlobalSyncResult

    /** "Update now" during a synchronization in progress: declared no-op (CONTRACTS §11). */
    data object AlreadyRunning : GlobalSyncResult
}

/** Classified error: [final] = requires the user (ERROR_FINAL), otherwise retryable. */
private class SyncFailure(val code: String, val final: Boolean, val retryAfterMs: Long? = null) : Exception(code)

/**
 * Synchronization of the global index sources (M6_DESIGN §3,
 * CONTRACTS §11): CHECKING (conditional manifest request) →
 * DOWNLOADING (delta if applicable, otherwise full; staging in the
 * private area, resume with Range/If-Range, at most 3 attempts) → VALIDATING
 * (size, SHA-256, gzip by magic bytes with limits, schema, counts)
 * → APPLYING (one transaction, rollback on error). Only one
 * synchronization per source; backoff with jitter and respect for
 * Retry-After; monthly budget; copy of the last valid data.
 * Host: only the manifest's, http/https, local hosts blocked as for
 * DCC unless "allow local hosts".
 */
class GlobalIndexSync(
    private val store: GlobalIndexStore,
    private val baseDir: File,
    private val http: GlobalHttp,
    private val config: suspend () -> GlobalSyncConfig,
    /** true if the (resolved) host is allowed with the current setting. */
    private val hostAllowed: suspend (host: String, allowLocal: Boolean) -> Boolean,
    private val clock: () -> Long = System::currentTimeMillis,
    private val random: Random = Random.Default,
    private val zone: ZoneId = ZoneId.systemDefault(),
) {
    private val _running = MutableStateFlow<Set<Long>>(emptySet())
    val running: StateFlow<Set<Long>> = _running.asStateFlow()

    private fun tryBegin(id: Long): Boolean {
        var ok = false
        _running.update { if (id in it) it else { ok = true; it + id } }
        return ok
    }

    private fun end(id: Long) = _running.update { it - id }

    fun monthKey(atMs: Long): String = Instant.ofEpochMilli(atMs).atZone(zone).let { String.format(Locale.ROOT, "%04d-%02d", it.year, it.monthValue) }

    /** Monthly counter reset when the month changes (M6_DESIGN §3.4). */
    private fun rollMonth(s: GlobalSourceEntity): GlobalSourceEntity {
        val key = monthKey(clock())
        return if (s.monthKey == key) s else s.copy(monthKey = key, bytesMonth = 0, monthStartedAt = clock())
    }

    // ------------------------------------------------------------ scheduling

    private fun cadenceMs(intervalMin: Int): Long = maxOf(MIN_INTERVAL_MIN, intervalMin).toLong() * 60_000L

    private fun jitter(cadence: Long): Long {
        val j = minOf(10 * 60_000L, cadence / 6)
        return if (j <= 0) 0 else random.nextLong(-j, j + 1)
    }

    private fun nextAfterSuccess(cfg: GlobalSyncConfig): Long? {
        if (cfg.intervalMin == 0) return null
        val c = cadenceMs(cfg.intervalMin)
        return clock() + c + jitter(c)
    }

    /** max(Retry-After, min(cadence, 15 min × 2^(n−1))), capped at 24 h, plus jitter (never before Retry-After). */
    private fun nextAfterRetryable(cfg: GlobalSyncConfig, errorCount: Int, retryAfterMs: Long?): Long? {
        if (cfg.intervalMin == 0) return null
        val cadence = cadenceMs(cfg.intervalMin)
        val exp = 15 * 60_000L * (1L shl (errorCount - 1).coerceIn(0, 20))
        val base = minOf(maxOf(retryAfterMs ?: 0L, minOf(cadence, exp)), DAY_MS)
        val delay = maxOf(retryAfterMs ?: 0L, base + jitter(cadence))
        return clock() + delay
    }

    /** Endpoint sources to check now (periodic worker and recovery at startup). */
    suspend fun dueSources(): List<Long> {
        val cfg = config()
        if (cfg.intervalMin == 0) return emptyList()
        val t = clock()
        return store.states().filter { s ->
            s.manifestUrl.isNotEmpty() && s.state != GlobalSyncState.DISABLED.name && s.state != GlobalSyncState.ERROR_FINAL.name &&
                (s.nextCheckAt ?: ((s.lastCheckAt ?: 0L) + cadenceMs(cfg.intervalMin))) <= t
        }.map { it.sourceId }
    }

    suspend fun runDue() {
        for (id in dueSources()) sync(id)
    }

    // ------------------------------------------------------------ synchronization

    /** [ignoreBudget]: "Update now" confirmed by the user beyond the monthly limit. */
    suspend fun sync(sourceId: Long, ignoreBudget: Boolean = false): GlobalSyncResult {
        if (!tryBegin(sourceId)) return GlobalSyncResult.AlreadyRunning
        val dir = File(baseDir, sourceId.toString())
        val staging = File(dir, STAGING)
        try {
            val initial = store.state(sourceId) ?: return GlobalSyncResult.Finished(GlobalSyncState.ERROR_FINAL, "IDX-SYNC")
            if (initial.manifestUrl.isEmpty()) return GlobalSyncResult.Finished(GlobalSyncState.valueOf(initial.state), initial.lastError)
            val cfg = config()
            var st = rollMonth(initial)
            return try {
                withContext(Dispatchers.IO) { runSync(st, cfg, ignoreBudget, dir, staging) { st = it } }
            } catch (f: SyncFailure) {
                val n = st.errorCount + 1
                val failed = st.copy(
                    state = if (f.final) GlobalSyncState.ERROR_FINAL.name else GlobalSyncState.ERROR_RETRYABLE.name,
                    lastError = f.code, lastCheckAt = clock(), errorCount = n,
                    nextCheckAt = when {
                        f.final -> null
                        f.code == "IDX-BUDGET" -> nextMonthStart()
                        else -> nextAfterRetryable(cfg, n, f.retryAfterMs)
                    },
                )
                store.recordFailure(failed)
                GlobalSyncResult.Finished(GlobalSyncState.valueOf(failed.state), f.code)
            }
        } finally {
            staging.delete()
            end(sourceId)
        }
    }

    private suspend fun runSync(
        start: GlobalSourceEntity,
        cfg: GlobalSyncConfig,
        ignoreBudget: Boolean,
        dir: File,
        staging: File,
        track: (GlobalSourceEntity) -> Unit,
    ): GlobalSyncResult {
        var st = start
        suspend fun move(state: GlobalSyncState) {
            st = st.copy(state = state.name)
            track(st)
            store.putState(st)
        }
        move(GlobalSyncState.CHECKING)
        val headers = baseHeaders().toMutableMap()
        st.etag?.let { headers["If-None-Match"] = it }
        st.lastModified?.let { headers["If-Modified-Since"] = it }
        val (manifestText, etag, lastModified) = request(st.manifestUrl, st.manifestUrl, headers, cfg).use { resp ->
            when (resp.status) {
                304 -> {
                    val done = st.copy(state = GlobalSyncState.IDLE.name, lastCheckAt = clock(), lastError = null, errorCount = 0, nextCheckAt = nextAfterSuccess(cfg))
                    track(done)
                    store.recordUnchanged(done)
                    return GlobalSyncResult.Finished(GlobalSyncState.IDLE, null)
                }
                200 -> Triple(readManifest(resp.body ?: throw SyncFailure("IDX-SYNC", false)), resp.header("ETag"), resp.header("Last-Modified"))
                else -> throw statusFailure(resp)
            }
        }
        val manifest = when (val m = GlobalIndexFormat.parseManifest(manifestText, st.manifestUrl)) {
            is ManifestResult.Error -> throw SyncFailure(m.code, final = true)
            is ManifestResult.Ok -> m.manifest
        }
        st = st.copy(publisher = manifest.publisher, homepage = manifest.homepage)
        if (manifest.version == st.installedVersion) {
            val done = st.copy(
                state = GlobalSyncState.IDLE.name, etag = etag, lastModified = lastModified, lastCheckAt = clock(),
                lastError = null, errorCount = 0, nextCheckAt = nextAfterSuccess(cfg),
            )
            track(done)
            store.recordUnchanged(done)
            return GlobalSyncResult.Finished(GlobalSyncState.IDLE, null)
        }
        val delta = manifest.delta?.takeIf { st.installedVersion != null && it.baseVersion == st.installedVersion }
        val url = delta?.url ?: manifest.full.url
        val size = delta?.size ?: manifest.full.size
        val sha = delta?.sha256 ?: manifest.full.sha256
        if (delta == null && cfg.budgetMb > 0 && !ignoreBudget && st.bytesMonth + size > cfg.budgetMb.toLong() * MB) {
            throw SyncFailure("IDX-BUDGET", final = false)
        }

        move(GlobalSyncState.DOWNLOADING)
        dir.mkdirs()
        val transferred = try {
            download(url, st.manifestUrl, size, staging, cfg)
        } finally {
            // Downloaded bytes count toward the budget even if validation then fails.
            st = st.copy(bytesMonth = st.bytesMonth + staging.length().coerceAtLeast(0))
            track(st)
        }

        move(GlobalSyncState.VALIDATING)
        if (staging.length() != size) throw SyncFailure("IDX-HASH", final = false)
        if (sha256(staging) != sha) throw SyncFailure("IDX-HASH", final = false)
        val summary = validate(staging, manifest, delta != null, st.installedVersion)

        move(GlobalSyncState.APPLYING)
        val done = st.copy(
            state = GlobalSyncState.IDLE.name, installedVersion = manifest.version, etag = etag, lastModified = lastModified,
            lastCheckAt = clock(), nextCheckAt = nextAfterSuccess(cfg), errorCount = 0, bytesLast = transferred, lastError = null,
        )
        try {
            store.apply(st.sourceId, summary, { sink, names -> readStaged(staging) { r -> GlobalIndexFormat.readData(r, sink, names) } }, done)
        } catch (e: GlobalApplyException) {
            throw SyncFailure("IDX-SYNC", final = false)
        } catch (e: SQLException) {
            throw SyncFailure("IDX-SYNC", final = false)
        }
        track(done)
        keepLastGood(dir, staging)
        return GlobalSyncResult.Finished(GlobalSyncState.IDLE, null)
    }

    private fun baseHeaders(): Map<String, String> = mapOf(
        "User-Agent" to USER_AGENT,
        "Accept" to "application/json, application/gzip;q=0.9, */*;q=0.5",
    )

    private fun statusFailure(resp: HttpResponse): SyncFailure = when (resp.status) {
        401 -> SyncFailure("IDX-AUTH", final = true)
        403 -> SyncFailure("IDX-AUTH", final = false, retryAfterMs = parseRetryAfter(resp.header("Retry-After")))
        429 -> SyncFailure("IDX-RATE", final = false, retryAfterMs = parseRetryAfter(resp.header("Retry-After")))
        else -> SyncFailure("IDX-SYNC", final = false, retryAfterMs = parseRetryAfter(resp.header("Retry-After")))
    }

    /** Retry-After in seconds or as an HTTP date (RFC 9110 §10.2.3). */
    fun parseRetryAfter(v: String?): Long? {
        val s = v?.trim()?.ifEmpty { null } ?: return null
        s.toLongOrNull()?.let { return (it.coerceIn(0, 7 * 86_400L)) * 1000 }
        return try {
            (ZonedDateTime.parse(s, DateTimeFormatter.RFC_1123_DATE_TIME).toInstant().toEpochMilli() - clock()).coerceAtLeast(0)
        } catch (e: DateTimeParseException) {
            null
        }
    }

    /**
     * GET with a host check before every request and redirects followed
     * manually only to the same host as the manifest (at most 3).
     */
    private suspend fun request(url: String, manifestUrl: String, headers: Map<String, String>, cfg: GlobalSyncConfig): HttpResponse {
        val base = try {
            URI(manifestUrl)
        } catch (e: URISyntaxException) {
            throw SyncFailure("IDX-URL", final = true)
        }
        var current = url
        repeat(MAX_REDIRECTS + 1) {
            val host = try {
                URI(current).host
            } catch (e: URISyntaxException) {
                null
            } ?: throw SyncFailure("IDX-URL", final = true)
            if (!hostAllowed(host, cfg.allowLocalHosts)) throw SyncFailure("IDX-LOCAL", final = true)
            val resp = try {
                http.get(current, headers)
            } catch (e: IOException) {
                throw SyncFailure("IDX-SYNC", final = false)
            }
            if (resp.status !in REDIRECTS) return resp
            val location = resp.header("Location")
            resp.close()
            current = GlobalIndexFormat.resolveSameHost(URI(current), location)?.takeIf { URI(it).host.equals(base.host, ignoreCase = true) }
                ?: throw SyncFailure("IDX-URL", final = true)
        }
        throw SyncFailure("IDX-URL", final = true)
    }

    private fun readManifest(body: InputStream): String {
        val raw = ByteArrayOutputStream()
        val buf = ByteArray(16 * 1024)
        try {
            while (true) {
                val n = body.read(buf)
                if (n < 0) break
                raw.write(buf, 0, n)
                if (raw.size() > GlobalIndexFormat.MAX_MANIFEST_BYTES) throw SyncFailure("IDX-SIZE", final = true)
            }
        } catch (e: IOException) {
            throw SyncFailure("IDX-SYNC", final = false)
        }
        val bytes = raw.toByteArray()
        return try {
            decoded(bytes.inputStream(), GlobalIndexFormat.MAX_MANIFEST_BYTES).use { it.readText() }
        } catch (e: LimitExceededException) {
            throw SyncFailure("IDX-SIZE", final = true)
        } catch (e: IOException) {
            throw SyncFailure("IDX-FORMAT", final = true)
        }
    }

    /**
     * Download into staging. Interrupted connection (exception or fewer bytes than
     * expected): if the server declared `Accept-Ranges: bytes` or an ETag, it
     * resumes with `Range: bytes=N-` and `If-Range`; 206 → append, 200 → start over.
     * Returns the bytes transferred over the network.
     */
    private suspend fun download(url: String, manifestUrl: String, expected: Long, staging: File, cfg: GlobalSyncConfig): Long {
        staging.delete()
        var transferred = 0L
        var validator: String? = null
        var resumable = false
        for (attempt in 1..MAX_ATTEMPTS) {
            val offset = staging.length()
            val headers = baseHeaders().toMutableMap()
            if (offset > 0 && resumable) {
                headers["Range"] = "bytes=$offset-"
                validator?.let { headers["If-Range"] = it }
            }
            val resp = try {
                request(url, manifestUrl, headers, cfg)
            } catch (f: SyncFailure) {
                if (f.code == "IDX-SYNC" && attempt < MAX_ATTEMPTS) continue
                throw f
            }
            resp.use {
                val append = when (resp.status) {
                    206 -> offset > 0 && resumable
                    200 -> false
                    else -> throw statusFailure(resp)
                }
                if (resp.status == 206 && !append) throw SyncFailure("IDX-SYNC", final = false)
                if (resp.status == 200) {
                    validator = resp.header("ETag") ?: resp.header("Last-Modified")
                    resumable = resp.header("Accept-Ranges").equals("bytes", ignoreCase = true) || resp.header("ETag") != null
                }
                val body = resp.body ?: throw SyncFailure("IDX-SYNC", final = false)
                try {
                    FileOutputStream(staging, append).use { out ->
                        val buf = ByteArray(64 * 1024)
                        while (true) {
                            val n = body.read(buf)
                            if (n < 0) break
                            out.write(buf, 0, n)
                            transferred += n
                            // The server cannot send more than declared: beyond that, validation will fail (IDX-HASH).
                            if (staging.length() > expected) break
                        }
                    }
                } catch (e: IOException) {
                    // Interruption: retry (with Range if possible) within the 3 attempts.
                }
            }
            if (staging.length() >= expected) return transferred
        }
        throw SyncFailure("IDX-SYNC", final = false)
    }

    private fun sha256(f: File): String {
        val md = MessageDigest.getInstance("SHA-256")
        f.inputStream().use { input ->
            val buf = ByteArray(64 * 1024)
            while (true) {
                val n = input.read(buf)
                if (n < 0) break
                md.update(buf, 0, n)
            }
        }
        return md.digest().joinToString("") { String.format(Locale.ROOT, "%02x", it) }
    }

    /** gzip recognized by the magic bytes 1F 8B (never by extension), with a limit on decompressed bytes. */
    private fun decoded(input: InputStream, limit: Long): Reader {
        val b = BufferedInputStream(input)
        b.mark(2)
        val m0 = b.read()
        val m1 = b.read()
        b.reset()
        val raw: InputStream = if (m0 == 0x1F && m1 == 0x8B) GZIPInputStream(b) else b
        return LimitedInputStream(raw, limit).reader(Charsets.UTF_8)
    }

    private suspend fun readStaged(f: File, block: suspend (Reader) -> DataResult): DataResult = try {
        decoded(f.inputStream(), GlobalIndexFormat.MAX_DECOMPRESSED_BYTES).use { block(it) }
    } catch (e: IOException) {
        DataResult.Error("IDX-FORMAT", e.javaClass.simpleName)
    }

    /** First pass: structure, schema, limits, discarded-records threshold, manifest counts, versions. */
    private suspend fun validate(f: File, m: GlobalManifest, isDelta: Boolean, installed: Long?): DataSummary {
        val s = when (val r = readStaged(f) { GlobalIndexFormat.readData(it) }) {
            is DataResult.Error -> throw SyncFailure(r.code, final = r.code == "IDX-SCHEMA")
            is DataResult.Ok -> r.summary
        }
        val ok = s.version == m.version && s.isDelta == isDelta && if (isDelta) {
            s.baseVersion == installed &&
                (m.delta?.upserts?.let { it == s.packEntries.toLong() } ?: true) &&
                (m.delta?.deletes?.let { it == s.deleteEntries.toLong() } ?: true)
        } else {
            m.full.packs?.let { it == s.packEntries.toLong() } ?: true
        }
        if (!ok) throw SyncFailure("IDX-FORMAT", final = false)
        return s
    }

    /** Last valid data kept in `global/<id>/last-good.json[.gz]` for manual restore. */
    private fun keepLastGood(dir: File, staging: File) {
        val gz = staging.inputStream().use { it.read() == 0x1F && it.read() == 0x8B }
        File(dir, LAST_GOOD).delete()
        File(dir, "$LAST_GOOD.gz").delete()
        staging.renameTo(File(dir, if (gz) "$LAST_GOOD.gz" else LAST_GOOD))
    }

    private fun nextMonthStart(): Long =
        Instant.ofEpochMilli(clock()).atZone(zone).toLocalDate().withDayOfMonth(1).plusMonths(1).atStartOfDay(zone).toInstant().toEpochMilli()

    // ------------------------------------------------------------ import

    /**
     * Manual import of a full snapshot (M6_DESIGN §3.8): same
     * VALIDATING/APPLYING phases, without hash (no manifest next to the file:
     * the system picker gives access only to the chosen file). Creates a
     * `GLOBAL_SNAPSHOT` source only if the file is valid. Returns the error
     * code or null.
     */
    suspend fun importSnapshot(label: String, open: () -> InputStream?): String? = withContext(Dispatchers.IO) {
        baseDir.mkdirs()
        val staging = File(baseDir, "import-${clock()}.part")
        try {
            try {
                val input = open() ?: return@withContext "IDX-FILE"
                input.use { src ->
                    FileOutputStream(staging).use { out ->
                        val buf = ByteArray(64 * 1024)
                        var total = 0L
                        while (true) {
                            val n = src.read(buf)
                            if (n < 0) break
                            total += n
                            if (total > GlobalIndexFormat.MAX_DECOMPRESSED_BYTES) return@withContext "IDX-SIZE"
                            out.write(buf, 0, n)
                        }
                    }
                }
            } catch (e: IOException) {
                return@withContext "IDX-FILE"
            } catch (e: SecurityException) {
                return@withContext "IDX-FILE"
            }
            val summary = when (val r = readStaged(staging) { GlobalIndexFormat.readData(it) }) {
                is DataResult.Error -> return@withContext r.code
                is DataResult.Ok -> r.summary
            }
            // A delta has no installed base in a new source.
            if (summary.isDelta) return@withContext "IDX-FORMAT"
            val id = store.addSource(SourceKind.GLOBAL_SNAPSHOT, label, "", monthKey(clock()))
            val st = store.state(id) ?: return@withContext "IDX-SYNC"
            val done = st.copy(installedVersion = summary.version, lastCheckAt = clock(), bytesLast = staging.length())
            try {
                store.apply(id, summary, { sink, names -> readStaged(staging) { r -> GlobalIndexFormat.readData(r, sink, names) } }, done)
            } catch (e: GlobalApplyException) {
                store.deleteSource(id)
                return@withContext "IDX-SYNC"
            } catch (e: SQLException) {
                store.deleteSource(id)
                return@withContext "IDX-SYNC"
            }
            val dir = File(baseDir, id.toString()).apply { mkdirs() }
            keepLastGood(dir, staging)
            null
        } finally {
            staging.delete()
        }
    }

    /** Files of a removed source. */
    fun deleteFiles(sourceId: Long) {
        File(baseDir, sourceId.toString()).deleteRecursively()
    }

    fun deleteAllFiles() {
        baseDir.deleteRecursively()
    }

    companion object {
        const val MIN_INTERVAL_MIN = 15
        const val MAX_ATTEMPTS = 3
        const val MAX_REDIRECTS = 3
        const val DAY_MS = 24L * 60 * 60 * 1000
        private const val MB = 1024L * 1024
        private const val STAGING = "staging.part"
        private const val LAST_GOOD = "last-good.json"
        private val REDIRECTS = setOf(301, 302, 303, 307, 308)

        /** Honest User-Agent (M6_DESIGN §3.1): name, version, nature of the client, project contact. */
        val USER_AGENT: String = "${Brand.NAME}/${BuildConfig.VERSION_NAME} (XDCC client; +https://github.com/michele-tn)"
    }
}
