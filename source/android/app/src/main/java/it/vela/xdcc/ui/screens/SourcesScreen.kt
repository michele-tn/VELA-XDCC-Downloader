package it.vela.xdcc.ui.screens

import android.net.Uri
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.Source
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Card
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExtendedFloatingActionButton
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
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
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import it.vela.xdcc.R
import it.vela.xdcc.ui.components.velaCardColors
import it.vela.xdcc.container
import it.vela.xdcc.data.ServerProfile
import it.vela.xdcc.data.SourceEntity
import it.vela.xdcc.data.SourceKind
import it.vela.xdcc.sources.PacklistFetcher
import it.vela.xdcc.sources.SyncOutcome
import it.vela.xdcc.ui.Texts
import it.vela.xdcc.ui.components.EmptyState
import it.vela.xdcc.ui.theme.VelaShapes
import kotlinx.coroutines.launch

private fun kindLabel(k: String) = when (k) {
    SourceKind.CHANNEL_ANNOUNCE.name -> R.string.source_kind_announce
    SourceKind.PACKLIST_URL.name -> R.string.source_kind_url
    else -> R.string.source_kind_file
}

/**
 * Search sources: none preloaded. Announcements
 * in channels (read from traffic already received), packlist URL (updated
 * on request) and imported files. Each source shows when it was
 * updated and the last error, without blocking the others.
 */
@Composable
fun SourcesScreen(onBack: () -> Unit, onAddServer: () -> Unit) {
    val ctx = LocalContext.current
    val c = ctx.container
    // Global index sources are managed in Settings → Search (M6_DESIGN §5).
    val allSources by c.index.observeSources().collectAsStateWithLifecycle(initialValue = emptyList())
    val sources = remember(allSources) { allSources.filterNot { SourceKind.isGlobal(it.kind) } }
    val profiles by c.servers.observeProfiles().collectAsStateWithLifecycle(initialValue = emptyList())
    val syncing by c.sourceSync.syncing.collectAsStateWithLifecycle()
    val last by c.sourceSync.last.collectAsStateWithLifecycle()
    var adding by remember { mutableStateOf(false) }
    var askDelete by remember { mutableStateOf<SourceEntity?>(null) }
    var importFor by remember { mutableLongStateOf(-1L) }
    val scope = rememberCoroutineScope()
    val picker = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri: Uri? ->
        val id = importFor
        if (uri != null && id >= 0) scope.launch { c.sourceSync.importFile(id, uri) }
    }

    Scaffold(
        topBar = { BackTopBar(stringResource(R.string.more_sources), onBack) },
        floatingActionButton = {
            val label = stringResource(R.string.action_add_source)
            ExtendedFloatingActionButton(
                onClick = { adding = true }, icon = { Icon(Icons.Rounded.Add, contentDescription = null) }, text = { Text(label) },
                modifier = Modifier.semantics { contentDescription = label },
            )
        },
    ) { pad ->
        if (sources.isEmpty()) {
            Column(Modifier.padding(pad).fillMaxSize().padding(16.dp), verticalArrangement = Arrangement.Center) {
                EmptyState(Icons.Rounded.Source, stringResource(R.string.sources_empty_title), stringResource(R.string.sources_empty_body))
            }
        } else {
            LazyColumn(Modifier.padding(pad), contentPadding = PaddingValues(16.dp, 8.dp, 16.dp, 96.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                items(sources, key = { it.id }) { s ->
                    SourceCard(
                        s, syncing = s.id in syncing, outcome = last[s.id],
                        onSync = { scope.launch { c.sourceSync.syncUrl(s.id) } },
                        onImport = { importFor = s.id; picker.launch(arrayOf("text/*", "application/json", "text/html")) },
                        onToggle = { on -> scope.launch { c.index.updateSource(s.copy(enabled = on)) } },
                        onDelete = { askDelete = s },
                    )
                }
            }
        }
    }

    if (adding) {
        AddSourceDialog(
            profiles = profiles,
            onAddServer = { adding = false; onAddServer() },
            onDismiss = { adding = false },
            onCreate = { src ->
                adding = false
                scope.launch {
                    val id = c.index.addSource(src)
                    when (src.kind) {
                        SourceKind.PACKLIST_URL.name -> c.sourceSync.syncUrl(id)
                        SourceKind.FILE_IMPORT.name -> { importFor = id; picker.launch(arrayOf("text/*", "application/json", "text/html")) }
                        else -> Unit
                    }
                }
            },
        )
    }
    askDelete?.let { s ->
        AlertDialog(
            onDismissRequest = { askDelete = null },
            title = { Text(stringResource(R.string.source_delete_title)) },
            text = { Text(pluralStringResource(R.plurals.source_delete_body, s.packCount, s.packCount, s.label)) },
            confirmButton = { TextButton(onClick = { scope.launch { c.index.deleteSource(s.id) }; askDelete = null }) { Text(stringResource(R.string.action_delete)) } },
            dismissButton = { TextButton(onClick = { askDelete = null }) { Text(stringResource(R.string.action_cancel)) } },
        )
    }
}

