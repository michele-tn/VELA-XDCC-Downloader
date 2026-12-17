package it.vela.xdcc.data.global

import android.util.JsonReader
import android.util.JsonToken
import it.vela.xdcc.data.ServerProfileValidator
import kotlinx.serialization.SerializationException
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.longOrNull
import java.io.IOException
import java.io.InputStream
import java.io.Reader
import java.net.URI
import java.net.URISyntaxException
import java.time.Instant
import java.time.format.DateTimeParseException

/** "full" entry of the manifest: `size` and `sha256` over the transferred bytes (compressed if gzip). */
data class FullEntry(val url: String, val sha256: String, val size: Long, val packs: Long?)

data class DeltaEntry(
    val url: String,
    val baseVersion: Long,
    val sha256: String,
    val size: Long,
    val upserts: Long?,
    val deletes: Long?,
)

data class GlobalManifest(
    val version: Long,
    val publisher: String?,
    val homepage: String?,
    val full: FullEntry,
    val delta: DeltaEntry?,
)

sealed interface ManifestResult {
    data class Ok(val manifest: GlobalManifest) : ManifestResult
    data class Error(val code: String, val detail: String) : ManifestResult
}

data class FeedChannel(val name: String, val removed: Boolean)
data class FeedNetwork(val name: String, val host: String, val port: Int, val tls: Boolean, val channels: List<FeedChannel>)
data class FeedPack(
    val network: String,
    val channel: String,
    val bot: String,
    val pack: Int,
    val name: String,
    val size: Long?,
    val gets: Int?,
    val lastSeenMs: Long?,
)
data class FeedDelete(val network: String, val channel: String, val bot: String, val pack: Int)

/**
 * Summary of a valid data document. [packs]/[deletes] = valid records;
 * [packEntries]/[deleteEntries] = array length (manifest
 * counts, M6_DESIGN §2); [skipped] = discarded records (delta deletes only).
 */
data class DataSummary(
    val version: Long,
    val type: String,
    val baseVersion: Long?,
    val networks: List<FeedNetwork>,
    val packs: Int,
    val packEntries: Int,
    val deletes: Int,
    val deleteEntries: Int,
    val skipped: Int,
) {
    val isDelta: Boolean get() = type == GlobalIndexFormat.TYPE_DELTA
    val channelCount: Int get() = networks.sumOf { it.channels.size }
}

sealed interface DataResult {
    data class Ok(val summary: DataSummary) : DataResult
    data class Error(val code: String, val detail: String) : DataResult
}

/** Receives the valid records during streaming read (applied within the index transaction). */
interface DataSink {
    suspend fun pack(p: FeedPack)
    suspend fun delete(d: FeedDelete)
}

/** Anti-bomb limit exceeded during reading (M6_DESIGN §2): code `IDX-SIZE`. */
class LimitExceededException(message: String) : IOException(message)

/** Stream that stops after [limit] bytes read (decompressed data ≤ 1 GiB). */
class LimitedInputStream(private val inner: InputStream, private val limit: Long) : InputStream() {
    private var count = 0L

    private fun add(n: Int): Int {
        if (n > 0) {
            count += n
            if (count > limit) throw LimitExceededException("more than $limit bytes")
        }
        return n
    }

    override fun read(): Int {
        val b = inner.read()
        if (b >= 0) add(1)
        return b
    }

    override fun read(b: ByteArray, off: Int, len: Int): Int = add(inner.read(b, off, len))
    override fun close() = inner.close()
}

/**
 * Open format "VELA Global Index" v1 (M6_DESIGN §2), defined by VELA.
 * Small manifest: JSON tree (kotlinx.serialization). Data: streaming
 * read with `android.util.JsonReader` (public Android API, signature
 * verified against android.jar API 37), so snapshots of millions of packs
 * never sit entirely in memory. Codes: `IDX-FORMAT`, `IDX-SCHEMA`,
 * `IDX-URL`, `IDX-SIZE`.
 */
object GlobalIndexFormat {
    const val MANIFEST_FORMAT = "vela-global-index-manifest"
    const val DATA_FORMAT = "vela-global-index-data"
    const val SCHEMA = 1
    const val TYPE_FULL = "full"
    const val TYPE_DELTA = "delta"

