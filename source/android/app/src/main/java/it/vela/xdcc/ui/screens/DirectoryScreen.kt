package it.vela.xdcc.ui.screens

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.selection.toggleable
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.ExpandLess
import androidx.compose.material.icons.rounded.ExpandMore
import androidx.compose.material.icons.rounded.Hub
import androidx.compose.material.icons.rounded.Search
import androidx.compose.material.icons.rounded.Star
import androidx.compose.material.icons.rounded.StarOutline
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Card
import androidx.compose.material3.Checkbox
import androidx.compose.material3.Icon
import androidx.compose.material3.IconToggleButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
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
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import it.vela.xdcc.R
import it.vela.xdcc.container
import it.vela.xdcc.data.DirectoryChannelEntity
import it.vela.xdcc.data.DirectoryNetworkRow
import it.vela.xdcc.data.DirectoryOrigin
import it.vela.xdcc.irc.ChannelListResult
import it.vela.xdcc.irc.ConnState
import it.vela.xdcc.ui.Texts
import it.vela.xdcc.ui.components.EmptyState
import it.vela.xdcc.ui.components.velaCardColors
import it.vela.xdcc.ui.theme.VelaShapes
import kotlinx.coroutines.flow.flowOf
import kotlinx.coroutines.launch

private fun originLabel(origin: String) = when (origin) {
    DirectoryOrigin.USER.name -> R.string.directory_origin_user
    DirectoryOrigin.LIST.name -> R.string.directory_origin_list
    else -> R.string.directory_origin_feed
}

/**
 * Networks/channels directory (M6_DESIGN §4, §5): filterable list, favorites,
 * per-network and per-channel exclusions (used by the global scopes), removed channels
 * marked, origin of each entry, "Load channel list" with confirmation on the
 * connected network.
 */