@Composable
private fun SourceCard(
    s: SourceEntity,
    syncing: Boolean,
    outcome: SyncOutcome?,
    onSync: () -> Unit,
    onImport: () -> Unit,
    onToggle: (Boolean) -> Unit,
    onDelete: () -> Unit,
) {
    val ctx = LocalContext.current
    Card(shape = VelaShapes.card, colors = velaCardColors(), modifier = Modifier.fillMaxWidth()) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text(s.label, style = MaterialTheme.typography.titleMedium)
                    Text(
                        listOfNotNull(stringResource(kindLabel(s.kind)), s.network, s.channel.ifEmpty { null }, s.bot.ifEmpty { null }).joinToString(" · "),
                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
                Switch(checked = s.enabled, onCheckedChange = onToggle)
            }
            if (s.kind == SourceKind.PACKLIST_URL.name) Text(s.url, style = MaterialTheme.typography.bodySmall, maxLines = 1)
            Text(
                pluralStringResource(R.plurals.source_packs, s.packCount, s.packCount) + " · " +
                    (s.lastSuccessAt?.let { stringResource(R.string.source_updated, Texts.ago(ctx, it)) } ?: stringResource(R.string.source_never)),
                style = MaterialTheme.typography.bodySmall,
            )
            if (s.kind == SourceKind.CHANNEL_ANNOUNCE.name) {
                Text(stringResource(R.string.source_announce_note), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            s.lastError?.let { code ->
                val e = Texts.errorByCode(ctx, code)
                Text("${e.what} ${e.action} ($code)", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error)
            }
            if (outcome is SyncOutcome.Done) {
                Text(pluralStringResource(R.plurals.source_sync_done, outcome.packs, outcome.packs, outcome.skipped), style = MaterialTheme.typography.bodySmall)
            }
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                when (s.kind) {
                    SourceKind.PACKLIST_URL.name -> OutlinedButton(onClick = onSync, enabled = !syncing && s.enabled, modifier = Modifier.heightIn(min = 48.dp)) {
                        Text(if (syncing) stringResource(R.string.source_syncing) else stringResource(R.string.action_update))
                    }
                    SourceKind.FILE_IMPORT.name -> OutlinedButton(onClick = onImport, enabled = !syncing, modifier = Modifier.heightIn(min = 48.dp)) {
                        Text(if (syncing) stringResource(R.string.source_syncing) else stringResource(R.string.action_import_file))
                    }
                }
                TextButton(onClick = onDelete, modifier = Modifier.heightIn(min = 48.dp)) { Text(stringResource(R.string.action_delete)) }
            }
        }
    }
}

