package it.vela.xdcc.data

import androidx.room.withTransaction
import androidx.sqlite.db.SimpleSQLiteQuery
import it.vela.xdcc.data.global.GlobalIndexFormat
import it.vela.xdcc.data.search.FileClassifier
import it.vela.xdcc.data.search.FileType
import it.vela.xdcc.data.search.ParsedPack
import it.vela.xdcc.data.search.ParsedQuery
import it.vela.xdcc.data.search.Quality
import it.vela.xdcc.data.search.QueryParser
import kotlinx.coroutines.flow.Flow

/** Ranges of the Size filter. */
enum class SizeRange(val minBytes: Long?, val maxBytes: Long?) {
    UNDER_100M(null, 100L * MB),
    FROM_100M_TO_1G(100L * MB, 1024L * MB),
    FROM_1G_TO_5G(1024L * MB, 5L * 1024 * MB),
    OVER_5G(5L * 1024 * MB, null),
}
private const val MB = 1024L * 1024

enum class SortOrder { RELEVANCE, SIZE_DESC, SIZE_ASC, RECENT }

/**
 * Set of packs a search engine works on (M6_DESIGN §1, CONTRACTS §12, §14).
 * [All] = no constraint (used by tests and service functions).
 */
sealed interface Corpus {
    data object All : Corpus

    /** `LOCAL_SOURCES`: packs of the user's profiles (profile_id > 0) from non-global sources. */
    data object Local : Corpus

    /** `GLOBAL_INDEX`: all sources, filtered by scope and directory exclusions. */
    data class Global(val scope: SearchScope, val networkId: Long = 0, val channel: String = "") : Corpus
}

/** Typed outcome of global mode (CONTRACTS §12): never exceptions or fake results. */
enum class SearchOutcome { OK, INDEX_MISSING, INDEX_UNAUTHORIZED, INDEX_STALE }

data class SearchFilter(
    val query: ParsedQuery,
    val types: Set<FileType> = emptySet(),
    val sizes: Set<SizeRange> = emptySet(),
    val qualities: Set<Quality> = emptySet(),
    val languages: Set<String> = emptySet(),
    val sort: SortOrder = SortOrder.RELEVANCE,
    val corpus: Corpus = Corpus.All,
) {
    val activeCount: Int get() = listOf(types, sizes, qualities, languages).count { it.isNotEmpty() }
}

/** Result with the ranking factors exposed ("Why this order"). */
data class SearchHit(
    val row: PackRow,
    val stale: Boolean,
    val fresh: Boolean,
    val nameStartsWithQuery: Boolean,
)

/**
 * Local pack index (CONTRACTS §7): idempotent upsert on the natural
 * key, transactional synchronization per source, FTS4 search with
 * terms already neutralized by [QueryParser], filters and count in SQL
 * with bound parameters, pagination. Deduplication happens only in
 * presentation ([group]).
 */
class IndexRepository(private val db: VelaDatabase, private val now: () -> Long = System::currentTimeMillis) {
    private val packs = db.packs()
    private val sources = db.sources()

    fun observeSources(): Flow<List<SourceEntity>> = sources.observeAll()
    fun observeTotal(): Flow<Int> = packs.observeTotal()
    fun observeLocalTotal(): Flow<Int> = packs.observeLocalTotal()
    suspend fun allSources(): List<SourceEntity> = sources.all()
    suspend fun source(id: Long): SourceEntity? = sources.get(id)

    suspend fun addSource(source: SourceEntity): Long = sources.insert(source)
    suspend fun updateSource(source: SourceEntity) = sources.update(source)

    /** Deletes the source and its packs (explicit user action). */
    suspend fun deleteSource(id: Long) = db.withTransaction {
        packs.deleteForSource(id)
        sources.delete(id)
    }

    /** Records a failed attempt without touching the existing packs (previous index stays valid). */
    suspend fun markFailure(sourceId: Long, code: String) {
        val s = sources.get(sourceId) ?: return
        sources.update(s.copy(lastAttemptAt = now(), lastError = code))
    }

    /**
     * Transactional upsert of a source's packs. [defaultBot] is the bot
     * of the source (packlist) or the announce sender. Returns the
     * number of packs written. If the transaction fails no pack changes.
     */
    suspend fun ingest(sourceId: Long, items: List<ParsedPack>, defaultBot: String?, markSuccess: Boolean = true): Int =
        db.withTransaction {
            val src = sources.get(sourceId) ?: return@withTransaction 0
            val t = now()
            var written = 0
            val batch = ArrayList<PackEntity>(BATCH)
            suspend fun flush() {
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
                written += batch.size
                batch.clear()
            }
            for (p in items) {
                val bot = (p.bot ?: defaultBot)?.trim().orEmpty()
                if (bot.isEmpty()) continue
                val traits = FileClassifier.classify(p.name)
                batch += PackEntity(
                    sourceId = src.id, profileId = src.profileId, network = src.network, channel = src.channel,
                    bot = bot, botKey = bot.lowercase(), packNumber = p.number, name = p.name,
                    normName = FileClassifier.normalize(p.name), sizeBytes = p.sizeBytes, gets = p.gets,
                    type = traits.type.name, quality = traits.quality?.name, languages = traits.languages.joinToString(","),
                    firstSeenAt = t, lastSeenAt = t,
                )
                if (batch.size >= BATCH) flush()
            }
            flush()
            if (markSuccess) {
                sources.update(src.copy(lastAttemptAt = t, lastSuccessAt = t, lastError = null, packCount = packs.countForSource(src.id)))
            }
            written
        }

