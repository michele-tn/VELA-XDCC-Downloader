package it.vela.xdcc

import android.app.Application
import android.content.Context
import android.content.Intent
import androidx.core.content.ContextCompat
import androidx.datastore.preferences.preferencesDataStore
import it.vela.xdcc.connection.CommandLog
import it.vela.xdcc.connection.ConnectionManager
import it.vela.xdcc.data.KeystoreSecretCipher
import it.vela.xdcc.data.ServerRepository
import it.vela.xdcc.data.SettingsRepository
import it.vela.xdcc.data.VelaDatabase
import it.vela.xdcc.service.ConnectionService
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.launch
import it.vela.xdcc.data.AppSettings
import it.vela.xdcc.data.IndexRepository
import it.vela.xdcc.data.RoomDownloadStore
import it.vela.xdcc.dcc.OfferPolicy
import it.vela.xdcc.download.AndroidPartStorage
import it.vela.xdcc.download.DownloadEngine
import it.vela.xdcc.download.EngineConfig
import it.vela.xdcc.irc.LearnTopic
import it.vela.xdcc.irc.VerificationPath
import it.vela.xdcc.sources.SourceSyncWorker
import it.vela.xdcc.download.NetworkMonitor
import it.vela.xdcc.download.TransferWakeLock
import it.vela.xdcc.dcc.DownloadState
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.distinctUntilChangedBy
import kotlinx.coroutines.flow.drop
import kotlinx.coroutines.flow.map
import it.vela.xdcc.search.SearchController
import it.vela.xdcc.sources.SourceSync
import it.vela.xdcc.data.DirectoryRepository
import it.vela.xdcc.data.GlobalIndexStore
import it.vela.xdcc.data.SourceKind
import it.vela.xdcc.globalindex.GlobalHostPolicy
import it.vela.xdcc.globalindex.GlobalIndexSync
import it.vela.xdcc.globalindex.GlobalIndexWorker
import it.vela.xdcc.globalindex.GlobalSyncConfig
import it.vela.xdcc.globalindex.UrlConnectionHttp
import it.vela.xdcc.globalindex.PwSearch
import it.vela.xdcc.globalindex.LiveProvider
import it.vela.xdcc.globalindex.enabledLiveProviders
import it.vela.xdcc.globalindex.XdccEuSearch
import it.vela.xdcc.sources.AutoSources
import it.vela.xdcc.data.SearchMode
import kotlinx.coroutines.flow.first
import java.io.File

private val Context.settingsStore by preferencesDataStore(name = "settings")

/** Process dependency container (manual DI, no additional library). */
class AppContainer(app: Application) {
    val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
    val database = VelaDatabase.build(app)
    val settings = SettingsRepository(app.settingsStore)
    val servers = ServerRepository(database.serverProfiles(), KeystoreSecretCipher())
    val commandLog = CommandLog()
    /** true if the system prevented the connection service from starting (app in background). */
    val serviceBlocked = MutableStateFlow(false)
    val index = IndexRepository(database)
    val sourceSync = SourceSync(scope, index, app.contentResolver)
    val directory = DirectoryRepository(database, servers)
    val globalStore = GlobalIndexStore(database, directory)
    val globalSync = GlobalIndexSync(
        store = globalStore,
        baseDir = File(app.filesDir, "global"),
        http = UrlConnectionHttp(),
        config = { settings.settings.first().let { GlobalSyncConfig(it.globalIntervalMin, it.globalBudgetMb, it.allowLocalDccHosts) } },
        hostAllowed = GlobalHostPolicy::allowed,
    )
    /** Live search on PW Search Engine in the global mode (D-051). */
    val pwSearch = PwSearch(
        store = globalStore,
        index = index,
        http = UrlConnectionHttp(),
        hostAllowed = { host -> GlobalHostPolicy.allowed(host, current.allowLocalDccHosts) },
    )
    /** Live search on xdcc.eu (D-052): used only with its switch on and its separate consent. */
    val xdccEuSearch = XdccEuSearch(
        store = globalStore,
        index = index,
        http = UrlConnectionHttp(),
        hostAllowed = { host -> GlobalHostPolicy.allowed(host, current.allowLocalDccHosts) },
    )
    /** Channels joined by VELA become announcement sources (D-051). */
    val autoSources = AutoSources(index, enabled = { current.autoSources })
    private var lastActive = 0
    val connections = ConnectionManager(
        scope, settings, commandLog,
        onActiveCountChanged = { active ->
            // The service starts only on the 0 → 1 connections transition, which happens from a
            // foreground user action; then the service itself follows the count.
            val start = synchronized(this) { (lastActive == 0 && active > 0).also { lastActive = active } }
            if (start) {
                try {
                    ContextCompat.startForegroundService(app, Intent(app, ConnectionService::class.java))
                    serviceBlocked.value = false
                } catch (e: IllegalStateException) {
                    // Android 12+ forbids starting foreground services from the background
                    // (ForegroundServiceStartNotAllowedException): the UI reports it to the user.
                    serviceBlocked.value = true
                }
            }
        },
        profileLoader = { id -> servers.get(id) },
        onTraffic = { profileId, ev ->
            sourceSync.onTraffic(profileId, ev)
            recordVerification(ev)
            recordAutoSource(profileId, ev)
        },
        autoListDue = { id -> current.autoChannelList && directory.shouldAutoList(id) },
        onChannelList = { id, r -> directory.applyChannelList(id, r) },
    )