@Composable
private fun AddSourceDialog(profiles: List<ServerProfile>, onAddServer: () -> Unit, onDismiss: () -> Unit, onCreate: (SourceEntity) -> Unit) {
    var kind by remember { mutableStateOf(SourceKind.CHANNEL_ANNOUNCE) }
    var profile by remember { mutableStateOf(profiles.firstOrNull()) }
    var menu by remember { mutableStateOf(false) }
    var channel by remember { mutableStateOf("") }
    var bot by remember { mutableStateOf("") }
    var url by remember { mutableStateOf("") }
    var label by remember { mutableStateOf("") }
    val channelOk = channel.isEmpty() || (channel.length in 2..50 && channel[0] in "#&" && channel.none { it == ' ' || it == ',' || it == '\u0007' })
    val botOk = bot.isEmpty() || Regex("""[A-Za-z\[\]\\`_^{|}][A-Za-z0-9\[\]\\`_^{|}\-]{0,63}""").matches(bot)
    val valid = profile != null && channelOk && botOk && when (kind) {
        SourceKind.CHANNEL_ANNOUNCE -> channel.isNotEmpty()
        SourceKind.PACKLIST_URL -> PacklistFetcher.validate(url) && bot.isNotEmpty()
        SourceKind.FILE_IMPORT -> bot.isNotEmpty()
        SourceKind.GLOBAL_ENDPOINT, SourceKind.GLOBAL_SNAPSHOT, SourceKind.GLOBAL_LIVE -> false
    }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(R.string.action_add_source)) },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                if (profiles.isEmpty()) {
                    Text(stringResource(R.string.source_need_server))
                    OutlinedButton(onClick = onAddServer) { Text(stringResource(R.string.action_add_server)) }
                    return@Column
                }
                SourceKind.entries.filterNot { it.isGlobal }.forEach { k ->
                    Row(
                        Modifier.fillMaxWidth().heightIn(min = 48.dp).selectable(kind == k, role = Role.RadioButton) { kind = k },
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        RadioButton(selected = kind == k, onClick = null)
                        Text(stringResource(kindLabel(k.name)), modifier = Modifier.padding(start = 12.dp))
                    }
                }
                Text(stringResource(R.string.source_server), style = MaterialTheme.typography.labelLarge)
                Column {
                    OutlinedButton(onClick = { menu = true }) { Text(profile?.name ?: "—") }
                    DropdownMenu(expanded = menu, onDismissRequest = { menu = false }) {
                        profiles.forEach { p -> DropdownMenuItem(text = { Text(p.name) }, onClick = { profile = p; menu = false }) }
                    }
                }
                OutlinedTextField(
                    channel, { channel = it.trim() }, singleLine = true, isError = !channelOk,
                    label = { Text(stringResource(if (kind == SourceKind.CHANNEL_ANNOUNCE) R.string.source_channel else R.string.source_channel_optional)) },
                    modifier = Modifier.fillMaxWidth(),
                )
                if (kind != SourceKind.CHANNEL_ANNOUNCE) {
                    OutlinedTextField(bot, { bot = it.trim() }, singleLine = true, isError = !botOk, label = { Text(stringResource(R.string.source_bot)) }, modifier = Modifier.fillMaxWidth())
                }
                if (kind == SourceKind.PACKLIST_URL) {
                    OutlinedTextField(
                        url, { url = it.trim() }, singleLine = true, isError = url.isNotEmpty() && !PacklistFetcher.validate(url),
                        label = { Text(stringResource(R.string.source_url)) },
                        supportingText = { Text(stringResource(R.string.source_url_note)) },
                        modifier = Modifier.fillMaxWidth(),
                    )
                }
                OutlinedTextField(label, { label = it }, singleLine = true, label = { Text(stringResource(R.string.source_label)) }, modifier = Modifier.fillMaxWidth())
            }
        },
        confirmButton = {
            TextButton(
                enabled = valid,
                onClick = {
                    val p = profile ?: return@TextButton
                    onCreate(
                        SourceEntity(
                            kind = kind.name, profileId = p.id, network = p.name, channel = channel, bot = bot, url = url,
                            label = label.ifBlank { channel.ifEmpty { bot.ifEmpty { url } } }, enabled = true,
                            createdAt = System.currentTimeMillis(), lastAttemptAt = null, lastSuccessAt = null, lastError = null, packCount = 0,
                        ),
                    )
                },
            ) { Text(stringResource(R.string.action_add)) }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(R.string.action_cancel)) } },
    )
}
