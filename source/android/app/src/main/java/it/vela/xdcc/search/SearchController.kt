package it.vela.xdcc.search

import it.vela.xdcc.data.AppSettings
import it.vela.xdcc.data.Corpus
import it.vela.xdcc.data.IndexRepository
import it.vela.xdcc.data.SearchFilter
import it.vela.xdcc.data.SearchHit
import it.vela.xdcc.data.SearchMode
import it.vela.xdcc.data.SearchOutcome
import it.vela.xdcc.data.SearchScope
import it.vela.xdcc.data.search.QueryParser
import android.util.Log
import it.vela.xdcc.globalindex.LiveProvider
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.delay
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull
import java.util.concurrent.ConcurrentHashMap

/** What one live provider is doing for the current text (D-052, visibility of system status). */
enum class LiveStatus {
    /** Waiting for the pause in typing (no request sent yet). */
    WAITING,
    RUNNING,
    DONE,
    ERROR,
    CANCELLED,
}

data class ProviderState(
    val key: String,
    val label: String,
    val status: LiveStatus,
    val hits: Int = 0,
    /** `IDX-NET`, `IDX-AUTH`, `IDX-RATE`, `IDX-FORMAT`, `IDX-TIMEOUT` or `IDX-SYNC` with [LiveStatus.ERROR]. */
    val error: String? = null,
    val retryAfterS: Int = 0,
    val timeoutMs: Long = 0,
) {
    val active: Boolean get() = status == LiveStatus.WAITING || status == LiveStatus.RUNNING
}

data class SearchUi(
    val hits: List<SearchHit> = emptyList(),
    val total: Int = 0,
    val loading: Boolean = false,
    val queried: Boolean = false,
    /** Live providers of the current search, in a stable order (empty outside the global mode). */
    val providers: List<ProviderState> = emptyList(),
    /** Monotonic ms ([SearchController.clock]) when the live search started; 0 = none. */
    val liveStartedMs: Long = 0,
    /** true while the next page is loading (the interface does not dim the list for it). */
    val loadingMore: Boolean = false,
    /** With 0 results in a narrowed global scope: results in the whole global corpus (D-054). */
    val widerTotal: Int = 0,
) {
    val hasMore: Boolean get() = hits.size < total
    val groups: List<List<SearchHit>> get() = IndexRepository.group(hits)
    val liveRunning: Boolean get() = providers.any { it.active }
    /** Services sent records but none matches every word of the query (D-054). */
    val receivedUnmatched: Boolean get() = queried && total == 0 && providers.any { it.hits > 0 }
    /** First error code among the providers (null if none failed). */
    val liveError: String? get() = providers.firstOrNull { it.status == LiveStatus.ERROR }?.error
}

/** Corpus of the chosen mode and scope (M6_DESIGN §1). */
fun AppSettings.corpus(): Corpus = when (searchMode) {
    SearchMode.LOCAL_SOURCES -> Corpus.Local
    SearchMode.GLOBAL_INDEX -> Corpus.Global(searchScope, scopeNetworkId, scopeChannel)
}

/**
 * Search state shared between Search and Results: search while typing
 * (short debounce), filters applied in SQL, pagination in blocks
 * of [PAGE] (never the whole index in memory). Mode and scope
 * come from settings: changing them does not clear the query and filters
 * (CONTRACTS §12, §14). In global mode [outcome] is the typed outcome.
 *
 * Live search (D-051, D-052): local results are published first (previous ones stay visible
 * with `loading = true`); then the enabled providers run concurrently after [LIVE_DEBOUNCE_MS],
 * each answer is published as it arrives and the local query re-run when it brought records.
 * Each provider has its own deadline (`IDX-TIMEOUT`, not cached); a new text or [cancelLive]
 * cancels the running providers (their HTTP requests are closed, nothing is stored).
 */
