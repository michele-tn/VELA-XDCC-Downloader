package it.vela.xdcc.ui.screens

import android.content.Context
import android.net.Uri
import android.provider.OpenableColumns
import android.text.format.DateFormat
import android.widget.Toast
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.FileOpen
import androidx.compose.material.icons.rounded.Folder
import androidx.compose.material.icons.rounded.Public
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Checkbox
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.SegmentedButton
import androidx.compose.material3.SegmentedButtonDefaults
import androidx.compose.material3.SingleChoiceSegmentedButtonRow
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
import androidx.compose.ui.res.pluralStringResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import it.vela.xdcc.R
import it.vela.xdcc.container
import it.vela.xdcc.data.AppSettings
import it.vela.xdcc.data.GLOBAL_BUDGETS
import it.vela.xdcc.data.GlobalSourceEntity
import it.vela.xdcc.data.GlobalSyncState
import it.vela.xdcc.data.SearchMode
import it.vela.xdcc.data.SearchOutcome
import it.vela.xdcc.data.SearchScope
import it.vela.xdcc.data.SourceEntity
import it.vela.xdcc.data.SourceKind
import it.vela.xdcc.irc.SizeFormat
import it.vela.xdcc.search.SearchUi
import it.vela.xdcc.sources.PacklistFetcher
import it.vela.xdcc.ui.Texts
import it.vela.xdcc.ui.components.EmptyState
import it.vela.xdcc.ui.theme.LocalVelaColors
import it.vela.xdcc.ui.theme.VelaShapes
import kotlinx.coroutines.flow.flowOf
import kotlinx.coroutines.launch
import java.text.NumberFormat
import java.time.LocalDate
import java.time.ZoneId

/** Consent dialog for global mode (M6_DESIGN §1): without "Enable" the mode is not activated. */
@Composable
fun GlobalConsentDialog(onDismiss: () -> Unit) {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(R.string.global_consent_title)) },
        text = { Text(stringResource(R.string.global_consent_body), modifier = Modifier.verticalScroll(rememberScrollState())) },
        confirmButton = {
            TextButton(onClick = {
                onDismiss()
                scope.launch { ctx.container.settings.grantGlobalConsent(System.currentTimeMillis()) }
            }) { Text(stringResource(R.string.global_consent_accept)) }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(R.string.action_cancel)) } },
    )
}

/**
 * Separate consent for xdcc.eu (D-052): what is sent, where, what is stored, how to undo it.
 * "Turn on" stays disabled until the user declares their right of use (error prevention,
 * Nielsen heuristic 5). Accepting records the consent time once and switches the search on.
 */
@Composable
fun XdccEuConsentDialog(onDismiss: () -> Unit) {
    val ctx = LocalContext.current
    var rights by remember { mutableStateOf(false) }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(R.string.xdcceu_consent_title)) },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(stringResource(R.string.xdcceu_consent_body))
                Row(
                    Modifier.fillMaxWidth().heightIn(min = 48.dp).toggleable(rights, role = Role.Checkbox) { rights = it },
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Checkbox(checked = rights, onCheckedChange = null)
                    Text(stringResource(R.string.xdcceu_consent_rights), modifier = Modifier.padding(start = 12.dp))
                }
            }
        },
        confirmButton = {
            TextButton(onClick = {
                onDismiss()
                ctx.container.search.forgetLive()
                // Application scope: the dialog leaves the composition right after this click.
                ctx.container.scope.launch {
                    val at = System.currentTimeMillis()
                    ctx.container.settings.update { it.copy(xdcceuLive = true, xdcceuConsentAt = if (it.xdcceuConsentAt > 0) it.xdcceuConsentAt else at) }
                }
            }, enabled = rights, modifier = Modifier.heightIn(min = 48.dp)) { Text(stringResource(R.string.xdcceu_consent_accept)) }
        },
        dismissButton = { TextButton(onClick = onDismiss, modifier = Modifier.heightIn(min = 48.dp)) { Text(stringResource(R.string.action_cancel)) } },
    )
}