    /**
     * Outcome of global mode (M6_DESIGN §1): empty corpus →
     * `INDEX_UNAUTHORIZED` if a global source has `IDX-AUTH` as its last error,
     * otherwise `INDEX_MISSING`; packs present but every global source
     * without successes for max(3 × cadence, 24 h) → `INDEX_STALE`
     * (results shown anyway with a notice, D-048). Without global sources
     * the own crawler index is never "stale".
     * [intervalMin] 0 = manual (24 h is used).
     */
    suspend fun globalOutcome(intervalMin: Int): SearchOutcome {
        val globals = db.globalSources().all()
        val total = packs.total()
        if (total == 0) {
            return if (globals.any { it.lastError == "IDX-AUTH" }) SearchOutcome.INDEX_UNAUTHORIZED else SearchOutcome.INDEX_MISSING
        }
        // Every global source counts, including the live PW source (D-051), which has no sync state row.
        val globalSources = sources.all().filter { SourceKind.isGlobal(it.kind) }
        if (globalSources.isEmpty()) return SearchOutcome.OK
        val window = maxOf(3L * intervalMin * 60_000L, DAY_MS)
        val t = now()
        val allOld = globalSources.all { (it.lastSuccessAt ?: 0L) < t - window }
        return if (allOld) SearchOutcome.INDEX_STALE else SearchOutcome.OK
    }

    /** Explicit pruning of records not seen for more than [days] days (CONTRACTS §7: only on user action). */
    suspend fun pruneOlderThan(days: Int): Int = packs.deleteSeenBefore(now() - days * DAY_MS)

    suspend fun search(filter: SearchFilter, limit: Int, offset: Int): List<SearchHit> {
        if (filter.query.isEmpty) return emptyList()
        val t = now()
        val (where, args) = whereClause(filter)
        val first = filter.query.include.first().text
        val order = when (filter.sort) {
            SortOrder.RELEVANCE -> "score DESC, p.last_seen_at DESC, p.id"
            SortOrder.SIZE_DESC -> "p.size_bytes IS NULL, p.size_bytes DESC, p.id"
            SortOrder.SIZE_ASC -> "p.size_bytes IS NULL, p.size_bytes ASC, p.id"
            SortOrder.RECENT -> "p.last_seen_at DESC, p.id"
        }
        // Transparent relevance: +2 for data seen in the last 24 h, +1 for a name starting with the first term.
        val sql = """
            SELECT p.*, ((p.last_seen_at >= ?) * 2 + (p.norm_name LIKE ? ESCAPE '\')) AS score
            FROM packs p JOIN packs_fts f ON f.docid = p.id
            WHERE $where ORDER BY $order LIMIT ? OFFSET ?
        """.trimIndent()
        val all = listOf<Any>(t - DAY_MS, likePrefix(first)) + args + listOf(limit, offset)
        return packs.search(SimpleSQLiteQuery(sql, all.toTypedArray())).map { r ->
            SearchHit(
                row = r,
                stale = r.lastSeenAt < t - STALE_DAYS * DAY_MS,
                fresh = r.lastSeenAt >= t - DAY_MS,
                nameStartsWithQuery = r.normName.startsWith(first),
            )
        }
    }

    /** Count for the "Show N results" preview and the compact bar. */
    suspend fun count(filter: SearchFilter): Int {
        if (filter.query.isEmpty) return 0
        val (where, args) = whereClause(filter)
        val sql = "SELECT COUNT(*) FROM packs p JOIN packs_fts f ON f.docid = p.id WHERE $where"
        return packs.count(SimpleSQLiteQuery(sql, args.toTypedArray()))
    }

