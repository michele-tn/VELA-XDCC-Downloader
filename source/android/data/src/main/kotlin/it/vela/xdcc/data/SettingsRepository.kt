package it.vela.xdcc.data

import androidx.datastore.core.DataStore
import androidx.datastore.preferences.core.Preferences
import androidx.datastore.preferences.core.booleanPreferencesKey
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.intPreferencesKey
import androidx.datastore.preferences.core.longPreferencesKey
import androidx.datastore.preferences.core.stringSetPreferencesKey
import androidx.datastore.preferences.core.stringPreferencesKey
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.map

enum class AppLanguage(val tag: String?) { SYSTEM(null), ITALIAN("it"), ENGLISH("en"), GERMAN("de") }

enum class ThemeMode { SYSTEM, DARK, LIGHT }

/** Search mode (CONTRACTS §12). GLOBAL_INDEX ("Global index") requires recorded consent (M6_DESIGN §1). */
enum class SearchMode {
    LOCAL_SOURCES, GLOBAL_INDEX;

    companion object {
        /** Stored name to mode; an unknown name gives null, so the default (local sources) applies. */
        fun fromStored(name: String): SearchMode? = entries.firstOrNull { it.name == name }
    }
}

/** Scope of global mode (CONTRACTS §14). */
enum class SearchScope { SINGLE_CHANNEL, GLOBAL_CHANNELS, GLOBALNET }

/**
 * Version of the consent notice shown (M6_DESIGN §1). Version 2 (D-051): the notice
 * also covers the live search on PW Search Engine, so older consents are asked again.
 */
const val GLOBAL_CONSENT_VERSION = "global-index-2"

/** Global index cadences in minutes; 0 = manual (M6_DESIGN §3.6). */
val GLOBAL_INTERVALS = listOf(15, 60, 360, 0)

/** Proposed monthly limits in MB; 0 = no limit (M6_DESIGN §3.7). */
val GLOBAL_BUDGETS = listOf(100, 500, 1000, 5000, 0)

/** Application settings with safe defaults (CONTRACTS §15). */
data class AppSettings(
    val language: AppLanguage = AppLanguage.SYSTEM,
    val theme: ThemeMode = ThemeMode.DARK,
    val dynamicColor: Boolean = false,
    val detailedExplanations: Boolean = true,
    val allowLocalDccHosts: Boolean = false,
    val invisibleMode: Boolean = true,
    val globalNick: String = "",
    val haptics: Boolean = true,
    val saveCommandLog: Boolean = false,
    val searchMode: SearchMode = SearchMode.LOCAL_SOURCES,
    /** SAF folder chosen by the user (tree URI); empty = Download/VELA via MediaStore. */
    val downloadTreeUri: String = "",
    // --- Queue and transfers (spec defaults) ---
    val maxParallel: Int = 2,
    val sameBotDelaySec: Int = 5,
    val offerTimeoutSec: Int = 120,
    val inactivityTimeoutSec: Int = 60,
    /** "Turbo": no DCC ACKs. Off by default (some bots stall without ACKs). */
    val turboAck: Boolean = false,
    val passiveDcc: Boolean = true,
    val passivePortMin: Int = 49_152,
    val passivePortMax: Int = 49_200,
    // --- Network ---
    val wifiOnly: Boolean = false,
    val pauseOnNetworkChange: Boolean = true,
    // --- Periodic refresh of packlist sources (default every hour) ---
    val periodicSync: Boolean = true,
    val syncIntervalHours: Int = 1,
    val syncWifiOnly: Boolean = false,
    /** Completed steps of the verification path (LearnTopic names); progress, not a setting. */
    val verifiedSteps: Set<String> = emptySet(),
    // --- Global index (M6_DESIGN §1, §3) ---
    /** Epoch ms of the consent to global mode; 0 = no consent. */
    val globalConsentAt: Long = 0,
    val globalConsentVersion: String = "",
    val searchScope: SearchScope = SearchScope.GLOBALNET,
    /** directory_networks.id chosen for single-network scopes; 0 = none. */
    val scopeNetworkId: Long = 0,
    val scopeChannel: String = "",
    val globalIntervalMin: Int = 60,
    val globalBudgetMb: Int = 500,
    /** Automatic LIST after registration, at most every 24 h per network (D-048). */
    val autoChannelList: Boolean = true,
    /** Global mode: send the query to PW Search Engine and add its results (D-051). */
    val pwLive: Boolean = true,
    /** Channels joined by VELA become announcement sources automatically (D-051). */
    val autoSources: Boolean = true,
    /** Global mode: also send the query to xdcc.eu (D-052). Off by default; needs its own consent. */
    val xdcceuLive: Boolean = false,
    /** Epoch ms when the user accepted the xdcc.eu notice (0 = never): required before [xdcceuLive] applies. */
    val xdcceuConsentAt: Long = 0,
) {
    val hasGlobalConsent: Boolean get() = globalConsentAt > 0 && globalConsentVersion == GLOBAL_CONSENT_VERSION

    /** xdcc.eu is queried only with the switch on and its separate consent recorded (D-052). */
    val xdcceuEnabled: Boolean get() = xdcceuLive && xdcceuConsentAt > 0
}