/** true if [NoResultsHelp] has something to say for this state (callers hide the generic empty state then). */
fun noResultsHelpVisible(ui: SearchUi, s: AppSettings): Boolean {
    val empty = s.searchMode == SearchMode.GLOBAL_INDEX && ui.queried && ui.total == 0 && !ui.loading && !ui.liveRunning
    return empty && (ui.widerTotal > 0 || !s.xdcceuEnabled || ui.receivedUnmatched)
}

/**
 * Honest empty state of the global search (D-054): why nothing is shown and what to do next.
 * Recognition rather than recall (Nielsen 6) and help users recover (Nielsen 9): each reason in
 * plain words next to the one action that fixes it (widen the scope, turn on xdcc.eu, use fewer
 * words); no action is offered that would not change the outcome.
 */
@Composable
fun NoResultsHelp(ui: SearchUi, s: AppSettings, modifier: Modifier = Modifier) {
    val c = LocalContext.current.container
    var askXdccEu by remember { mutableStateOf(false) }
    if (askXdccEu) XdccEuConsentDialog(onDismiss = { askXdccEu = false })
    if (!noResultsHelpVisible(ui, s)) return
    val narrowed = ui.widerTotal > 0
    Column(modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(6.dp)) {
        if (narrowed) {
            Text(pluralStringResource(R.plurals.search_none_in_scope, ui.widerTotal, ui.widerTotal), style = MaterialTheme.typography.bodyMedium, color = LocalVelaColors.current.warning)
            OutlinedButton(
                onClick = { c.scope.launch { c.settings.update { it.copy(searchScope = SearchScope.GLOBALNET) } } },
                modifier = Modifier.heightIn(min = 48.dp),
            ) {
                Icon(Icons.Rounded.Public, contentDescription = null)
                Spacer(Modifier.width(8.dp))
                Text(stringResource(R.string.action_search_globalnet))
            }
        }
        if (!s.xdcceuEnabled) {
            Text(stringResource(R.string.search_hint_xdcceu_off), style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
            OutlinedButton(
                onClick = {
                    // Consent first, once; the switch then triggers a fresh live search (AppContainer).
                    if (s.xdcceuConsentAt <= 0) askXdccEu = true
                    else c.scope.launch { c.settings.update { it.copy(xdcceuLive = true) } }
                },
                modifier = Modifier.heightIn(min = 48.dp),
            ) {
                Icon(Icons.Rounded.Public, contentDescription = null)
                Spacer(Modifier.width(8.dp))
                Text(stringResource(R.string.action_enable_xdcceu))
            }
        }
        if (ui.receivedUnmatched && !narrowed) {
            Text(stringResource(R.string.search_hint_unmatched), style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
    }
}

/** Mode selection from the selector: global goes through consent if it is missing (CONTRACTS §12). */
fun selectMode(ctx: Context, settings: AppSettings, mode: SearchMode, askConsent: () -> Unit, scope: kotlinx.coroutines.CoroutineScope) {
    if (mode == SearchMode.GLOBAL_INDEX && !settings.hasGlobalConsent) {
        askConsent()
        return
    }
    scope.launch { ctx.container.settings.selectSearchMode(mode) }
}

/** "Add endpoint": manifest URL + mandatory checkbox on the right to use (M6_DESIGN §5). */
@Composable
fun AddEndpointDialog(onDismiss: () -> Unit) {
    val ctx = LocalContext.current
    var url by remember { mutableStateOf("") }
    var rights by remember { mutableStateOf(false) }
    val urlOk = PacklistFetcher.validate(url)
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(R.string.add_endpoint_title)) },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedTextField(
                    url, { url = it.trim() }, singleLine = true, isError = url.isNotEmpty() && !urlOk,
                    label = { Text(stringResource(R.string.add_endpoint_url)) },
                    supportingText = if (url.isNotEmpty() && !urlOk) ({ Text(Texts.errorByCode(ctx, "IDX-URL").cause) }) else null,
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri),
                    modifier = Modifier.fillMaxWidth(),
                )
                Row(
                    Modifier.fillMaxWidth().heightIn(min = 48.dp).toggleable(rights, role = Role.Checkbox) { rights = it },
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Checkbox(checked = rights, onCheckedChange = null)
                    Text(stringResource(R.string.add_endpoint_rights), modifier = Modifier.padding(start = 12.dp))
                }
                Text(stringResource(R.string.add_endpoint_hint), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
        },
        confirmButton = {
            TextButton(onClick = { onDismiss(); ctx.container.addGlobalEndpoint(url) }, enabled = urlOk && rights) {
                Text(stringResource(R.string.action_add))
            }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(R.string.action_cancel)) } },
    )
}

