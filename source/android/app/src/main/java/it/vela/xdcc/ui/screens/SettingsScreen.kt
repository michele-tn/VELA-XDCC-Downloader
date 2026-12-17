package it.vela.xdcc.ui.screens

import android.net.Uri
import androidx.core.net.toUri
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.material.icons.rounded.Folder
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.BugReport
import it.vela.xdcc.diagnostics.LogExporter
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import androidx.compose.material.icons.rounded.Download
import androidx.compose.material.icons.rounded.Remove
import androidx.compose.material.icons.rounded.Sync
import androidx.compose.material.icons.rounded.Wifi
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.ui.res.pluralStringResource
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.input.KeyboardType
import it.vela.xdcc.data.SYNC_INTERVALS
import it.vela.xdcc.download.AndroidPartStorage
import it.vela.xdcc.download.LocalNetworkAccess

import android.widget.Toast
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Info
import androidx.compose.material.icons.rounded.Language
import androidx.compose.material.icons.rounded.Palette
import androidx.compose.material.icons.rounded.RestartAlt
import androidx.compose.material.icons.rounded.Search
import androidx.compose.material.icons.rounded.Security
import androidx.compose.material.icons.rounded.Terminal
import androidx.compose.material.icons.rounded.VisibilityOff
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import it.vela.xdcc.BuildConfig
import it.vela.xdcc.R
import it.vela.xdcc.container
import it.vela.xdcc.data.AppLanguage
import it.vela.xdcc.data.AppSettings
import it.vela.xdcc.data.NickGenerator
import it.vela.xdcc.data.SearchMode
import it.vela.xdcc.data.ThemeMode
import it.vela.xdcc.ui.components.SettingsCard
import it.vela.xdcc.ui.theme.LocalVelaColors
import it.vela.xdcc.ui.theme.Monospace
import kotlinx.coroutines.launch

/**
 * Card-based settings. Only options that have a real effect appear;
 * the others (log saving, vibration) arrive
 * with the corresponding features, instead of being inert controls.
 */