@Composable
fun DirectoryScreen(onBack: () -> Unit) {
    val ctx = LocalContext.current
    val c = ctx.container
    val scope = rememberCoroutineScope()
    val networks by c.directory.observeNetworks().collectAsStateWithLifecycle(initialValue = emptyList())
    val conns by c.connections.connections.collectAsStateWithLifecycle()
    val progress by c.connections.listProgress.collectAsStateWithLifecycle()
    val results by c.connections.listResults.collectAsStateWithLifecycle()
    var filter by remember { mutableStateOf("") }
    var expanded by remember { mutableLongStateOf(-1L) }
    var askList by remember { mutableStateOf<DirectoryNetworkRow?>(null) }
    val channels by remember(expanded, filter) {
        if (expanded > 0) c.directory.observeChannels(expanded, filter) else flowOf(emptyList())
    }.collectAsStateWithLifecycle(initialValue = emptyList())

    Scaffold(topBar = { BackTopBar(stringResource(R.string.directory_title), onBack) }) { pad ->
        LazyColumn(
            Modifier.padding(pad).fillMaxSize(),
            contentPadding = PaddingValues(16.dp, 8.dp, 16.dp, 104.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            item {
                Text(stringResource(R.string.directory_desc), style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            item {
                OutlinedTextField(
                    filter, { filter = it }, singleLine = true,
                    leadingIcon = { Icon(Icons.Rounded.Search, contentDescription = null) },
                    label = { Text(stringResource(R.string.directory_filter)) },
                    modifier = Modifier.fillMaxWidth(),
                )
            }
            if (networks.isEmpty()) {
                item { EmptyState(Icons.Rounded.Hub, stringResource(R.string.directory_title), stringResource(R.string.directory_empty)) }
            }
            for (n in networks) {
                item(key = "n${n.id}") {
                    val pid = n.profileId
                    NetworkCard(
                        n,
                        expanded = expanded == n.id,
                        connected = pid != null && conns[pid]?.state == ConnState.CONNECTED,
                        running = pid?.let { progress[it] },
                        lastResult = pid?.let { results[it] },
                        onToggleExpand = { expanded = if (expanded == n.id) -1L else n.id },
                        onExclude = { v -> scope.launch { c.directory.setNetworkExcluded(n.id, v) } },
                        onLoadList = { askList = n },
                    )
                }
                if (expanded == n.id) {
                    items(channels, key = { "c${it.id}" }) { ch ->
                        ChannelRow(
                            ch,
                            onFavorite = { v -> scope.launch { c.directory.setFavorite(ch.id, v) } },
                            onExclude = { v -> scope.launch { c.directory.setChannelExcluded(ch.id, v) } },
                        )
                    }
                }
            }
        }
    }

    askList?.let { n ->
        AlertDialog(
            onDismissRequest = { askList = null },
            title = { Text(stringResource(R.string.directory_load_list)) },
            text = { Text(stringResource(R.string.directory_load_list_confirm)) },
            confirmButton = {
                TextButton(onClick = {
                    askList = null
                    n.profileId?.let { pid -> scope.launch { c.connections.loadChannelList(pid) } }
                }) { Text(stringResource(R.string.action_confirm)) }
            },
            dismissButton = { TextButton(onClick = { askList = null }) { Text(stringResource(R.string.action_cancel)) } },
        )
    }
}

@Composable
private fun NetworkCard(
    n: DirectoryNetworkRow,
    expanded: Boolean,
    connected: Boolean,
    running: Int?,
    lastResult: ChannelListResult?,
    onToggleExpand: () -> Unit,
    onExclude: (Boolean) -> Unit,
    onLoadList: () -> Unit,
) {
    val ctx = LocalContext.current
    Card(shape = VelaShapes.card, colors = velaCardColors(), modifier = Modifier.fillMaxWidth()) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Row(Modifier.fillMaxWidth().heightIn(min = 48.dp).clickable(onClick = onToggleExpand), verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text(n.name, style = MaterialTheme.typography.titleMedium)
                    Text(
                        "${n.host}:${n.port} · ${stringResource(originLabel(n.origin))} · ${pluralStringResource(R.plurals.directory_channels_n, n.channels, n.channels)}",
                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
                Icon(if (expanded) Icons.Rounded.ExpandLess else Icons.Rounded.ExpandMore, contentDescription = null)
            }
            Row(
                Modifier.fillMaxWidth().heightIn(min = 48.dp).toggleable(n.excluded, role = Role.Switch, onValueChange = onExclude),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(stringResource(R.string.directory_exclude), style = MaterialTheme.typography.bodyMedium, modifier = Modifier.weight(1f))
                Switch(checked = n.excluded, onCheckedChange = null)
            }
            when {
                running != null -> Text(pluralStringResource(R.plurals.directory_list_running, running, running), style = MaterialTheme.typography.bodySmall)
                lastResult != null && lastResult.complete -> Text(pluralStringResource(R.plurals.directory_list_done, lastResult.channels.size, lastResult.channels.size), style = MaterialTheme.typography.bodySmall)
                lastResult != null -> {
                    Text(pluralStringResource(R.plurals.directory_list_partial, lastResult.channels.size, lastResult.channels.size), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error)
                    Text(Texts.errorByCode(ctx, "IRC-LIST").action, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
            }
            if (connected) {
                OutlinedButton(onClick = onLoadList, enabled = running == null, modifier = Modifier.heightIn(min = 48.dp)) {
                    Text(stringResource(R.string.directory_load_list))
                }
            } else {
                Text(stringResource(R.string.directory_need_connection), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
        }
    }
}

@Composable
private fun ChannelRow(ch: DirectoryChannelEntity, onFavorite: (Boolean) -> Unit, onExclude: (Boolean) -> Unit) {
    Row(Modifier.fillMaxWidth().padding(start = 8.dp), verticalAlignment = Alignment.CenterVertically) {
        IconToggleButton(checked = ch.favorite, onCheckedChange = onFavorite) {
            Icon(
                if (ch.favorite) Icons.Rounded.Star else Icons.Rounded.StarOutline,
                contentDescription = stringResource(R.string.directory_favorite),
                tint = if (ch.favorite) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
        Column(Modifier.weight(1f)) {
            Text(ch.name, style = MaterialTheme.typography.bodyLarge)
            val meta = listOfNotNull(
                ch.users?.let { pluralStringResource(R.plurals.directory_users, it, it) },
                "${stringResource(R.string.directory_origin)}: ${stringResource(originLabel(ch.origin))}",
                if (ch.removedAt != null) stringResource(R.string.directory_removed) else null,
            ).joinToString(" · ")
            Text(meta, style = MaterialTheme.typography.bodySmall, color = if (ch.removedAt != null) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurfaceVariant)
            ch.topic?.takeIf { it.isNotBlank() }?.let {
                Text("${stringResource(R.string.directory_topic)}: $it", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 2, overflow = TextOverflow.Ellipsis)
            }
        }
        Row(
            Modifier.heightIn(min = 48.dp).toggleable(ch.excluded, role = Role.Checkbox, onValueChange = onExclude).padding(horizontal = 4.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Checkbox(checked = ch.excluded, onCheckedChange = null)
            Text(stringResource(R.string.directory_exclude), style = MaterialTheme.typography.labelSmall, modifier = Modifier.padding(start = 4.dp).widthIn(max = 120.dp))
        }
    }
}