    @Volatile private var current = AppSettings()
    val downloadStore = RoomDownloadStore(database.downloads())
    val downloads = DownloadEngine(
        scope = scope,
        gateway = connections,
        storage = AndroidPartStorage(app) { current.downloadTreeUri },
        store = downloadStore,
        offerPolicy = { OfferPolicy(allowLocalHosts = current.allowLocalDccHosts, allowPassive = current.passiveDcc) },
        configProvider = {
            val s = current
            EngineConfig(
                maxActive = s.maxParallel,
                sameBotDelayMs = s.sameBotDelaySec * 1000L,
                offerTimeoutMs = s.offerTimeoutSec * 1000L,
                inactivityTimeoutMs = s.inactivityTimeoutSec * 1000,
                sendAcks = !s.turboAck,
                passivePortMin = s.passivePortMin,
                passivePortMax = maxOf(s.passivePortMin, s.passivePortMax),
            )
        },
    )
    private val wakeLock = TransferWakeLock(app)
    val network = NetworkMonitor(app) {
        if (current.pauseOnNetworkChange) scope.launch { downloads.onNetworkChanged() }
    }
    val search = SearchController(
        scope, index, settings.settings, combine(index.observeTotal(), globalStore.observeStates()) { a, b -> a to b },
        providers = { liveProviders(current) },
    )

    /** Live providers enabled now (D-051, D-052). With xdcc.eu off, no request reaches it. */
    fun liveProviders(s: AppSettings): List<LiveProvider> = enabledLiveProviders(s, pwSearch, xdccEuSearch)
    private val restored = java.util.concurrent.atomic.AtomicBoolean(false)

    /** Verification path: ticks the steps demonstrated by real traffic. */
    private fun recordVerification(ev: it.vela.xdcc.irc.IrcEvent.Traffic) {
        val done = current.verifiedSteps.mapNotNull { n -> LearnTopic.entries.firstOrNull { it.name == n } }.toSet()
        val fresh = VerificationPath.newlyCompleted(done, ev.direction, ev.explanation.topic, ev.origin)
        if (fresh.isNotEmpty()) scope.launch { settings.update { s -> s.copy(verifiedSteps = s.verifiedSteps + fresh.map { it.name }) } }
    }

    /** Own JOIN: the channel's announcements become a source automatically (D-051). */
    private fun recordAutoSource(profileId: Long, ev: it.vela.xdcc.irc.IrcEvent.Traffic) {
        val info = connections.connections.value[profileId] ?: return
        if (autoSources.ownJoinChannel(ev, info.nick) == null) return
        scope.launch {
            try {
                autoSources.onTraffic(profileId, info.serverName, info.nick, ev)
            } catch (e: android.database.SQLException) {
                android.util.Log.w("VELA", "automatic source not recorded (${e.javaClass.simpleName})")
            }
        }
    }

    /**
     * Restoring downloads, called by the foreground Activity: queued
     * downloads may reopen connections and therefore start the
     * service, which is allowed only while the app is visible.
     */
    fun restoreDownloadsOnce() {
        if (restored.compareAndSet(false, true)) scope.launch { downloads.restore() }
    }