class SearchController(
    private val scope: CoroutineScope,
    private val index: IndexRepository,
    settings: Flow<AppSettings>,
    /** Changes when the index changes (packs or global source state): the outcome is recomputed. */
    indexChanges: Flow<Any>,
    /** Live providers enabled now (global mode only). Null = no live search. */
    private val providers: (() -> List<LiveProvider>)? = null,
    /** Monotonic clock in ms (elapsed time shown in the interface). */
    val clock: () -> Long = { System.nanoTime() / 1_000_000 },
) {
    val query = MutableStateFlow("")
    /** Filters without the query (the query lives in [query]). */
    val filter = MutableStateFlow(SearchFilter(QueryParser.parse("")))
    private val corpus = MutableStateFlow<Corpus>(Corpus.Local)
    private val _ui = MutableStateFlow(SearchUi())
    val ui: StateFlow<SearchUi> = _ui.asStateFlow()
    private val _outcome = MutableStateFlow(SearchOutcome.OK)
    val outcome: StateFlow<SearchOutcome> = _outcome.asStateFlow()
    private var job: Job? = null
    /** Live run of the current search: [cancelLive] marks it as stopped by the user. */
    @Volatile private var run: LiveRun? = null
    /** Last text answered by each provider and its state: one request per distinct text. */
    private val liveDone = ConcurrentHashMap<String, Pair<String, ProviderState>>()

    private class LiveRun {
        @Volatile var userCancelled = false
    }

    init {
        scope.launch { settings.map { it.corpus() }.distinctUntilChanged().collect { corpus.value = it } }
        scope.launch {
            combine(settings.map { it.searchMode to it.globalIntervalMin }.distinctUntilChanged(), indexChanges) { m, _ -> m }.collect { (mode, interval) ->
                _outcome.value = if (mode == SearchMode.GLOBAL_INDEX) index.globalOutcome(interval) else SearchOutcome.OK
            }
        }
        scope.launch {
            combine(query, filter, corpus) { q, f, c -> f.copy(query = QueryParser.parse(q), corpus = c) }.collect { f ->
                // Immediate feedback (< 100 ms, D-052): the field shows the spinner during the pause in
                // typing; the previous results stay visible until the new ones arrive.
                if (!f.query.isEmpty) _ui.update { it.copy(loading = true) }
                restart(f, debounce = true)
            }
        }
    }

    private fun current(): SearchFilter = filter.value.copy(query = QueryParser.parse(query.value), corpus = corpus.value)

    private fun restart(f: SearchFilter, debounce: Boolean) {
        job?.cancel()
        val r = LiveRun()
        run = r
        job = scope.launch {
            if (debounce) delay(DEBOUNCE_MS)
            run(f, r)
        }
    }

    private suspend fun run(f: SearchFilter, r: LiveRun) {
        if (f.query.isEmpty) {
            _ui.value = SearchUi()
            return
        }
        // Local results first (previous results stay visible, marked as loading, until then).
        _ui.update { it.copy(loading = true) }
        local(f)
        runLive(f, r)
    }

    private suspend fun local(f: SearchFilter) {
        val hits = index.search(f, PAGE, 0)
        val total = index.count(f)
        // Nothing in this network/channel: how many in the whole global corpus (exclusions kept, D-054)?
        val c = f.corpus
        val wider = if (total == 0 && c is Corpus.Global && c.scope != SearchScope.GLOBALNET) {
            index.count(f.copy(corpus = Corpus.Global(SearchScope.GLOBALNET)))
        } else {
            0
        }
        currentCoroutineContext().ensureActive()
        _ui.update { it.copy(hits = hits, total = total, loading = false, loadingMore = false, queried = true, widerTotal = wider) }
    }

    private fun setProvider(state: ProviderState) {
        _ui.update { cur -> cur.copy(providers = cur.providers.map { if (it.key == state.key) state else it }) }
    }

    /**
     * Every enabled provider once per distinct text, concurrently; each answer is shown as soon
     * as it arrives (results re-read from the index), without waiting for the slowest one.
     */
    private suspend fun runLive(f: SearchFilter, r: LiveRun) {
        val list = if (f.corpus is Corpus.Global) providers?.invoke().orEmpty() else emptyList()
        val text = query.value.trim().split(Regex("\\s+")).joinToString(" ")
        val cached = list.mapNotNull { p -> liveDone[p.key]?.takeIf { it.first == text }?.let { p.key to it.second } }.toMap()
        val todo = list.filter { it.key !in cached }
        val states = list.map { p -> cached[p.key] ?: ProviderState(p.key, p.label, LiveStatus.WAITING, timeoutMs = p.timeoutMs) }
        _ui.update { it.copy(providers = states, liveStartedMs = if (todo.isEmpty()) 0 else clock()) }
        if (todo.isEmpty()) return
        try {
            delay(LIVE_DEBOUNCE_MS)
            coroutineScope {
                val answers = Channel<ProviderState>(Channel.UNLIMITED)
                for (p in todo) {
                    setProvider(ProviderState(p.key, p.label, LiveStatus.RUNNING, timeoutMs = p.timeoutMs))
                    launch { answers.send(one(p, text)) }
                }
                repeat(todo.size) {
                    val state = answers.receive()
                    if (state.status != LiveStatus.CANCELLED && state.error != "IDX-TIMEOUT") liveDone[state.key] = text to state
                    // The provider added records: results read again first, so its "done" state arrives with them.
                    if (state.hits > 0) local(f)
                    setProvider(state)
                }
            }
        } finally {
            if (r.userCancelled && run === r) {
                _ui.update { cur -> cur.copy(providers = cur.providers.map { if (it.active) it.copy(status = LiveStatus.CANCELLED) else it }) }
            }
        }
    }

    private suspend fun one(p: LiveProvider, text: String): ProviderState {
        val res = try {
            withTimeoutOrNull(p.timeoutMs) { p.search(text) }
                ?: return ProviderState(p.key, p.label, LiveStatus.ERROR, error = "IDX-TIMEOUT", timeoutMs = p.timeoutMs)
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            // A broken provider must not stop the others: reported as IDX-SYNC.
            Log.w(TAG, "live provider ${p.key} failed: ${e.javaClass.simpleName}")
            return ProviderState(p.key, p.label, LiveStatus.ERROR, error = "IDX-SYNC", timeoutMs = p.timeoutMs)
        }
        val status = if (res.error == null) LiveStatus.DONE else LiveStatus.ERROR
        return ProviderState(p.key, p.label, status, res.hits, res.error, res.retryAfterS, p.timeoutMs)
    }

    /**
     * The user stops the live requests: connections closed, nothing stored, the results already
     * shown stay usable. No-op if no live search is running.
     */
    fun cancelLive() {
        val j = job ?: return
        if (!j.isActive || !_ui.value.liveRunning) return
        run?.userCancelled = true
        j.cancel()
        // The status changes at once, even before the cancelled requests have finished closing.
        _ui.update { cur -> cur.copy(providers = cur.providers.map { if (it.active) it.copy(status = LiveStatus.CANCELLED) else it }) }
    }

    /** Next search queries the live services again (manual refresh, provider switched on). */
    fun forgetLive() {
        liveDone.clear()
    }

    fun refresh() {
        restart(current(), debounce = false)
    }

    fun loadMore() {
        val cur = _ui.value
        if (cur.loading || !cur.hasMore) return
        val f = current()
        _ui.update { it.copy(loading = true, loadingMore = true) }
        scope.launch {
            val more = index.search(f, PAGE, cur.hits.size)
            _ui.update { it.copy(hits = it.hits + more, loading = false, loadingMore = false) }
        }
    }

    /** "Show N results" preview while editing filters in the sheet. */
    suspend fun previewCount(draft: SearchFilter): Int = index.count(draft.copy(query = QueryParser.parse(query.value), corpus = corpus.value))

    companion object {
        const val PAGE = 100
        const val DEBOUNCE_MS = 200L
        /** Extra pause before a live query leaves the device (one request per pause in typing, D-051). */
        const val LIVE_DEBOUNCE_MS = 600L
        private const val TAG = "VELA"
    }
}
