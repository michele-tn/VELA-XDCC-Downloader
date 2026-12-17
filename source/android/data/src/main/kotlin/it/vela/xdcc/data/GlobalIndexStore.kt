package it.vela.xdcc.data

import androidx.room.withTransaction
import it.vela.xdcc.data.global.DataResult
import it.vela.xdcc.data.global.DataSink
import it.vela.xdcc.data.global.DataSummary
import it.vela.xdcc.data.global.FeedDelete
import it.vela.xdcc.data.global.FeedNetwork
import it.vela.xdcc.data.global.FeedPack
import it.vela.xdcc.data.global.GlobalIndexFormat
import it.vela.xdcc.data.search.FileClassifier
import kotlinx.coroutines.flow.Flow

/** Error during apply: the transaction is rolled back and the previous index stays intact. */
class GlobalApplyException(val code: String) : Exception(code)

/**
 * Persistence of global index sources (M6_DESIGN §3, §4):
 * transactional apply of full/delta with `profile_id =
 * -directory_network_id`, directory updated in the same transaction,
 * synchronization state per source.
 */
class GlobalIndexStore(
    private val db: VelaDatabase,
    private val directory: DirectoryRepository,
    private val now: () -> Long = System::currentTimeMillis,
) {
    private val packs = db.packs()
    private val sources = db.sources()
    private val globals = db.globalSources()

    fun observeStates(): Flow<List<GlobalSourceEntity>> = globals.observeAll()
    suspend fun states(): List<GlobalSourceEntity> = globals.all()
    suspend fun state(sourceId: Long): GlobalSourceEntity? = globals.get(sourceId)
    suspend fun putState(s: GlobalSourceEntity) = globals.put(s)
    suspend fun resetInterrupted() = globals.resetInterrupted()

    /** New global source (user-configured endpoint or imported snapshot). */
    suspend fun addSource(kind: SourceKind, label: String, manifestUrl: String, monthKey: String): Long = db.withTransaction {
        require(kind.isGlobal)
        val t = now()
        val id = sources.insert(SourceEntity(0, kind.name, 0, "", "", "", manifestUrl, label, true, t, null, null, null, 0))
        globals.put(
            GlobalSourceEntity(
                sourceId = id, manifestUrl = manifestUrl, publisher = null, homepage = null, state = GlobalSyncState.IDLE.name,
                installedVersion = null, etag = null, lastModified = null, lastCheckAt = null, nextCheckAt = null, errorCount = 0,
                bytesLast = 0, bytesMonth = 0, monthKey = monthKey, monthStartedAt = t, lastError = null,
            ),
        )
        id
    }

    /** Failure also recorded on the source (last error), without touching the packs. */
    suspend fun recordFailure(state: GlobalSourceEntity) = db.withTransaction {
        globals.put(state)
        sources.get(state.sourceId)?.let { sources.update(it.copy(lastAttemptAt = now(), lastError = state.lastError)) }
    }

    /** Check with nothing new (304 or same version): only the state is updated. */
    suspend fun recordUnchanged(state: GlobalSourceEntity) = db.withTransaction {
        globals.put(state)
        sources.get(state.sourceId)?.let { sources.update(it.copy(lastAttemptAt = now(), lastError = null)) }
    }

    /**
     * Applies an already validated document ([summary]) in **one** transaction:
     * full = complete replacement of the source's packs, delta = upsert +
     * delete. [replay] re-reads the file passing the records to the sink. Any
     * error rolls everything back ([GlobalApplyException]). After success it writes
     * [onSuccess] and updates the source. Returns the number of packs of the source.
     */
    suspend fun apply(
        sourceId: Long,
        summary: DataSummary,
        replay: suspend (DataSink, Set<String>) -> DataResult,
        onSuccess: GlobalSourceEntity,
    ): Int = db.withTransaction {
        val src = sources.get(sourceId) ?: throw GlobalApplyException("IDX-SYNC")
        val t = now()
        val netIds = directory.applyFeedNetworks(summary.networks, full = !summary.isDelta)
        if (!summary.isDelta) packs.deleteForSource(sourceId)
        val batch = ArrayList<PackEntity>(BATCH)
        suspend fun flush() = upsert(batch)
        val sink = object : DataSink {
            override suspend fun pack(p: FeedPack) {
                val net = netIds[p.network.lowercase()] ?: return
                batch += packEntity(sourceId, -net, p, t)
                if (batch.size >= BATCH) flush()
            }

            override suspend fun delete(d: FeedDelete) {
                if (!summary.isDelta) return
                flush()
                val net = netIds[d.network.lowercase()] ?: directory.networkIdByName(d.network) ?: return
                packs.deleteGlobal(sourceId, -net, GlobalIndexFormat.asciiLower(d.channel), d.bot.lowercase(), d.pack)
            }
        }
        val replayed = replay(sink, netIds.keys)
        if (replayed !is DataResult.Ok) throw GlobalApplyException((replayed as DataResult.Error).code)
        flush()
        val count = packs.countForSource(sourceId)
        globals.put(onSuccess)
        sources.update(src.copy(lastAttemptAt = t, lastSuccessAt = t, lastError = null, packCount = count))
        count
    }

    /**
     * Networks and channels of a feed into the directory, outside an index apply
     * (PW Search Engine directory, D-051). Returns directory ids by lowercase network name.
     */
    suspend fun applyFeed(networks: List<FeedNetwork>): Map<String, Long> = db.withTransaction {
        directory.applyFeedNetworks(networks, full = false)
    }

    /**
     * Live search results (PW Search Engine, D-051) in **one** transaction: networks and
     * channels of the results into the directory (FEED, by host), then upsert (never full
     * replacement) of the packs with `profile_id = -directory_network_id`, like a global delta.
     * Returns the number of packs written.
     */
    suspend fun applyLive(sourceId: Long, networks: List<FeedNetwork>, items: List<FeedPack>): Int = db.withTransaction {
        val src = sources.get(sourceId) ?: throw GlobalApplyException("IDX-SYNC")
        val t = now()
        val netIds = directory.applyFeedNetworks(networks, full = false)
        val batch = ArrayList<PackEntity>(BATCH)
        var written = 0
        for (p in items) {
            val net = netIds[p.network.lowercase()] ?: continue
            batch += packEntity(sourceId, -net, p, t)
            written++
            if (batch.size >= BATCH) upsert(batch)
        }
        upsert(batch)
        sources.update(src.copy(lastAttemptAt = t, lastSuccessAt = t, lastError = null, packCount = packs.countForSource(sourceId)))
        written
    }

    private fun packEntity(sourceId: Long, profileId: Long, p: FeedPack, t: Long): PackEntity {
        val traits = FileClassifier.classify(p.name)
        return PackEntity(
            sourceId = sourceId, profileId = profileId, network = p.network, channel = p.channel,
            bot = p.bot, botKey = p.bot.lowercase(), packNumber = p.pack, name = p.name,
            normName = FileClassifier.normalize(p.name), sizeBytes = p.size, gets = p.gets,
            type = traits.type.name, quality = traits.quality?.name, languages = traits.languages.joinToString(","),
            firstSeenAt = t, lastSeenAt = p.lastSeenMs ?: t,
        )
    }

    /** Insert-or-update on the natural key of the batch, then clears it. */
    private suspend fun upsert(batch: MutableList<PackEntity>) {
        if (batch.isEmpty()) return
        val ids = packs.insertOrIgnore(batch)
        for (i in ids.indices) {
            if (ids[i] != -1L) continue
            val e = batch[i]
            packs.updateByKey(
                e.sourceId, e.bot, e.name, e.normName, e.sizeBytes, e.gets, e.type, e.quality, e.languages,
                e.lastSeenAt, e.profileId, e.channel, e.botKey, e.packNumber,
            )
        }
        batch.clear()
    }

    /** Removes a global source and its packs (explicit user action). */
    suspend fun deleteSource(sourceId: Long) = db.withTransaction {
        packs.deleteForSource(sourceId)
        globals.delete(sourceId)
        sources.delete(sourceId)
    }

    /** "Disable and delete" (M6_DESIGN §3.9): global sources, their packs, FEED-origin directory. Returns the removed ids. */
    suspend fun deleteAll(): List<Long> = db.withTransaction {
        val ids = sources.all().filter { SourceKind.isGlobal(it.kind) }.map { it.id }
        for (id in ids) {
            packs.deleteForSource(id)
            globals.delete(id)
            sources.delete(id)
        }
        directory.deleteFeedData()
        ids
    }

    private companion object {
        const val BATCH = 500
    }
}
