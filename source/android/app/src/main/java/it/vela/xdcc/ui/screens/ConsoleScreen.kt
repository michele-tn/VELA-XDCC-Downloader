package it.vela.xdcc.ui.screens

import android.widget.Toast
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.horizontalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.Send
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import it.vela.xdcc.R
import it.vela.xdcc.container
import it.vela.xdcc.irc.ConnState
import it.vela.xdcc.irc.Direction
import it.vela.xdcc.irc.IrcParser
import it.vela.xdcc.irc.Masker
import it.vela.xdcc.ui.theme.Monospace
import kotlinx.coroutines.launch

/**
 * Raw log per server and manual sending of IRC commands. Masked
 * preview before sending and explicit confirmation ("Try in
 * console": never sent automatically).
 */
@Composable
fun ConsoleScreen(onBack: () -> Unit) {
    val ctx = LocalContext.current
    val c = ctx.container
    val scope = rememberCoroutineScope()
    val conns by c.connections.connections.collectAsStateWithLifecycle()
    val entries by c.commandLog.entries.collectAsStateWithLifecycle()
    val prefill by c.consolePrefill.collectAsStateWithLifecycle()
    val active = conns.values.filter { it.state != ConnState.DISCONNECTED }
    var selected by rememberSaveable { mutableStateOf<Long?>(null) }
    val current = active.firstOrNull { it.profileId == selected } ?: active.firstOrNull()
    var input by rememberSaveable { mutableStateOf("") }
    var confirm by remember { mutableStateOf(false) }
    LaunchedEffect(prefill) {
        prefill?.let { input = it; c.consolePrefill.value = null }
    }
    val parsed = remember(input) { input.trim().takeIf { it.isNotEmpty() }?.let { IrcParser.parse(it) } }
    val preview = parsed?.let { Masker.mask(it).toLine() }
    val lines = remember(entries, current) { entries.filter { current != null && it.networkId == current.profileId.toString() } }
    val listState = rememberLazyListState()
    LaunchedEffect(lines.size) { if (lines.isNotEmpty()) listState.scrollToItem(lines.lastIndex) }

    Scaffold(topBar = { BackTopBar(stringResource(R.string.console_title), onBack) }) { pad ->
        Column(Modifier.padding(pad).fillMaxSize().imePadding()) {
            if (current == null) {
                Text(stringResource(R.string.console_no_server), modifier = Modifier.padding(16.dp), style = MaterialTheme.typography.bodyLarge)
                return@Column
            }
            if (active.size > 1) {
                Row(Modifier.horizontalScroll(rememberScrollState()).padding(horizontal = 12.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    active.forEach { info ->
                        FilterChip(selected = info.profileId == current.profileId, onClick = { selected = info.profileId }, label = { Text(info.serverName) })
                    }
                }
            }
            LazyColumn(state = listState, modifier = Modifier.weight(1f).fillMaxWidth().padding(horizontal = 12.dp)) {
                if (lines.isEmpty()) item { Text(stringResource(R.string.console_empty), color = MaterialTheme.colorScheme.onSurfaceVariant) }
                items(lines, key = { it.id }) { e ->
                    Text(
                        (if (e.direction == Direction.OUT) "→ " else "← ") + e.wireText,
                        style = MaterialTheme.typography.bodySmall.merge(Monospace),
                        color = if (e.direction == Direction.OUT) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurface,
                        modifier = Modifier.padding(vertical = 2.dp),
                    )
                }
            }
            Column(Modifier.padding(12.dp)) {
                when {
                    preview != null -> Text(stringResource(R.string.console_preview, preview), style = MaterialTheme.typography.bodySmall.merge(Monospace))
                    input.isNotBlank() -> Text(stringResource(R.string.console_invalid), color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall)
                }
                Row {
                    OutlinedTextField(
                        value = input, onValueChange = { input = it.replace("\r", "").replace("\n", "") }, singleLine = true,
                        label = { Text(stringResource(R.string.console_input_label)) },
                        textStyle = MaterialTheme.typography.bodyMedium.merge(Monospace),
                        modifier = Modifier.weight(1f),
                    )
                    IconButton(onClick = { confirm = true }, enabled = parsed != null, modifier = Modifier.heightIn(min = 48.dp)) {
                        Icon(Icons.AutoMirrored.Rounded.Send, contentDescription = stringResource(R.string.action_send))
                    }
                }
            }
        }
    }
    if (confirm && parsed != null && current != null) {
        AlertDialog(
            onDismissRequest = { confirm = false },
            title = { Text(stringResource(R.string.console_confirm_title)) },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text(stringResource(R.string.console_confirm_body))
                    Text(preview.orEmpty(), style = MaterialTheme.typography.bodyMedium.merge(Monospace))
                }
            },
            confirmButton = {
                TextButton(onClick = {
                    confirm = false
                    val line = input.trim()
                    val id = current.profileId
                    input = ""
                    scope.launch {
                        // Connection closed in the meantime: the user sees it, the command is not silently lost.
                        runCatching { c.connections.sendRaw(id, line) }.onFailure {
                            input = line
                            Toast.makeText(ctx, R.string.console_no_server, Toast.LENGTH_LONG).show()
                        }
                    }
                }) { Text(stringResource(R.string.action_send)) }
            },
            dismissButton = { TextButton(onClick = { confirm = false }) { Text(stringResource(R.string.action_cancel)) } },
        )
    }
}