private fun displayName(ctx: Context, uri: Uri): String =
    ctx.contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use { c ->
        if (c.moveToFirst()) c.getString(0) else null
    } ?: (uri.lastPathSegment ?: "snapshot")

/** System picker (SAF) for "Import snapshot": one-time read of the chosen file, outcome in a notice. */
@Composable
fun rememberSnapshotImport(): () -> Unit {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    val launcher = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri: Uri? ->
        if (uri != null) {
            scope.launch {
                val code = ctx.container.globalSync.importSnapshot(displayName(ctx, uri)) { ctx.contentResolver.openInputStream(uri) }
                if (code != null) Toast.makeText(ctx, Texts.errorByCode(ctx, code).what, Toast.LENGTH_LONG).show()
            }
        }
    }
    return { launcher.launch(arrayOf("application/json", "application/gzip", "application/x-gzip", "application/octet-stream")) }
}

private fun stateLabel(state: String) = when (state) {
    GlobalSyncState.CHECKING.name -> R.string.global_state_checking
    GlobalSyncState.DOWNLOADING.name -> R.string.global_state_downloading
    GlobalSyncState.VALIDATING.name -> R.string.global_state_validating
    GlobalSyncState.APPLYING.name -> R.string.global_state_applying
    GlobalSyncState.ERROR_RETRYABLE.name -> R.string.global_state_error_retryable
    GlobalSyncState.ERROR_FINAL.name -> R.string.global_state_error_final
    GlobalSyncState.DISABLED.name -> R.string.global_state_disabled
    else -> R.string.global_state_idle
}

/** Provenance label of a source: manifest publisher for global ones, user-chosen name for the others. */
fun sourceLabels(sources: List<SourceEntity>, states: List<GlobalSourceEntity>): Map<Long, String> {
    val pub = states.associate { it.sourceId to it.publisher }
    return sources.associate { s -> s.id to (pub[s.id]?.takeIf { it.isNotBlank() } ?: s.label.ifBlank { s.network }) }
}

private fun formatNext(ctx: Context, atMs: Long): String {
    val sameDay = atMs - System.currentTimeMillis() < 20 * 3_600_000L
    return if (sameDay) DateFormat.getTimeFormat(ctx).format(atMs) else DateFormat.getMediumDateFormat(ctx).format(atMs) + " " + DateFormat.getTimeFormat(ctx).format(atMs)
}

/**
 * Settings → Search, global part (M6_DESIGN §5): sources with status,
 * detail and bytes; cadence; monthly limit; add/import;
 * manual update; deactivation with deletion.
 */
