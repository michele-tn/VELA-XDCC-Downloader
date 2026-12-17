package it.vela.xdcc.sources

import android.content.ContentResolver
import android.net.Uri
import it.vela.xdcc.data.IndexRepository
import it.vela.xdcc.data.SourceEntity
import it.vela.xdcc.data.SourceKind
import it.vela.xdcc.data.search.AnnounceParser
import it.vela.xdcc.data.search.PacklistParser
import it.vela.xdcc.data.search.ParsedPack
import it.vela.xdcc.irc.Direction
import it.vela.xdcc.irc.IrcEvent
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import java.io.IOException

/** Outcome of the last manual synchronization of a source. */
sealed interface SyncOutcome {
    data class Done(val packs: Int, val skipped: Int) : SyncOutcome
    data class Failed(val code: String) : SyncOutcome
}

/**
 * Feeds the local index from the user's sources:
 * packlist URL (on request), imported files and announcements in channels read
 * from the IRC traffic already received (no additional requests to bots).
 * Each synchronization is transactional per source (CONTRACTS §7).
 */
class SourceSync(
    private val scope: CoroutineScope,
    private val index: IndexRepository,
    private val resolver: ContentResolver,
) {
    private val _syncing = MutableStateFlow<Set<Long>>(emptySet())
    val syncing: StateFlow<Set<Long>> = _syncing.asStateFlow()
    private val _last = MutableStateFlow<Map<Long, SyncOutcome>>(emptyMap())
    val last: StateFlow<Map<Long, SyncOutcome>> = _last.asStateFlow()

    suspend fun syncUrl(sourceId: Long): SyncOutcome {
        val src = index.source(sourceId) ?: return SyncOutcome.Failed("IDX-SYNC")
        if (src.kind != SourceKind.PACKLIST_URL.name) return SyncOutcome.Failed("IDX-SYNC")
        return track(sourceId) {
            when (val r = withContext(Dispatchers.IO) { PacklistFetcher.fetch(src.url) }) {
                is FetchResult.Error -> fail(sourceId, r.code)
                is FetchResult.Ok -> ingestText(src, r.text)
            }
        }
    }

    /** Imports a file chosen with the system picker (SAF): one-time read. */
    suspend fun importFile(sourceId: Long, uri: Uri): SyncOutcome {
        val src = index.source(sourceId) ?: return SyncOutcome.Failed("IDX-SYNC")
        return track(sourceId) {
            val text = withContext(Dispatchers.IO) {
                try {
                    resolver.openInputStream(uri)?.use { input ->
                        val bytes = input.readNBytesCompat(PacklistFetcher.MAX_BYTES + 1)
                        if (bytes.size > PacklistFetcher.MAX_BYTES) null else PacklistFetcher.decode(bytes)
                    }
                } catch (e: IOException) {
                    null
                } catch (e: SecurityException) {
                    null
                }
            }
            if (text == null) fail(sourceId, "IDX-FILE") else ingestText(src, text)
        }
    }

    private suspend fun ingestText(src: SourceEntity, text: String): SyncOutcome {
        val parsed = withContext(Dispatchers.Default) { PacklistParser.parse(text) }
        if (parsed.packs.isEmpty()) return fail(src.id, "IDX-FORMAT")
        return try {
            val n = index.ingest(src.id, parsed.packs, src.bot.ifEmpty { null })
            SyncOutcome.Done(n, parsed.skippedLines)
        } catch (e: android.database.SQLException) {
            fail(src.id, "IDX-SYNC")
        }
    }

    private suspend fun fail(id: Long, code: String): SyncOutcome {
        index.markFailure(id, code)
        return SyncOutcome.Failed(code)
    }

    private suspend fun track(id: Long, block: suspend () -> SyncOutcome): SyncOutcome {
        _syncing.update { it + id }
        try {
            val r = block()
            _last.update { it + (id to r) }
            return r
        } finally {
            _syncing.update { it - id }
        }
    }

    // ------------------------------------------------------------ announcements

    private val announceSources = MutableStateFlow<List<SourceEntity>>(emptyList())
    private val pendingLock = Mutex()
    private val pending = HashMap<Long, MutableList<Pair<String, ParsedPack>>>()
    private var flushJob: Job? = null

    /** Updates the list of active "channel announcements" sources. */
    fun setSources(all: List<SourceEntity>) {
        announceSources.value = all.filter { it.enabled && it.kind == SourceKind.CHANNEL_ANNOUNCE.name }
    }

    /**
     * Line received on a connection: if it is a PRIVMSG/NOTICE in a channel
     * configured as an announcement source and the text is a pack, it queues it.
     * Written in blocks every [FLUSH_MS] (bots announce in bursts).
     */
    fun onTraffic(profileId: Long, ev: IrcEvent.Traffic) {
        if (ev.direction != Direction.IN) return
        val m = ev.message
        if (m.command != "PRIVMSG" && m.command != "NOTICE") return
        val target = m.params.firstOrNull() ?: return
        if (!target.startsWith("#") && !target.startsWith("&")) return
        val sender = m.prefix?.nick ?: return
        val text = m.trailing ?: return
        val src = announceSources.value.firstOrNull { it.profileId == profileId && it.channel.equals(target, ignoreCase = true) } ?: return
        val pack = AnnounceParser.parseLine(text) ?: return
        scope.launch {
            pendingLock.withLock {
                pending.getOrPut(src.id) { mutableListOf() } += sender to pack
                if (flushJob?.isActive != true) {
                    flushJob = scope.launch { delay(FLUSH_MS); flush() }
                }
            }
        }
    }

    private suspend fun flush() {
        val batch = pendingLock.withLock { HashMap(pending).also { pending.clear() } }
        for ((sourceId, items) in batch) {
            // The bot of each pack is the sender of the announcement.
            val byBot = items.groupBy({ it.first }, { it.second })
            try {
                for ((bot, packs) in byBot) index.ingest(sourceId, packs, bot)
            } catch (e: android.database.SQLException) {
                index.markFailure(sourceId, "IDX-SYNC")
            }
        }
    }

    companion object {
        const val FLUSH_MS = 3_000L
    }
}

/** Read with an explicit limit, without depending on the API level of InputStream.readNBytes. */
private fun java.io.InputStream.readNBytesCompat(limit: Long): ByteArray {
    val out = java.io.ByteArrayOutputStream()
    val buf = ByteArray(32 * 1024)
    while (out.size() < limit) {
        val n = read(buf, 0, minOf(buf.size.toLong(), limit - out.size()).toInt())
        if (n < 0) break
        out.write(buf, 0, n)
    }
    return out.toByteArray()
}