    const val MAX_MANIFEST_BYTES = 1L shl 20
    const val MAX_DECOMPRESSED_BYTES = 1L shl 30
    const val MAX_PACKS = 5_000_000
    const val MAX_NETWORKS = 1_000
    const val MAX_CHANNELS_PER_NETWORK = 10_000
    const val MAX_STRING = 512
    /** Distinct network names cited by the packs (each must be declared in `networks`). */
    private const val MAX_REFERENCED_NETWORKS = 10_000

    private val json = Json { ignoreUnknownKeys = true }
    private val sha256Hex = Regex("^[0-9a-fA-F]{64}$")

    // ------------------------------------------------------------ manifest

    fun parseManifest(text: String, manifestUrl: String): ManifestResult {
        val root = try {
            json.parseToJsonElement(text) as? JsonObject
        } catch (e: SerializationException) {
            null
        } ?: return ManifestResult.Error("IDX-FORMAT", "not a JSON object")
        if (root.str("format") != MANIFEST_FORMAT) return ManifestResult.Error("IDX-FORMAT", "format")
        val schema = root.long("schema") ?: return ManifestResult.Error("IDX-FORMAT", "schema missing")
        if (schema != SCHEMA.toLong()) return ManifestResult.Error("IDX-SCHEMA", "schema $schema")
        val version = root.long("version")?.takeIf { it >= 0 } ?: return ManifestResult.Error("IDX-FORMAT", "version")
        val base = try {
            URI(manifestUrl)
        } catch (e: URISyntaxException) {
            return ManifestResult.Error("IDX-URL", "manifest url")
        }
        val fullObj = root["full"] as? JsonObject ?: return ManifestResult.Error("IDX-FORMAT", "full missing")
        val fullUrl = resolveSameHost(base, fullObj.str("url")) ?: return ManifestResult.Error("IDX-URL", "full url")
        val fullSha = fullObj.str("sha256")?.takeIf { sha256Hex.matches(it) } ?: return ManifestResult.Error("IDX-FORMAT", "full sha256")
        val fullSize = fullObj.long("size")?.takeIf { it >= 0 } ?: return ManifestResult.Error("IDX-FORMAT", "full size")
        val full = FullEntry(fullUrl, fullSha.lowercase(), fullSize, fullObj.long("packs"))
        val delta = when (val d = root["delta"]) {
            null, is JsonNull -> null
            is JsonObject -> {
                val url = resolveSameHost(base, d.str("url")) ?: return ManifestResult.Error("IDX-URL", "delta url")
                val sha = d.str("sha256")?.takeIf { sha256Hex.matches(it) } ?: return ManifestResult.Error("IDX-FORMAT", "delta sha256")
                val size = d.long("size")?.takeIf { it >= 0 } ?: return ManifestResult.Error("IDX-FORMAT", "delta size")
                val baseVersion = d.long("base_version") ?: return ManifestResult.Error("IDX-FORMAT", "delta base_version")
                DeltaEntry(url, baseVersion, sha.lowercase(), size, d.long("upserts"), d.long("deletes"))
            }
            else -> return ManifestResult.Error("IDX-FORMAT", "delta")
        }
        return ManifestResult.Ok(
            GlobalManifest(version, root.str("publisher")?.take(MAX_STRING), root.str("homepage")?.take(MAX_STRING), full, delta),
        )
    }

    /**
     * Resolves [ref] against the manifest URL; accepts only http/https and
     * the same host as the manifest (anti-SSRF, M6_DESIGN §2). null = rejected.
     */
    fun resolveSameHost(base: URI, ref: String?): String? {
        if (ref.isNullOrBlank()) return null
        return try {
            val u = base.resolve(URI(ref.trim()))
            val scheme = u.scheme?.lowercase()
            if ((scheme != "http" && scheme != "https") || u.host.isNullOrEmpty()) null
            else if (!u.host.equals(base.host, ignoreCase = true)) null
            else u.toString()
        } catch (e: URISyntaxException) {
            null
        } catch (e: IllegalArgumentException) {
            null
        }
    }