    private fun whereClause(f: SearchFilter): Pair<String, List<Any>> {
        val (words, loose) = QueryParser.splitLoose(QueryParser.withWordPrefix(f.query.include))
        val parts = mutableListOf("packs_fts MATCH ?")
        val args = mutableListOf<Any>(QueryParser.toMatch(words))
        for (t in loose) { // D-055: numbers and short terms inside words ("4" in "v4.8")
            parts += "p.norm_name LIKE ? ESCAPE '\\'"
            args += "%" + likeEscape(t.text) + "%"
        }
        for (ex in f.query.exclude) {
            parts += "p.id NOT IN (SELECT docid FROM packs_fts WHERE packs_fts MATCH ?)"
            args += QueryParser.toMatch(listOf(ex))
        }
        if (f.types.isNotEmpty()) {
            parts += "p.type IN (${f.types.joinToString(",") { "?" }})"
            args.addAll(f.types.map { it.name })
        }
        if (f.qualities.isNotEmpty()) {
            parts += "p.quality IN (${f.qualities.joinToString(",") { "?" }})"
            args.addAll(f.qualities.map { it.name })
        }
        if (f.sizes.isNotEmpty()) {
            parts += f.sizes.joinToString(" OR ", "(", ")") { r ->
                val c = mutableListOf("p.size_bytes IS NOT NULL")
                r.minBytes?.let { c += "p.size_bytes >= ?"; args += it }
                r.maxBytes?.let { c += "p.size_bytes < ?"; args += it }
                c.joinToString(" AND ", "(", ")")
            }
        }
        if (f.languages.isNotEmpty()) {
            parts += f.languages.joinToString(" OR ", "(", ")") { "(',' || p.languages || ',') LIKE ?" }
            args.addAll(f.languages.map { "%,$it,%" })
        }
        corpusClause(f.corpus, parts, args)
        return parts.joinToString(" AND ") to args
    }

    /**
     * SQL filters for mode and scope (M6_DESIGN §4, pack key and network
     * mapping): the network of a pack is `-profile_id` for feeds (profile_id < 0) or
     * the network linked to the profile (profile_id > 0); case-insensitive channels.
     */
    private fun corpusClause(c: Corpus, parts: MutableList<String>, args: MutableList<Any>) {
        when (c) {
            Corpus.All -> Unit
            Corpus.Local -> {
                parts += "p.profile_id > 0"
                parts += "p.source_id NOT IN (SELECT id FROM sources WHERE kind IN (${SourceKind.GLOBAL_NAMES.joinToString(",") { "'$it'" }}))"
            }
            is Corpus.Global -> when (c.scope) {
                SearchScope.GLOBALNET -> {
                    parts += NETWORK_NOT_EXCLUDED
                    parts += CHANNEL_NOT_EXCLUDED
                }
                SearchScope.GLOBAL_CHANNELS -> {
                    parts += NETWORK_PACK_IDS
                    args += -c.networkId
                    args += c.networkId
                    parts += CHANNEL_NOT_EXCLUDED
                }
                SearchScope.SINGLE_CHANNEL -> {
                    parts += NETWORK_PACK_IDS
                    args += -c.networkId
                    args += c.networkId
                    parts += "lower(p.channel) = ?"
                    args += GlobalIndexFormat.asciiLower(c.channel)
                }
            }
        }
    }

    private fun likeEscape(term: String) = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")

    private fun likePrefix(term: String) = likeEscape(term) + "%"

    companion object {
        const val DAY_MS = 24L * 60 * 60 * 1000
        const val STALE_DAYS = 7
        private const val BATCH = 500

        /** Network `n` is the one of pack `p` (id = -profile_id, or linked profile). */
        private const val NET_MATCH = "(n.id = -p.profile_id OR (n.profile_id IS NOT NULL AND n.profile_id = p.profile_id))"
        private const val NETWORK_NOT_EXCLUDED =
            "NOT EXISTS (SELECT 1 FROM directory_networks n WHERE n.excluded = 1 AND $NET_MATCH)"
        private const val CHANNEL_NOT_EXCLUDED =
            "NOT EXISTS (SELECT 1 FROM directory_channels c JOIN directory_networks n ON n.id = c.network_id " +
                "WHERE c.excluded = 1 AND c.name_key = lower(p.channel) AND $NET_MATCH)"
        /** Set of pack ids of a network: {-id} ∪ {linked profile_id}. */
        private const val NETWORK_PACK_IDS =
            "(p.profile_id = ? OR p.profile_id = (SELECT d.profile_id FROM directory_networks d WHERE d.id = ?))"

        /**
         * Grouping "same file, N sources" (CONTRACTS §7): normalized name
         * + size when known; without a size it stays
         * single. Group order follows the first element; the
         * recommended one is the freshest datum.
         */
        fun group(hits: List<SearchHit>): List<List<SearchHit>> {
            val groups = LinkedHashMap<String, MutableList<SearchHit>>()
            for (h in hits) {
                val key = h.row.sizeBytes?.let { "${h.row.normName}|$it" } ?: "id:${h.row.id}"
                groups.getOrPut(key) { mutableListOf() } += h
            }
            return groups.values.map { g -> g.sortedByDescending { it.row.lastSeenAt } }
        }
    }
}