/** Allowed cadences for the periodic refresh of packlists (hours). */
val SYNC_INTERVALS = listOf(1, 3, 6, 12, 24)

class SettingsRepository(private val store: DataStore<Preferences>) {
    private object K {
        val language = stringPreferencesKey("language")
        val theme = stringPreferencesKey("theme")
        val dynamicColor = booleanPreferencesKey("dynamic_color")
        val detailed = booleanPreferencesKey("detailed_explanations")
        val allowLocalDcc = booleanPreferencesKey("allow_local_dcc_hosts")
        val invisible = booleanPreferencesKey("invisible_mode")
        val globalNick = stringPreferencesKey("global_nick")
        val haptics = booleanPreferencesKey("haptics")
        val saveLog = booleanPreferencesKey("save_command_log")
        val searchMode = stringPreferencesKey("search_mode")
        val downloadTree = stringPreferencesKey("download_tree_uri")
        val maxParallel = intPreferencesKey("max_parallel")
        val sameBotDelay = intPreferencesKey("same_bot_delay_sec")
        val offerTimeout = intPreferencesKey("offer_timeout_sec")
        val inactivityTimeout = intPreferencesKey("inactivity_timeout_sec")
        val turbo = booleanPreferencesKey("turbo_ack")
        val passive = booleanPreferencesKey("passive_dcc")
        val portMin = intPreferencesKey("passive_port_min")
        val portMax = intPreferencesKey("passive_port_max")
        val wifiOnly = booleanPreferencesKey("wifi_only")
        val pauseOnChange = booleanPreferencesKey("pause_on_network_change")
        val periodicSync = booleanPreferencesKey("periodic_sync")
        val syncHours = intPreferencesKey("sync_interval_hours")
        val syncWifi = booleanPreferencesKey("sync_wifi_only")
        val verified = stringSetPreferencesKey("verified_steps")
        val consentAt = longPreferencesKey("global_consent_at")
        val consentVersion = stringPreferencesKey("global_consent_version")
        val scope = stringPreferencesKey("search_scope")
        val scopeNetwork = longPreferencesKey("scope_network_id")
        val scopeChannel = stringPreferencesKey("scope_channel")
        val globalInterval = intPreferencesKey("global_interval_min")
        val globalBudget = intPreferencesKey("global_budget_mb")
        val autoList = booleanPreferencesKey("auto_channel_list")
        val pwLive = booleanPreferencesKey("pw_live")
        val autoSources = booleanPreferencesKey("auto_sources")
        val xdcceuLive = booleanPreferencesKey("xdcceu_live")
        val xdcceuConsentAt = longPreferencesKey("xdcceu_consent_at")
    }