    private fun JsonObject.str(key: String): String? = (this[key] as? JsonPrimitive)?.takeIf { it.isString }?.content
    private fun JsonObject.long(key: String): Long? = (this[key] as? JsonPrimitive)?.takeIf { !it.isString }?.longOrNull

    // ------------------------------------------------------------ data

    /**
     * Reads a data document. With [declaredNetworks] (lowercase names, from the
     * first pass) packs of undeclared networks do not reach [sink];
     * without it, network verification happens at the end of reading (counts only).
     */
    suspend fun readData(reader: Reader, sink: DataSink? = null, declaredNetworks: Set<String>? = null): DataResult {
        val r = JsonReader(reader)
        return try {
            readDocument(r, sink, declaredNetworks)
        } catch (e: LimitExceededException) {
            DataResult.Error("IDX-SIZE", e.message.orEmpty())
        } catch (e: IOException) {
            DataResult.Error("IDX-FORMAT", e.javaClass.simpleName)
        } catch (e: IllegalStateException) {
            DataResult.Error("IDX-FORMAT", "structure")
        } catch (e: NumberFormatException) {
            DataResult.Error("IDX-FORMAT", "number")
        }
    }

    private class Counters {
        var packEntries = 0
        var packValid = 0
        var deleteEntries = 0
        var deleteValid = 0
        val byNetwork = HashMap<String, Int>()
    }

    private suspend fun readDocument(r: JsonReader, sink: DataSink?, declared: Set<String>?): DataResult {
        var format: String? = null
        var schema: Long? = null
        var version: Long? = null
        var type: String? = null
        var baseVersion: Long? = null
        var networks: List<FeedNetwork> = emptyList()
        val c = Counters()
        if (r.peek() != JsonToken.BEGIN_OBJECT) return DataResult.Error("IDX-FORMAT", "not an object")
        r.beginObject()
        while (r.hasNext()) {
            when (r.nextName()) {
                "format" -> {
                    format = readString(r)
                    if (format != DATA_FORMAT) return DataResult.Error("IDX-FORMAT", "format")
                }
                "schema" -> {
                    schema = readLong(r) ?: return DataResult.Error("IDX-FORMAT", "schema")
                    if (schema != SCHEMA.toLong()) return DataResult.Error("IDX-SCHEMA", "schema $schema")
                }
                "version" -> version = readLong(r)
                "type" -> type = readString(r)
                "base_version" -> baseVersion = readLong(r)
                "networks" -> networks = readNetworks(r) ?: return DataResult.Error("IDX-SIZE", "networks/channels")
                "packs" -> readPacks(r, sink, declared, c)
                "deletes" -> readDeletes(r, sink, c)
                else -> r.skipValue()
            }
        }
        r.endObject()
        if (r.peek() != JsonToken.END_DOCUMENT) return DataResult.Error("IDX-FORMAT", "trailing data")
        if (format == null || schema == null) return DataResult.Error("IDX-FORMAT", "format/schema missing")
        val v = version?.takeIf { it >= 0 } ?: return DataResult.Error("IDX-FORMAT", "version")
        if (type != TYPE_FULL && type != TYPE_DELTA) return DataResult.Error("IDX-FORMAT", "type")
        val delta = type == TYPE_DELTA
        if (delta && baseVersion == null) return DataResult.Error("IDX-FORMAT", "delta without base_version")
        // Packs of networks not declared in `networks`: without a host they cannot be downloaded, so they are invalid.
        val names = networks.map { it.name.lowercase() }.toSet()
        val undeclared = if (declared != null) 0 else c.byNetwork.filterKeys { it !in names }.values.sum()
        val validPacks = c.packValid - undeclared
        val total = c.packEntries + if (delta) c.deleteEntries else 0
        val skipped = (c.packEntries - validPacks) + if (delta) c.deleteEntries - c.deleteValid else 0
        // More than 10% of records discarded: unreliable data, nothing is applied (M6_DESIGN §2).
        if (skipped.toLong() * 10 > total) return DataResult.Error("IDX-FORMAT", "$skipped of $total records invalid")
        return DataResult.Ok(
            DataSummary(
                version = v, type = type, baseVersion = if (delta) baseVersion else null, networks = networks,
                packs = validPacks, packEntries = c.packEntries,
                deletes = if (delta) c.deleteValid else 0, deleteEntries = if (delta) c.deleteEntries else 0,
                skipped = skipped,
            ),
        )
    }