    /**
     * "Disable and delete global index" (M6_DESIGN §3.9): global sources,
     * their packs, FEED directory, files in `global/`, consent reset, mode
     * LOCAL_SOURCES.
     */
    suspend fun disableGlobalIndex() {
        globalStore.deleteAll()
        globalSync.deleteAllFiles()
        settings.revokeGlobalConsent()
    }

    /** New endpoint chosen by the user (right to use confirmed in the dialog): first check immediately. */
    fun addGlobalEndpoint(url: String) {
        scope.launch {
            val label = runCatching { java.net.URI(url.trim()).host }.getOrNull() ?: url.trim()
            val id = globalStore.addSource(SourceKind.GLOBAL_ENDPOINT, label, url.trim(), globalSync.monthKey(System.currentTimeMillis()))
            globalSync.sync(id)
        }
    }

    /** "Update now": false if a synchronization of the source is already in progress (declared no-op in UI). */
    fun updateGlobalNow(sourceId: Long, ignoreBudget: Boolean): Boolean {
        if (sourceId in globalSync.running.value) return false
        scope.launch { globalSync.sync(sourceId, ignoreBudget) }
        return true
    }

    suspend fun deleteGlobalSource(sourceId: Long) {
        globalStore.deleteSource(sourceId)
        globalSync.deleteFiles(sourceId)
    }

    init {
        scope.launch { settings.settings.collect { current = it } }
        // Directory: networks and autojoin channels of the user's profiles (USER origin).
        scope.launch { servers.observeProfiles().collect { directory.syncProfiles(it) } }
        // Global index: intermediate states of a terminated process return to IDLE, then periodic work and recovery at startup.
        scope.launch {
            globalStore.resetInterrupted()
            combine(settings.settings.map { it.globalIntervalMin }.distinctUntilChanged(), globalStore.observeStates()) { interval, states ->
                interval to states.any { it.manifestUrl.isNotEmpty() }
            }.distinctUntilChanged().collect { (interval, endpoints) ->
                GlobalIndexWorker.apply(app, interval, endpoints)
                if (interval != 0 && endpoints && globalSync.dueSources().isNotEmpty()) GlobalIndexWorker.catchUp(app)
            }
        }
        scope.launch { index.observeSources().collect(sourceSync::setSources) }
        // Global mode with consent and live search: networks/channels of PW Search Engine for the scope row
        // (at most once a day; the search refreshes them too).
        scope.launch {
            settings.settings.map { it.searchMode == SearchMode.GLOBAL_INDEX && it.hasGlobalConsent && it.pwLive }
                .distinctUntilChanged()
                .collect { on -> if (on) pwSearch.refreshDirectory() }
        }
        // xdcc.eu switched on (Settings or the empty-state action, D-054): the current text is searched again.
        scope.launch {
            settings.settings.distinctUntilChangedBy { it.xdcceuEnabled }.drop(1).collect { s ->
                current = s
                if (s.xdcceuEnabled) {
                    search.forgetLive()
                    search.refresh()
                }
            }
        }
        network.start()
        // Periodic packlist refresh: rescheduled only when its settings change.
        scope.launch {
            settings.settings.map { Triple(it.periodicSync, it.syncIntervalHours, it.syncWifiOnly) }
                .distinctUntilChanged()
                .collect { (on, hours, wifi) -> SourceSyncWorker.apply(app, current.copy(periodicSync = on, syncIntervalHours = hours, syncWifiOnly = wifi)) }
        }
        // "Wi-Fi only": the engine suspends transfers when the network is not allowed.
        scope.launch {
            combine(settings.settings, network.status) { s, n -> !s.wifiOnly || n.unmeteredLike }
                .distinctUntilChanged()
                .collect { downloads.setNetworkAllowed(it) }
        }
        scope.launch {
            downloads.records.map { m -> m.values.any { it.state == DownloadState.TRANSFERRING } }
                .distinctUntilChanged()
                .collect(wakeLock::update)
        }
        scope.launch {
            downloads.security.collect { n ->
                val name = connections.connections.value[n.networkId.toLongOrNull()]?.serverName ?: n.networkId
                commandLog.recordNotice(n, name)
            }
        }
    }

    /** Command proposed to the console by "Try in console": never sent without confirmation. */
    val consolePrefill = MutableStateFlow<String?>(null)
}

class VelaApplication : Application() {
    lateinit var container: AppContainer
        private set

    override fun onCreate() {
        super.onCreate()
        container = AppContainer(this)
    }
}

val Context.container: AppContainer get() = (applicationContext as VelaApplication).container