    val settings: Flow<AppSettings> = store.data.map { p ->
        val d = AppSettings()
        AppSettings(
            language = p[K.language]?.let { runCatching { AppLanguage.valueOf(it) }.getOrNull() } ?: d.language,
            theme = p[K.theme]?.let { runCatching { ThemeMode.valueOf(it) }.getOrNull() } ?: d.theme,
            dynamicColor = p[K.dynamicColor] ?: d.dynamicColor,
            detailedExplanations = p[K.detailed] ?: d.detailedExplanations,
            allowLocalDccHosts = p[K.allowLocalDcc] ?: d.allowLocalDccHosts,
            invisibleMode = p[K.invisible] ?: d.invisibleMode,
            globalNick = p[K.globalNick] ?: d.globalNick,
            haptics = p[K.haptics] ?: d.haptics,
            saveCommandLog = p[K.saveLog] ?: d.saveCommandLog,
            searchMode = p[K.searchMode]?.let { SearchMode.fromStored(it) } ?: d.searchMode,
            downloadTreeUri = p[K.downloadTree] ?: d.downloadTreeUri,
            maxParallel = (p[K.maxParallel] ?: d.maxParallel).coerceIn(1, 5),
            sameBotDelaySec = (p[K.sameBotDelay] ?: d.sameBotDelaySec).coerceIn(2, 60),
            offerTimeoutSec = (p[K.offerTimeout] ?: d.offerTimeoutSec).coerceIn(30, 600),
            inactivityTimeoutSec = (p[K.inactivityTimeout] ?: d.inactivityTimeoutSec).coerceIn(15, 600),
            turboAck = p[K.turbo] ?: d.turboAck,
            passiveDcc = p[K.passive] ?: d.passiveDcc,
            passivePortMin = (p[K.portMin] ?: d.passivePortMin).coerceIn(1024, 65535),
            passivePortMax = (p[K.portMax] ?: d.passivePortMax).coerceIn(1024, 65535),
            wifiOnly = p[K.wifiOnly] ?: d.wifiOnly,
            pauseOnNetworkChange = p[K.pauseOnChange] ?: d.pauseOnNetworkChange,
            periodicSync = p[K.periodicSync] ?: d.periodicSync,
            syncIntervalHours = (p[K.syncHours] ?: d.syncIntervalHours).let { h -> SYNC_INTERVALS.firstOrNull { it == h } ?: d.syncIntervalHours },
            syncWifiOnly = p[K.syncWifi] ?: d.syncWifiOnly,
            verifiedSteps = p[K.verified] ?: d.verifiedSteps,
            globalConsentAt = (p[K.consentAt] ?: d.globalConsentAt).coerceAtLeast(0),
            globalConsentVersion = p[K.consentVersion] ?: d.globalConsentVersion,
            searchScope = p[K.scope]?.let { runCatching { SearchScope.valueOf(it) }.getOrNull() } ?: d.searchScope,
            scopeNetworkId = p[K.scopeNetwork] ?: d.scopeNetworkId,
            scopeChannel = p[K.scopeChannel] ?: d.scopeChannel,
            globalIntervalMin = (p[K.globalInterval] ?: d.globalIntervalMin).let { m -> GLOBAL_INTERVALS.firstOrNull { it == m } ?: d.globalIntervalMin },
            globalBudgetMb = (p[K.globalBudget] ?: d.globalBudgetMb).coerceIn(0, 100_000),
            autoChannelList = p[K.autoList] ?: d.autoChannelList,
            pwLive = p[K.pwLive] ?: d.pwLive,
            autoSources = p[K.autoSources] ?: d.autoSources,
            xdcceuLive = p[K.xdcceuLive] ?: d.xdcceuLive,
            xdcceuConsentAt = (p[K.xdcceuConsentAt] ?: d.xdcceuConsentAt).coerceAtLeast(0),
        ).let { s ->
            // Without recorded consent global mode does not activate (CONTRACTS §12).
            if (s.searchMode == SearchMode.GLOBAL_INDEX && !s.hasGlobalConsent) s.copy(searchMode = SearchMode.LOCAL_SOURCES) else s
        }
    }