    /** null if beyond the limits of networks or channels per network. */
    private fun readNetworks(r: JsonReader): List<FeedNetwork>? {
        if (r.peek() != JsonToken.BEGIN_ARRAY) {
            r.skipValue()
            return emptyList()
        }
        val out = ArrayList<FeedNetwork>()
        var count = 0
        r.beginArray()
        while (r.hasNext()) {
            if (++count > MAX_NETWORKS) return null
            if (r.peek() != JsonToken.BEGIN_OBJECT) {
                r.skipValue()
                continue
            }
            var name: String? = null
            var host: String? = null
            var port: Long? = null
            var tls: Boolean? = null
            val channels = LinkedHashMap<String, FeedChannel>()
            var tooMany = false
            r.beginObject()
            while (r.hasNext()) {
                when (r.nextName()) {
                    "name" -> name = readString(r)
                    "host" -> host = readString(r)
                    "port" -> port = readLong(r)
                    "tls" -> tls = readBool(r)
                    "channels" -> {
                        if (r.peek() != JsonToken.BEGIN_ARRAY) {
                            r.skipValue()
                        } else {
                            var n = 0
                            r.beginArray()
                            while (r.hasNext()) {
                                if (++n > MAX_CHANNELS_PER_NETWORK) tooMany = true
                                readChannel(r)?.let { if (!tooMany) channels[asciiLower(it.name)] = it }
                            }
                            r.endArray()
                        }
                    }
                    else -> r.skipValue()
                }
            }
            r.endObject()
            if (tooMany) return null
            val h = host?.trim()
            val nm = name?.trim()
            // Network without a usable name or host: ignored (it is not a pack record).
            if (nm.isNullOrEmpty() || h.isNullOrEmpty() || !ServerProfileValidator.isValidHost(h)) continue
            val useTls = tls ?: false
            val p = port?.takeIf { it in 1..65535 }?.toInt() ?: if (useTls) 6697 else 6667
            out += FeedNetwork(nm, h, p, useTls, channels.values.toList())
        }
        r.endArray()
        return out
    }

    private fun readChannel(r: JsonReader): FeedChannel? {
        if (r.peek() != JsonToken.BEGIN_OBJECT) {
            r.skipValue()
            return null
        }
        var name: String? = null
        var removed = false
        r.beginObject()
        while (r.hasNext()) {
            when (r.nextName()) {
                "name" -> name = readString(r)
                "removed" -> removed = readBool(r) ?: false
                else -> r.skipValue()
            }
        }
        r.endObject()
        val n = name?.trim()
        return if (n.isNullOrEmpty()) null else FeedChannel(n, removed)
    }

    private suspend fun readPacks(r: JsonReader, sink: DataSink?, declared: Set<String>?, c: Counters) {
        if (r.peek() != JsonToken.BEGIN_ARRAY) {
            r.skipValue()
            return
        }
        r.beginArray()
        while (r.hasNext()) {
            if (++c.packEntries > MAX_PACKS) throw LimitExceededException("more than $MAX_PACKS packs")
            val p = readPack(r) ?: continue
            val key = p.network.lowercase()
            if (declared != null) {
                if (key !in declared) continue
            } else {
                if (c.byNetwork.size >= MAX_REFERENCED_NETWORKS && key !in c.byNetwork) throw LimitExceededException("networks referenced")
                c.byNetwork[key] = (c.byNetwork[key] ?: 0) + 1
            }
            c.packValid++
            sink?.pack(p)
        }
        r.endArray()
    }