@Composable
fun SettingsScreen(onBack: () -> Unit) {
    val ctx = LocalContext.current
    val repo = ctx.container.settings
    val s by repo.settings.collectAsStateWithLifecycle(initialValue = AppSettings())
    val scope = rememberCoroutineScope()
    var askLocal by remember { mutableStateOf(false) }
    var askReset by remember { mutableStateOf(false) }
    var askTurbo by remember { mutableStateOf(false) }
    var askExport by remember { mutableStateOf(false) }
    var askConsent by remember { mutableStateOf(false) }
    var askXdccEu by remember { mutableStateOf(false) }
    val sourcesList by ctx.container.index.observeSources().collectAsStateWithLifecycle(initialValue = emptyList())
    // Local DCC hosts on Android 17+: the local network access permission is also needed (D-033).
    val localNetLauncher = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { ok ->
        if (!ok) Toast.makeText(ctx, R.string.local_network_denied, Toast.LENGTH_LONG).show()
    }
    // Log export: file chosen by the user (SAF), content already masked.
    val exportPicker = rememberLauncherForActivityResult(ActivityResultContracts.CreateDocument("text/plain")) { uri: Uri? ->
        if (uri != null) {
            val c = ctx.container
            scope.launch {
                val text = withContext(Dispatchers.IO) {
                    LogExporter.build(c.commandLog.entries.value, c.downloads.records.value.values, c.downloadStore.allLog(), System.currentTimeMillis())
                }
                val ok = withContext(Dispatchers.IO) { LogExporter.write(ctx, uri, text) }
                Toast.makeText(ctx, if (ok) R.string.export_done else R.string.export_failed, Toast.LENGTH_SHORT).show()
            }
        }
    }
    fun upd(f: (AppSettings) -> AppSettings) = scope.launch { repo.update(f) }
    // Folder chosen with the system picker (SAF): persistent permission, no global storage access.
    val treePicker = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocumentTree()) { uri: Uri? ->
        if (uri != null) {
            ctx.contentResolver.takePersistableUriPermission(uri, AndroidPartStorage.TREE_FLAGS)
            upd { it.copy(downloadTreeUri = uri.toString()) }
        }
    }

    Scaffold(topBar = { BackTopBar(stringResource(R.string.settings_title), onBack) }) { pad ->
        Column(
            Modifier.padding(pad).fillMaxSize().verticalScroll(rememberScrollState()).padding(start = 16.dp, top = 16.dp, end = 16.dp, bottom = 96.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            SettingsCard(Icons.Rounded.Language, stringResource(R.string.settings_language), stringResource(R.string.settings_language_desc)) {
                val labels = mapOf(
                    AppLanguage.SYSTEM to R.string.lang_SYSTEM, AppLanguage.ITALIAN to R.string.lang_ITALIAN,
                    AppLanguage.ENGLISH to R.string.lang_ENGLISH, AppLanguage.GERMAN to R.string.lang_GERMAN,
                )
                labels.forEach { (lang, res) ->
                    Radio(stringResource(res), s.language == lang, enabled = true) { upd { it.copy(language = lang) } }
                }
            }
            SettingsCard(Icons.Rounded.Search, stringResource(R.string.settings_search), stringResource(R.string.settings_search_desc)) {
                Radio(stringResource(R.string.search_mode_local), s.searchMode == SearchMode.LOCAL_SOURCES, true) {
                    selectMode(ctx, s, SearchMode.LOCAL_SOURCES, {}, scope)
                }
                Radio(stringResource(R.string.search_mode_global), s.searchMode == SearchMode.GLOBAL_INDEX, true) {
                    selectMode(ctx, s, SearchMode.GLOBAL_INDEX, { askConsent = true }, scope)
                }
                Toggle(stringResource(R.string.settings_auto_list), stringResource(R.string.settings_auto_list_desc), s.autoChannelList) { v -> upd { it.copy(autoChannelList = v) } }
                Toggle(stringResource(R.string.settings_pw_live), stringResource(R.string.settings_pw_live_desc), s.pwLive) { v -> upd { it.copy(pwLive = v) } }
                // xdcc.eu: off by default; switching it on needs its separate consent once (D-052).
                Toggle(stringResource(R.string.settings_xdcceu_live), stringResource(R.string.settings_xdcceu_live_desc), s.xdcceuEnabled) { v ->
                    when {
                        !v -> upd { it.copy(xdcceuLive = false) }
                        s.xdcceuConsentAt <= 0 -> askXdccEu = true
                        else -> {
                            ctx.container.search.forgetLive()
                            upd { it.copy(xdcceuLive = true) }
                        }
                    }
                }
                Toggle(stringResource(R.string.settings_auto_sources), stringResource(R.string.settings_auto_sources_desc), s.autoSources) { v -> upd { it.copy(autoSources = v) } }
                GlobalSettingsSection(s) { label, selected, onClick -> Radio(label, selected, true, onClick) }
            }
            SettingsCard(Icons.Rounded.VisibilityOff, stringResource(R.string.settings_identity), stringResource(R.string.settings_identity_desc)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(s.globalNick.ifEmpty { "—" }, style = MaterialTheme.typography.titleMedium.merge(Monospace), modifier = Modifier.weight(1f))
                    OutlinedButton(onClick = { upd { it.copy(globalNick = NickGenerator.random()) } }, modifier = Modifier.heightIn(min = 48.dp)) {
                        Text(stringResource(R.string.settings_identity_regen))
                    }
                }
                Toggle(stringResource(R.string.settings_invisible), stringResource(R.string.settings_invisible_desc), s.invisibleMode) { v -> upd { it.copy(invisibleMode = v) } }
            }
            SettingsCard(Icons.Rounded.Folder, stringResource(R.string.settings_folder), stringResource(R.string.settings_folder_desc)) {
                Text(
                    if (s.downloadTreeUri.isEmpty()) stringResource(R.string.settings_folder_default)
                    else (s.downloadTreeUri.toUri().lastPathSegment ?: s.downloadTreeUri),
                    style = MaterialTheme.typography.titleSmall,
                )
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    OutlinedButton(onClick = { treePicker.launch(null) }, modifier = Modifier.heightIn(min = 48.dp)) { Text(stringResource(R.string.settings_folder_choose)) }
                    if (s.downloadTreeUri.isNotEmpty()) {
                        TextButton(onClick = {
                            val old = s.downloadTreeUri.toUri()
                            if (ctx.contentResolver.persistedUriPermissions.any { it.uri == old }) {
                                ctx.contentResolver.releasePersistableUriPermission(old, AndroidPartStorage.TREE_FLAGS)
                            }
                            upd { it.copy(downloadTreeUri = "") }
                        }, modifier = Modifier.heightIn(min = 48.dp)) { Text(stringResource(R.string.settings_folder_default_use)) }
                    }
                }
            }
            SettingsCard(Icons.Rounded.Download, stringResource(R.string.settings_queue), stringResource(R.string.settings_queue_desc)) {
                Stepper(stringResource(R.string.settings_parallel), s.maxParallel.toString(), s.maxParallel > 1, s.maxParallel < 5,
                    { upd { it.copy(maxParallel = it.maxParallel - 1) } }, { upd { it.copy(maxParallel = it.maxParallel + 1) } })
                Stepper(stringResource(R.string.settings_bot_delay), stringResource(R.string.unit_seconds, s.sameBotDelaySec), s.sameBotDelaySec > 2, s.sameBotDelaySec < 60,
                    { upd { it.copy(sameBotDelaySec = it.sameBotDelaySec - 1) } }, { upd { it.copy(sameBotDelaySec = it.sameBotDelaySec + 1) } })
                Stepper(stringResource(R.string.settings_offer_timeout), stringResource(R.string.unit_seconds, s.offerTimeoutSec), s.offerTimeoutSec > 30, s.offerTimeoutSec < 600,
                    { upd { it.copy(offerTimeoutSec = it.offerTimeoutSec - 30) } }, { upd { it.copy(offerTimeoutSec = it.offerTimeoutSec + 30) } })
                Stepper(stringResource(R.string.settings_inactivity), stringResource(R.string.unit_seconds, s.inactivityTimeoutSec), s.inactivityTimeoutSec > 15, s.inactivityTimeoutSec < 600,
                    { upd { it.copy(inactivityTimeoutSec = it.inactivityTimeoutSec - 15) } }, { upd { it.copy(inactivityTimeoutSec = it.inactivityTimeoutSec + 15) } })
                Toggle(stringResource(R.string.settings_turbo), stringResource(R.string.settings_turbo_desc), s.turboAck) { v ->
                    if (v) askTurbo = true else upd { it.copy(turboAck = false) }
                }
            }
            SettingsCard(Icons.Rounded.Wifi, stringResource(R.string.settings_network), null) {
                Toggle(stringResource(R.string.settings_wifi_only), stringResource(R.string.settings_wifi_only_desc), s.wifiOnly) { v -> upd { it.copy(wifiOnly = v) } }
                Toggle(stringResource(R.string.settings_pause_change), stringResource(R.string.settings_pause_change_desc), s.pauseOnNetworkChange) { v -> upd { it.copy(pauseOnNetworkChange = v) } }
                Toggle(stringResource(R.string.settings_passive), stringResource(R.string.settings_passive_desc), s.passiveDcc) { v -> upd { it.copy(passiveDcc = v) } }
                if (s.passiveDcc) {
                    PortRange(s.passivePortMin, s.passivePortMax) { lo, hi -> upd { it.copy(passivePortMin = lo, passivePortMax = hi) } }
                }
            }
            SettingsCard(Icons.Rounded.Sync, stringResource(R.string.settings_sync), stringResource(R.string.settings_sync_desc)) {
                Toggle(stringResource(R.string.settings_sync_periodic), stringResource(R.string.settings_sync_periodic_desc), s.periodicSync) { v -> upd { it.copy(periodicSync = v) } }
                if (s.periodicSync) {
                    SYNC_INTERVALS.forEach { h ->
                        Radio(pluralStringResource(R.plurals.settings_sync_every, h, h), s.syncIntervalHours == h, true) { upd { it.copy(syncIntervalHours = h) } }
                    }
                    Toggle(stringResource(R.string.settings_sync_wifi), stringResource(R.string.settings_sync_wifi_desc), s.syncWifiOnly) { v -> upd { it.copy(syncWifiOnly = v) } }
                }
            }
            SettingsCard(Icons.Rounded.Security, stringResource(R.string.settings_dcc), null) {
                Toggle(stringResource(R.string.settings_dcc_local), stringResource(R.string.settings_dcc_local_desc), s.allowLocalDccHosts) { v ->
                    if (v) askLocal = true else upd { it.copy(allowLocalDccHosts = false) }
                }
            }
            SettingsCard(Icons.Rounded.Terminal, stringResource(R.string.settings_panel), null) {
                Toggle(stringResource(R.string.settings_detailed), stringResource(R.string.settings_detailed_desc), s.detailedExplanations) { v -> upd { it.copy(detailedExplanations = v) } }
            }
            SettingsCard(Icons.Rounded.BugReport, stringResource(R.string.settings_logs), stringResource(R.string.settings_logs_desc)) {
                OutlinedButton(onClick = { askExport = true }, modifier = Modifier.heightIn(min = 48.dp)) { Text(stringResource(R.string.export_logs)) }
            }
            SettingsCard(Icons.Rounded.Palette, stringResource(R.string.settings_appearance), null) {
                listOf(ThemeMode.SYSTEM to R.string.theme_SYSTEM, ThemeMode.DARK to R.string.theme_DARK, ThemeMode.LIGHT to R.string.theme_LIGHT).forEach { (m, res) ->
                    Radio(stringResource(res), s.theme == m, true) { upd { it.copy(theme = m) } }
                }
                Toggle(stringResource(R.string.settings_dynamic), stringResource(R.string.settings_dynamic_desc), s.dynamicColor) { v -> upd { it.copy(dynamicColor = v) } }
            }
            SettingsCard(Icons.Rounded.Info, stringResource(R.string.settings_info), null) {
                Text(stringResource(R.string.app_full_name), style = MaterialTheme.typography.titleSmall)
                Text(stringResource(R.string.settings_info_version, BuildConfig.VERSION_NAME))
                // Real count of active sources (it used to be a fixed "none" text, false after M2).
                val activeSources = sourcesList.count { it.enabled }
                Text(if (activeSources == 0) stringResource(R.string.settings_info_sources) else pluralStringResource(R.plurals.settings_info_sources_n, activeSources, activeSources))
                Text(stringResource(R.string.settings_info_engine))
                Text(stringResource(R.string.settings_info_privacy))
                Text(stringResource(R.string.legal_notice), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            OutlinedButton(onClick = { askReset = true }, modifier = Modifier.fillMaxWidth().heightIn(min = 56.dp)) {
                androidx.compose.material3.Icon(Icons.Rounded.RestartAlt, contentDescription = null)
                Text(stringResource(R.string.settings_reset), modifier = Modifier.padding(start = 8.dp))
            }
        }
    }
    if (askConsent) GlobalConsentDialog(onDismiss = { askConsent = false })
    if (askXdccEu) XdccEuConsentDialog(onDismiss = { askXdccEu = false })
    if (askLocal) {
        AlertDialog(
            onDismissRequest = { askLocal = false },
            title = { Text(stringResource(R.string.settings_dcc_warning_title)) },
            text = { Text(stringResource(R.string.settings_dcc_warning_body), color = LocalVelaColors.current.warning) },
            confirmButton = {
                TextButton(onClick = {
                    askLocal = false
                    upd { it.copy(allowLocalDccHosts = true) }
                    if (!LocalNetworkAccess.granted(ctx)) localNetLauncher.launch(LocalNetworkAccess.PERMISSION)
                }) { Text(stringResource(R.string.action_confirm)) }
            },
            dismissButton = { TextButton(onClick = { askLocal = false }) { Text(stringResource(R.string.action_cancel)) } },
        )
    }
    if (askExport) {
        AlertDialog(
            onDismissRequest = { askExport = false },
            title = { Text(stringResource(R.string.export_logs)) },
            text = { Text(stringResource(R.string.export_warning)) },
            confirmButton = {
                TextButton(onClick = { askExport = false; exportPicker.launch("vela-log.txt") }) { Text(stringResource(R.string.export_choose)) }
            },
            dismissButton = { TextButton(onClick = { askExport = false }) { Text(stringResource(R.string.action_cancel)) } },
        )
    }
    if (askTurbo) {
        AlertDialog(
            onDismissRequest = { askTurbo = false },
            title = { Text(stringResource(R.string.settings_turbo_warning_title)) },
            text = { Text(stringResource(R.string.settings_turbo_warning_body)) },
            confirmButton = { TextButton(onClick = { askTurbo = false; upd { it.copy(turboAck = true) } }) { Text(stringResource(R.string.action_confirm)) } },
            dismissButton = { TextButton(onClick = { askTurbo = false }) { Text(stringResource(R.string.action_cancel)) } },
        )
    }
    if (askReset) {
        AlertDialog(
            onDismissRequest = { askReset = false },
            title = { Text(stringResource(R.string.settings_reset)) },
            text = { Text(stringResource(R.string.settings_reset_confirm)) },
            confirmButton = {
                TextButton(onClick = {
                    askReset = false
                    scope.launch {
                        repo.resetToSafeDefaults()
                        Toast.makeText(ctx, R.string.settings_reset_done, Toast.LENGTH_SHORT).show()
                    }
                }) { Text(stringResource(R.string.action_confirm)) }
            },
            dismissButton = { TextButton(onClick = { askReset = false }) { Text(stringResource(R.string.action_cancel)) } },
        )
    }
}