    /** Records the consent (timestamp + notice version) and activates global mode. */
    suspend fun grantGlobalConsent(atMs: Long) = update {
        it.copy(globalConsentAt = atMs, globalConsentVersion = GLOBAL_CONSENT_VERSION, searchMode = SearchMode.GLOBAL_INDEX)
    }

    /** Mode change: GLOBAL_INDEX without consent is refused (false); the UI shows the consent dialog first. */
    suspend fun selectSearchMode(mode: SearchMode): Boolean {
        if (mode == SearchMode.GLOBAL_INDEX && !settings.first().hasGlobalConsent) return false
        update { it.copy(searchMode = mode) }
        return true
    }

    /** "Disable and delete": consent cleared and return to LOCAL_SOURCES (M6_DESIGN §3.9). */
    suspend fun revokeGlobalConsent() = update {
        it.copy(globalConsentAt = 0, globalConsentVersion = "", searchMode = SearchMode.LOCAL_SOURCES)
    }

    /** Returns the global nickname, generating a random one on first use. */
    suspend fun ensureGlobalNick(): String {
        val current = settings.first().globalNick
        if (current.isNotEmpty()) return current
        val n = NickGenerator.random()
        store.edit { it[K.globalNick] = n }
        return n
    }

    suspend fun update(transform: (AppSettings) -> AppSettings) {
        val next = transform(settings.first())
        store.edit { p ->
            p[K.language] = next.language.name
            p[K.theme] = next.theme.name
            p[K.dynamicColor] = next.dynamicColor
            p[K.detailed] = next.detailedExplanations
            p[K.allowLocalDcc] = next.allowLocalDccHosts
            p[K.invisible] = next.invisibleMode
            p[K.globalNick] = next.globalNick
            p[K.haptics] = next.haptics
            p[K.saveLog] = next.saveCommandLog
            p[K.searchMode] = next.searchMode.name
            p[K.downloadTree] = next.downloadTreeUri
            p[K.maxParallel] = next.maxParallel
            p[K.sameBotDelay] = next.sameBotDelaySec
            p[K.offerTimeout] = next.offerTimeoutSec
            p[K.inactivityTimeout] = next.inactivityTimeoutSec
            p[K.turbo] = next.turboAck
            p[K.passive] = next.passiveDcc
            p[K.portMin] = next.passivePortMin
            p[K.portMax] = maxOf(next.passivePortMin, next.passivePortMax)
            p[K.wifiOnly] = next.wifiOnly
            p[K.pauseOnChange] = next.pauseOnNetworkChange
            p[K.periodicSync] = next.periodicSync
            p[K.syncHours] = next.syncIntervalHours
            p[K.syncWifi] = next.syncWifiOnly
            p[K.verified] = next.verifiedSteps
            p[K.consentAt] = next.globalConsentAt
            p[K.consentVersion] = next.globalConsentVersion
            p[K.scope] = next.searchScope.name
            p[K.scopeNetwork] = next.scopeNetworkId
            p[K.scopeChannel] = next.scopeChannel
            p[K.globalInterval] = next.globalIntervalMin
            p[K.globalBudget] = next.globalBudgetMb
            p[K.autoList] = next.autoChannelList
            p[K.pwLive] = next.pwLive
            p[K.autoSources] = next.autoSources
            p[K.xdcceuLive] = next.xdcceuLive
            p[K.xdcceuConsentAt] = next.xdcceuConsentAt
        }
    }

    /**
     * "Restore safe default settings": keeps language, nickname,
     * download folder and the consents already recorded (a piece of data, not
     * a setting); the mode returns to LOCAL_SOURCES.
     */
    suspend fun resetToSafeDefaults() = update {
        AppSettings(
            language = it.language, globalNick = it.globalNick, downloadTreeUri = it.downloadTreeUri, verifiedSteps = it.verifiedSteps,
            globalConsentAt = it.globalConsentAt, globalConsentVersion = it.globalConsentVersion,
            xdcceuConsentAt = it.xdcceuConsentAt,
        )
    }
}