    private fun readPack(r: JsonReader): FeedPack? {
        if (r.peek() != JsonToken.BEGIN_OBJECT) {
            r.skipValue()
            return null
        }
        var network: String? = null
        var channel: String? = null
        var bot: String? = null
        var pack: Long? = null
        var name: String? = null
        var size: Long? = null
        var gets: Long? = null
        var lastSeen: String? = null
        r.beginObject()
        while (r.hasNext()) {
            when (r.nextName()) {
                "network" -> network = readString(r)
                "channel" -> channel = readString(r)
                "bot" -> bot = readString(r)
                "pack" -> pack = readLong(r)
                "name" -> name = readString(r)
                "size" -> size = readLong(r)
                "gets" -> gets = readLong(r)
                "last_seen" -> lastSeen = readString(r)
                else -> r.skipValue()
            }
        }
        r.endObject()
        val nw = network?.trim().orEmpty()
        val ch = channel?.trim().orEmpty()
        val bt = bot?.trim().orEmpty()
        val nm = name?.trim().orEmpty()
        val num = pack?.takeIf { it in 1..Int.MAX_VALUE.toLong() } ?: return null
        if (nw.isEmpty() || ch.isEmpty() || bt.isEmpty() || nm.isEmpty()) return null
        return FeedPack(
            network = nw, channel = ch, bot = bt, pack = num.toInt(), name = nm,
            size = size?.takeIf { it >= 0 },
            gets = gets?.takeIf { it in 0..Int.MAX_VALUE.toLong() }?.toInt(),
            lastSeenMs = lastSeen?.let { parseInstant(it) },
        )
    }

    private suspend fun readDeletes(r: JsonReader, sink: DataSink?, c: Counters) {
        if (r.peek() != JsonToken.BEGIN_ARRAY) {
            r.skipValue()
            return
        }
        r.beginArray()
        while (r.hasNext()) {
            if (++c.deleteEntries > MAX_PACKS) throw LimitExceededException("more than $MAX_PACKS deletes")
            if (r.peek() != JsonToken.BEGIN_OBJECT) {
                r.skipValue()
                continue
            }
            var network: String? = null
            var channel: String? = null
            var bot: String? = null
            var pack: Long? = null
            r.beginObject()
            while (r.hasNext()) {
                when (r.nextName()) {
                    "network" -> network = readString(r)
                    "channel" -> channel = readString(r)
                    "bot" -> bot = readString(r)
                    "pack" -> pack = readLong(r)
                    else -> r.skipValue()
                }
            }
            r.endObject()
            val nw = network?.trim().orEmpty()
            val ch = channel?.trim().orEmpty()
            val bt = bot?.trim().orEmpty()
            val num = pack?.takeIf { it in 1..Int.MAX_VALUE.toLong() }
            if (nw.isEmpty() || ch.isEmpty() || bt.isEmpty() || num == null) continue
            c.deleteValid++
            sink?.delete(FeedDelete(nw, ch, bt, num.toInt()))
        }
        r.endArray()
    }

    /** JSON string truncated to [MAX_STRING] characters; other types → null (value consumed). */
    private fun readString(r: JsonReader): String? = when (r.peek()) {
        JsonToken.STRING -> r.nextString().let { if (it.length > MAX_STRING) it.take(MAX_STRING) else it }
        JsonToken.NULL -> { r.nextNull(); null }
        else -> { r.skipValue(); null }
    }

    /** Only integer JSON numbers; read as text so the value is not left unconsumed on error. */
    private fun readLong(r: JsonReader): Long? = when (r.peek()) {
        JsonToken.NUMBER -> r.nextString().let { s -> s.toLongOrNull() ?: s.toDoubleOrNull()?.takeIf { d -> d == Math.floor(d) && kotlin.math.abs(d) < 9.0e15 }?.toLong() }
        JsonToken.NULL -> { r.nextNull(); null }
        else -> { r.skipValue(); null }
    }

    private fun readBool(r: JsonReader): Boolean? = when (r.peek()) {
        JsonToken.BOOLEAN -> r.nextBoolean()
        JsonToken.NULL -> { r.nextNull(); null }
        else -> { r.skipValue(); null }
    }

    private fun parseInstant(s: String): Long? = try {
        Instant.parse(s).toEpochMilli()
    } catch (e: DateTimeParseException) {
        null
    }

    /** ASCII-only lowercase: consistent with SQLite's lower() and with IRC channel comparison. */
    fun asciiLower(s: String): String {
        val chars = s.toCharArray()
        for (i in chars.indices) if (chars[i] in 'A'..'Z') chars[i] = chars[i] + 32
        return String(chars)
    }
}