@Composable
private fun Radio(label: String, selected: Boolean, enabled: Boolean, onClick: () -> Unit) {
    Row(
        Modifier.fillMaxWidth().heightIn(min = 48.dp).selectable(selected = selected, enabled = enabled, role = Role.RadioButton, onClick = onClick),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        RadioButton(selected = selected, onClick = null, enabled = enabled)
        Text(
            label, modifier = Modifier.padding(start = 12.dp),
            color = if (enabled) MaterialTheme.colorScheme.onSurface else MaterialTheme.colorScheme.onSurfaceVariant,
        )
    }
}

@Composable
private fun Toggle(title: String, desc: String, checked: Boolean, onChange: (Boolean) -> Unit) {
    Row(
        Modifier.fillMaxWidth().heightIn(min = 56.dp).toggleable(value = checked, role = Role.Switch, onValueChange = onChange),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Column(Modifier.weight(1f)) {
            Text(title, style = MaterialTheme.typography.bodyLarge)
            Text(desc, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        Switch(checked = checked, onCheckedChange = null)
    }
}

/** Numeric value with − / +: 48 dp buttons with accessible labels. */
@Composable
private fun Stepper(label: String, value: String, canDec: Boolean, canInc: Boolean, onDec: () -> Unit, onInc: () -> Unit) {
    Row(Modifier.fillMaxWidth().heightIn(min = 56.dp), verticalAlignment = Alignment.CenterVertically) {
        Text(label, style = MaterialTheme.typography.bodyLarge, modifier = Modifier.weight(1f))
        IconButton(onClick = onDec, enabled = canDec) { Icon(Icons.Rounded.Remove, contentDescription = stringResource(R.string.cd_decrease, label)) }
        Text(value, style = MaterialTheme.typography.titleMedium, modifier = Modifier.semantics { contentDescription = "$label: $value" })
        IconButton(onClick = onInc, enabled = canInc) { Icon(Icons.Rounded.Add, contentDescription = stringResource(R.string.cd_increase, label)) }
    }
}

/** Port range for passive DCC: saved only if valid (1024–65535, min ≤ max). */
@Composable
private fun PortRange(min: Int, max: Int, onChange: (Int, Int) -> Unit) {
    var lo by remember(min) { mutableStateOf(min.toString()) }
    var hi by remember(max) { mutableStateOf(max.toString()) }
    val l = lo.toIntOrNull()
    val h = hi.toIntOrNull()
    val valid = l != null && h != null && l in 1024..65535 && h in 1024..65535 && l <= h
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
        OutlinedTextField(
            lo, { lo = it.filter(Char::isDigit).take(5) }, singleLine = true, isError = !valid,
            label = { Text(stringResource(R.string.settings_port_from)) },
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number), modifier = Modifier.weight(1f),
        )
        OutlinedTextField(
            hi, { hi = it.filter(Char::isDigit).take(5) }, singleLine = true, isError = !valid,
            label = { Text(stringResource(R.string.settings_port_to)) },
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number), modifier = Modifier.weight(1f),
        )
    }
    Row(verticalAlignment = Alignment.CenterVertically) {
        Text(
            stringResource(if (valid) R.string.settings_port_hint else R.string.settings_port_invalid),
            style = MaterialTheme.typography.bodySmall,
            color = if (valid) MaterialTheme.colorScheme.onSurfaceVariant else MaterialTheme.colorScheme.error,
            modifier = Modifier.weight(1f),
        )
        TextButton(onClick = { if (l != null && h != null) onChange(l, h) }, enabled = valid && (l != min || h != max), modifier = Modifier.heightIn(min = 48.dp)) {
            Text(stringResource(R.string.action_save))
        }
    }
}