@Composable
fun GlobalSettingsSection(s: AppSettings, radio: @Composable (String, Boolean, () -> Unit) -> Unit) {
    val ctx = LocalContext.current
    val c = ctx.container
    val scope = rememberCoroutineScope()
    val sources by c.index.observeSources().collectAsStateWithLifecycle(initialValue = emptyList())
    val states by c.globalStore.observeStates().collectAsStateWithLifecycle(initialValue = emptyList())
    val running by c.globalSync.running.collectAsStateWithLifecycle()
    val globals = sources.filter { SourceKind.isGlobal(it.kind) }
    val byId = states.associateBy { it.sourceId }
    var adding by remember { mutableStateOf(false) }
    var askBudget by remember { mutableStateOf<Long?>(null) }
    var askDelete by remember { mutableStateOf<SourceEntity?>(null) }
    var askDisable by remember { mutableStateOf(false) }
    val importSnapshot = rememberSnapshotImport()

    Text(stringResource(R.string.settings_global_sources), style = MaterialTheme.typography.titleSmall, modifier = Modifier.padding(top = 8.dp))
    if (globals.isEmpty()) {
        Text(stringResource(R.string.settings_global_none), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
    }
    globals.forEach { src ->
        val st = byId[src.id]
        val isRunning = src.id in running
        Column(Modifier.fillMaxWidth().padding(vertical = 4.dp), verticalArrangement = Arrangement.spacedBy(2.dp)) {
            Text(stringResource(R.string.global_attribution, st?.publisher?.takeIf { it.isNotBlank() } ?: src.label), style = MaterialTheme.typography.bodyLarge)
            st?.homepage?.let { Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1) }
            val stateText = stringResource(stateLabel(st?.state ?: GlobalSyncState.IDLE.name))
            val err = st?.lastError?.takeIf { st.state == GlobalSyncState.ERROR_RETRYABLE.name || st.state == GlobalSyncState.ERROR_FINAL.name }
            Text(
                if (err != null) "$stateText · ${Texts.errorByCode(ctx, err).what} (${err})" else stateText,
                style = MaterialTheme.typography.bodyMedium,
                color = if (err != null) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurface,
            )
            if (err != null) Text(Texts.errorByCode(ctx, err).action, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            val next = when {
                src.kind == SourceKind.GLOBAL_SNAPSHOT.name || s.globalIntervalMin == 0 -> stringResource(R.string.global_next_manual)
                st?.nextCheckAt != null -> formatNext(ctx, st.nextCheckAt ?: 0L)
                else -> "—"
            }
            Text(
                stringResource(
                    R.string.global_source_detail, NumberFormat.getIntegerInstance().format(src.packCount),
                    src.lastSuccessAt?.let { Texts.ago(ctx, it) } ?: stringResource(R.string.search_index_never), next,
                ),
                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            if (st != null) {
                val day = LocalDate.now(ZoneId.systemDefault()).dayOfMonth.coerceAtLeast(1)
                Text(
                    stringResource(R.string.global_source_bytes, SizeFormat.human(st.bytesLast), SizeFormat.human(st.bytesMonth), SizeFormat.human(st.bytesMonth / day * 30)),
                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                if (src.kind == SourceKind.GLOBAL_ENDPOINT.name) {
                    OutlinedButton(onClick = {
                        when {
                            isRunning -> Toast.makeText(ctx, R.string.global_update_running, Toast.LENGTH_SHORT).show()
                            st?.lastError == "IDX-BUDGET" && st.state == GlobalSyncState.ERROR_RETRYABLE.name -> askBudget = src.id
                            !c.updateGlobalNow(src.id, ignoreBudget = false) -> Toast.makeText(ctx, R.string.global_update_running, Toast.LENGTH_SHORT).show()
                        }
                    }, modifier = Modifier.heightIn(min = 48.dp)) { Text(stringResource(R.string.action_update_now)) }
                }
                TextButton(onClick = { askDelete = src }, enabled = !isRunning, modifier = Modifier.heightIn(min = 48.dp)) { Text(stringResource(R.string.action_delete)) }
            }
        }
    }
    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        OutlinedButton(onClick = { adding = true }, modifier = Modifier.heightIn(min = 48.dp)) {
            Icon(Icons.Rounded.Add, contentDescription = null)
            Spacer(Modifier.width(6.dp))
            Text(stringResource(R.string.action_add_endpoint))
        }
        OutlinedButton(onClick = importSnapshot, modifier = Modifier.heightIn(min = 48.dp)) {
            Icon(Icons.Rounded.FileOpen, contentDescription = null)
            Spacer(Modifier.width(6.dp))
            Text(stringResource(R.string.action_import_snapshot))
        }
    }
    Text(stringResource(R.string.settings_global_interval), style = MaterialTheme.typography.titleSmall, modifier = Modifier.padding(top = 8.dp))
    val intervalLabels = mapOf(15 to R.string.interval_15m, 60 to R.string.interval_1h, 360 to R.string.interval_6h, 0 to R.string.interval_manual)
    intervalLabels.forEach { (m, res) ->
        radio(stringResource(res), s.globalIntervalMin == m) { scope.launch { c.settings.update { it.copy(globalIntervalMin = m) } } }
    }
    Text(stringResource(R.string.settings_global_budget), style = MaterialTheme.typography.titleSmall, modifier = Modifier.padding(top = 8.dp))
    GLOBAL_BUDGETS.forEach { mb ->
        radio(if (mb == 0) stringResource(R.string.budget_none) else stringResource(R.string.budget_mb, mb), s.globalBudgetMb == mb) {
            scope.launch { c.settings.update { it.copy(globalBudgetMb = mb) } }
        }
    }
    if (globals.isNotEmpty() || s.hasGlobalConsent) {
        OutlinedButton(onClick = { askDisable = true }, modifier = Modifier.fillMaxWidth().heightIn(min = 48.dp)) {
            Text(stringResource(R.string.action_disable_global), color = MaterialTheme.colorScheme.error)
        }
    }

    if (adding) AddEndpointDialog(onDismiss = { adding = false })
    askBudget?.let { id ->
        AlertDialog(
            onDismissRequest = { askBudget = null },
            title = { Text(stringResource(R.string.action_update_now)) },
            text = { Text(Texts.errorByCode(ctx, "IDX-BUDGET").let { "${it.what}\n${it.cause}" }) },
            confirmButton = {
                TextButton(onClick = {
                    askBudget = null
                    if (!c.updateGlobalNow(id, ignoreBudget = true)) Toast.makeText(ctx, R.string.global_update_running, Toast.LENGTH_SHORT).show()
                }) { Text(stringResource(R.string.action_confirm)) }
            },
            dismissButton = { TextButton(onClick = { askBudget = null }) { Text(stringResource(R.string.action_cancel)) } },
        )
    }
    askDelete?.let { src ->
        AlertDialog(
            onDismissRequest = { askDelete = null },
            title = { Text(stringResource(R.string.action_delete)) },
            text = { Text(stringResource(R.string.global_attribution, byId[src.id]?.publisher ?: src.label)) },
            confirmButton = {
                TextButton(onClick = { askDelete = null; scope.launch { c.deleteGlobalSource(src.id) } }) { Text(stringResource(R.string.action_delete)) }
            },
            dismissButton = { TextButton(onClick = { askDelete = null }) { Text(stringResource(R.string.action_cancel)) } },
        )
    }
    if (askDisable) {
        AlertDialog(
            onDismissRequest = { askDisable = false },
            title = { Text(stringResource(R.string.action_disable_global)) },
            text = { Text(stringResource(R.string.disable_global_confirm)) },
            confirmButton = {
                TextButton(onClick = { askDisable = false; scope.launch { c.disableGlobalIndex() } }) { Text(stringResource(R.string.action_confirm)) }
            },
            dismissButton = { TextButton(onClick = { askDisable = false }) { Text(stringResource(R.string.action_cancel)) } },
        )
    }
}

/** Mode selector (Search): two-segment, global asks for consent if missing. */
@Composable
fun ModeSelector(s: AppSettings) {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    var consent by remember { mutableStateOf(false) }
    // Common height: with large text the labels wrap and the segments ended up misaligned (emulator, 200% scale).
    SingleChoiceSegmentedButtonRow(Modifier.fillMaxWidth().height(IntrinsicSize.Min)) {
        SegmentedButton(
            selected = s.searchMode == SearchMode.LOCAL_SOURCES, onClick = { selectMode(ctx, s, SearchMode.LOCAL_SOURCES, {}, scope) },
            shape = SegmentedButtonDefaults.itemShape(0, 2), modifier = Modifier.fillMaxHeight(),
            icon = { Icon(Icons.Rounded.Folder, contentDescription = null) },
            label = { Text(stringResource(R.string.search_mode_local)) },
        )
        SegmentedButton(
            selected = s.searchMode == SearchMode.GLOBAL_INDEX, onClick = { selectMode(ctx, s, SearchMode.GLOBAL_INDEX, { consent = true }, scope) },
            shape = SegmentedButtonDefaults.itemShape(1, 2), modifier = Modifier.fillMaxHeight(),
            icon = { Icon(Icons.Rounded.Public, contentDescription = null) },
            label = { Text(stringResource(R.string.search_mode_global)) },
        )
    }
    if (consent) GlobalConsentDialog(onDismiss = { consent = false })
}

/**
 * Scope of the global mode (CONTRACTS §14): three-segment, network and
 * channel from the directory, "N channels on M networks" count always visible,
 * access to exclusions. Changing scope does not touch query and filters.
 */
@Composable
fun ScopeSection(s: AppSettings, onExclusions: () -> Unit) {
    val ctx = LocalContext.current
    val c = ctx.container
    val scope = rememberCoroutineScope()
    val networks by c.directory.observeNetworks().collectAsStateWithLifecycle(initialValue = emptyList())
    val net = networks.firstOrNull { it.id == s.scopeNetworkId }
    val channels by remember(s.scopeNetworkId) {
        if (s.scopeNetworkId > 0) c.directory.observeChannels(s.scopeNetworkId, "") else flowOf(emptyList())
    }.collectAsStateWithLifecycle(initialValue = emptyList())
    val counts = remember(s.searchScope, s.scopeNetworkId, s.scopeChannel) { c.directory.scopeCounts(s.searchScope, s.scopeNetworkId, s.scopeChannel) }
    val nChannels by counts.first.collectAsStateWithLifecycle(initialValue = 0)
    val nNetworks by counts.second.collectAsStateWithLifecycle(initialValue = 0)
    fun upd(f: (AppSettings) -> AppSettings) = scope.launch { c.settings.update(f) }

    Text(stringResource(R.string.search_scope_label), style = MaterialTheme.typography.titleSmall)
    val scopes = listOf(SearchScope.SINGLE_CHANNEL to R.string.search_scope_single, SearchScope.GLOBAL_CHANNELS to R.string.search_scope_global, SearchScope.GLOBALNET to R.string.search_scope_globalnet)
    SingleChoiceSegmentedButtonRow(Modifier.fillMaxWidth().height(IntrinsicSize.Min)) {
        scopes.forEachIndexed { i, (sc, res) ->
            SegmentedButton(
                selected = s.searchScope == sc, onClick = { upd { it.copy(searchScope = sc) } },
                shape = SegmentedButtonDefaults.itemShape(i, scopes.size), modifier = Modifier.fillMaxHeight(),
                label = { Text(stringResource(res)) },
            )
        }
    }
    if (s.searchScope != SearchScope.GLOBALNET) {
        if (networks.isEmpty()) {
            Text(stringResource(R.string.search_scope_none), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        } else {
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Picker(stringResource(R.string.search_scope_network), net?.name, networks.map { it.id to it.name }) { id ->
                    upd { it.copy(scopeNetworkId = id, scopeChannel = "") }
                }
                if (s.searchScope == SearchScope.SINGLE_CHANNEL && net != null) {
                    Picker(stringResource(R.string.search_scope_channel), s.scopeChannel.ifEmpty { null }, channels.mapIndexed { i, ch -> i.toLong() to ch.name }) { i ->
                        channels.getOrNull(i.toInt())?.let { ch -> upd { it.copy(scopeChannel = ch.name) } }
                    }
                }
            }
            if (net == null) Text(stringResource(R.string.search_scope_none), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
    }
    Row(verticalAlignment = Alignment.CenterVertically) {
        Text(stringResource(R.string.search_scope_count, nChannels, nNetworks), style = MaterialTheme.typography.bodyMedium, modifier = Modifier.weight(1f))
        TextButton(onClick = onExclusions, modifier = Modifier.heightIn(min = 48.dp)) { Text(stringResource(R.string.search_scope_exclusions)) }
    }
}

@Composable
private fun Picker(label: String, current: String?, options: List<Pair<Long, String>>, onPick: (Long) -> Unit) {
    var open by remember { mutableStateOf(false) }
    Column {
        OutlinedButton(onClick = { open = true }, modifier = Modifier.heightIn(min = 48.dp)) { Text(current?.let { "$label: $it" } ?: label, maxLines = 1) }
        DropdownMenu(expanded = open, onDismissRequest = { open = false }) {
            options.forEach { (id, name) -> DropdownMenuItem(text = { Text(name) }, onClick = { open = false; onPick(id) }) }
        }
    }
}

/** Index status row: "Index: <publisher | n sources> · updated … · N packs" (M6_DESIGN §5). */
@Composable
fun IndexStatusLine(total: Int) {
    val ctx = LocalContext.current
    val c = ctx.container
    val sources by c.index.observeSources().collectAsStateWithLifecycle(initialValue = emptyList())
    val states by c.globalStore.observeStates().collectAsStateWithLifecycle(initialValue = emptyList())
    val globals = sources.filter { SourceKind.isGlobal(it.kind) }
    val name = if (globals.size == 1) sourceLabels(globals, states)[globals[0].id].orEmpty()
    else pluralStringResource(R.plurals.search_index_sources, sources.size, sources.size)
    val last = sources.mapNotNull { it.lastSuccessAt }.maxOrNull()
    Text(
        stringResource(R.string.search_index_status, name, last?.let { Texts.ago(ctx, it) } ?: stringResource(R.string.search_index_never), NumberFormat.getIntegerInstance().format(total)),
        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
    )
}

/** Typed empty states of global mode with the three actions (CONTRACTS §12): never fake results. */
@Composable
fun GlobalOutcomeState(outcome: SearchOutcome) {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    var adding by remember { mutableStateOf(false) }
    val importSnapshot = rememberSnapshotImport()
    when (outcome) {
        SearchOutcome.OK -> Unit
        SearchOutcome.INDEX_STALE -> Text(stringResource(R.string.search_global_stale), style = MaterialTheme.typography.bodyMedium, color = LocalVelaColors.current.warning)
        SearchOutcome.INDEX_MISSING, SearchOutcome.INDEX_UNAUTHORIZED -> {
            val missing = outcome == SearchOutcome.INDEX_MISSING
            EmptyState(
                Icons.Rounded.Public,
                stringResource(if (missing) R.string.search_global_missing_title else R.string.search_global_unauthorized_title),
                stringResource(if (missing) R.string.search_global_missing_body else R.string.search_global_unauthorized_body),
            )
            Button(onClick = { adding = true }, shape = VelaShapes.button, modifier = Modifier.fillMaxWidth().heightIn(min = 56.dp)) {
                Text(stringResource(R.string.action_add_endpoint))
            }
            OutlinedButton(onClick = importSnapshot, shape = VelaShapes.button, modifier = Modifier.fillMaxWidth().heightIn(min = 56.dp)) {
                Text(stringResource(R.string.action_import_snapshot))
            }
            TextButton(onClick = { scope.launch { ctx.container.settings.selectSearchMode(SearchMode.LOCAL_SOURCES) } }, modifier = Modifier.fillMaxWidth().heightIn(min = 48.dp)) {
                Text(stringResource(R.string.action_switch_local))
            }
        }
    }
    if (adding) AddEndpointDialog(onDismiss = { adding = false })
}
