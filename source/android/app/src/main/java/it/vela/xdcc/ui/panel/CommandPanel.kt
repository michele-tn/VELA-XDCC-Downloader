package it.vela.xdcc.ui.panel

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.widget.Toast
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.core.MutableTransitionState
import androidx.compose.animation.fadeIn
import androidx.compose.animation.slideInVertically
import androidx.compose.animation.core.tween
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.horizontalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.automirrored.rounded.ArrowForward
import androidx.compose.material.icons.rounded.ContentCopy
import androidx.compose.material.icons.rounded.ErrorOutline
import androidx.compose.material.icons.rounded.Pause
import androidx.compose.material.icons.rounded.PlayArrow
import androidx.compose.material.icons.rounded.School
import androidx.compose.material.icons.rounded.Search
import androidx.compose.material.icons.rounded.Terminal
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.dp
import it.vela.xdcc.R
import it.vela.xdcc.connection.PanelEntry
import it.vela.xdcc.irc.Direction
import it.vela.xdcc.irc.LearnTopic
import it.vela.xdcc.ui.Texts
import it.vela.xdcc.ui.theme.Monospace
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

enum class PanelFilter { ALL, SENT, RECEIVED, XDCC, ERRORS }

fun List<PanelEntry>.filtered(filter: PanelFilter, query: String): List<PanelEntry> = filter { e ->
    when (filter) {
        PanelFilter.ALL -> true
        PanelFilter.SENT -> e.direction == Direction.OUT
        PanelFilter.RECEIVED -> e.direction == Direction.IN
        PanelFilter.XDCC -> e.isXdccOrDcc
        PanelFilter.ERRORS -> e.isError
    } && (query.isBlank() || e.wireText.contains(query, ignoreCase = true) || e.serverName.contains(query, ignoreCase = true))
}

/**
 * Content of the IRC command panel: quick filters, scroll
 * pause, search, entries with raw command, explanation,
 * split fields, link to the learning card and "Try in console".
 */
@Composable
fun CommandPanelContent(
    entries: List<PanelEntry>,
    detailed: Boolean,
    onLearn: (LearnTopic, Long?) -> Unit,
    onTryInConsole: (String) -> Unit,
    reduceMotion: Boolean,
    modifier: Modifier = Modifier,
) {
    var filter by rememberSaveable { mutableStateOf(PanelFilter.ALL) }
    var query by rememberSaveable { mutableStateOf("") }
    var paused by rememberSaveable { mutableStateOf(false) }
    val visible = remember(entries, filter, query) { entries.filtered(filter, query) }
    val listState = rememberLazyListState()
    LaunchedEffect(visible.size, paused) {
        if (!paused && visible.isNotEmpty()) listState.animateScrollToItem(visible.lastIndex)
    }
    Column(modifier.fillMaxSize()) {
        Row(
            Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = 12.dp),
            horizontalArrangement = Arrangement.spacedBy(8.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            val labels = mapOf(
                PanelFilter.ALL to R.string.panel_filter_all, PanelFilter.SENT to R.string.panel_filter_sent,
                PanelFilter.RECEIVED to R.string.panel_filter_received, PanelFilter.XDCC to R.string.panel_filter_xdcc,
                PanelFilter.ERRORS to R.string.panel_filter_errors,
            )
            labels.forEach { (f, res) ->
                FilterChip(selected = filter == f, onClick = { filter = f }, label = { Text(stringResource(res)) }, modifier = Modifier.heightIn(min = 48.dp))
            }
            IconButton(onClick = { paused = !paused }) {
                Icon(
                    if (paused) Icons.Rounded.PlayArrow else Icons.Rounded.Pause,
                    contentDescription = stringResource(if (paused) R.string.panel_resume else R.string.panel_pause),
                )
            }
        }
        OutlinedTextField(
            value = query, onValueChange = { query = it }, singleLine = true,
            leadingIcon = { Icon(Icons.Rounded.Search, contentDescription = null) },
            label = { Text(stringResource(R.string.panel_search)) },
            modifier = Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 4.dp),
        )
        if (visible.isEmpty()) {
            Text(
                stringResource(R.string.panel_empty), style = MaterialTheme.typography.bodyMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(16.dp),
            )
        }
        LazyColumn(state = listState, modifier = Modifier.fillMaxSize()) {
            items(visible, key = { it.id }) { e ->
                val appear = remember(e.id) { MutableTransitionState(false).apply { targetState = true } }
                AnimatedVisibility(
                    visibleState = appear,
                    enter = if (reduceMotion) fadeIn(tween(0)) else fadeIn(tween(150)) + slideInVertically(tween(150)) { it / 4 },
                ) {
                    PanelEntryRow(e, detailed, onLearn, onTryInConsole)
                }
                HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
            }
        }
    }
}

private val timeFormat = SimpleDateFormat("HH:mm:ss", Locale.ROOT)

@Composable
private fun PanelEntryRow(e: PanelEntry, detailed: Boolean, onLearn: (LearnTopic, Long?) -> Unit, onTryInConsole: (String) -> Unit) {
    val ctx = LocalContext.current
    var expanded by rememberSaveable(e.id) { mutableStateOf(false) }
    val scheme = MaterialTheme.colorScheme
    val (icon, color, dirLabel) = when {
        e.isError -> Triple(Icons.Rounded.ErrorOutline, scheme.error, stringResource(R.string.panel_received_cd))
        e.direction == Direction.OUT -> Triple(Icons.AutoMirrored.Rounded.ArrowForward, scheme.primary, stringResource(R.string.panel_sent_cd))
        else -> Triple(Icons.AutoMirrored.Rounded.ArrowBack, scheme.secondary, stringResource(R.string.panel_received_cd))
    }
    Column(Modifier.fillMaxWidth().clickable { expanded = !expanded }.padding(horizontal = 12.dp, vertical = 8.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Icon(icon, contentDescription = dirLabel, tint = color)
            Spacer(Modifier.width(6.dp))
            Text(timeFormat.format(Date(e.atMs)), style = MaterialTheme.typography.labelSmall, color = scheme.onSurfaceVariant)
            Spacer(Modifier.width(8.dp))
            Text(e.serverName, style = MaterialTheme.typography.labelSmall, color = scheme.onSurfaceVariant)
        }
        val topic = e.explanation.topic
        val raw = buildAnnotatedString {
            val idx = e.wireText.indexOf(e.command)
            if (topic != null && idx >= 0) {
                append(e.wireText.substring(0, idx))
                withStyle(SpanStyle(textDecoration = TextDecoration.Underline, fontWeight = FontWeight.Bold, color = color)) { append(e.command) }
                append(e.wireText.substring(idx + e.command.length))
            } else append(e.wireText)
        }
        Text(
            raw,
            style = MaterialTheme.typography.bodySmall.merge(Monospace),
            modifier = Modifier.padding(top = 2.dp).let { m -> if (topic != null) m.clickable { onLearn(topic, e.id) } else m },
        )
        if (detailed) {
            Text(Texts.explanation(ctx, e.explanation), style = MaterialTheme.typography.bodyMedium, modifier = Modifier.padding(top = 4.dp))
            Texts.originLabel(ctx, e.origin)?.let {
                Text(stringResource(R.string.panel_origin, it), style = MaterialTheme.typography.bodySmall, color = scheme.onSurfaceVariant)
            }
        }
        if (expanded) {
            Text(stringResource(R.string.panel_fields), style = MaterialTheme.typography.labelMedium, modifier = Modifier.padding(top = 6.dp))
            e.explanation.fields.forEach { f ->
                Row(Modifier.padding(vertical = 1.dp)) {
                    Text(Texts.fieldLabel(ctx, f.labelId) + ": ", style = MaterialTheme.typography.bodySmall, color = scheme.onSurfaceVariant)
                    Text(
                        f.value,
                        style = MaterialTheme.typography.bodySmall.merge(Monospace),
                        color = if (f.variable) scheme.secondary else scheme.onSurface,
                        fontWeight = if (f.variable) FontWeight.Bold else FontWeight.Normal,
                    )
                }
            }
            FlowRow(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                TextButton(onClick = { copy(ctx, e.wireText) }, modifier = Modifier.heightIn(min = 48.dp)) {
                    Icon(Icons.Rounded.ContentCopy, contentDescription = null)
                    Spacer(Modifier.width(4.dp))
                    Text(stringResource(R.string.action_copy))
                }
                if (e.direction == Direction.OUT && !e.wireText.contains("****")) {
                    TextButton(onClick = { onTryInConsole(e.wireText) }, modifier = Modifier.heightIn(min = 48.dp)) {
                        Icon(Icons.Rounded.Terminal, contentDescription = null)
                        Spacer(Modifier.width(4.dp))
                        Text(stringResource(R.string.panel_try_console))
                    }
                }
                if (topic != null) {
                    TextButton(onClick = { onLearn(topic, e.id) }, modifier = Modifier.heightIn(min = 48.dp).semantics { contentDescription = topic.name }) {
                        Icon(Icons.Rounded.School, contentDescription = null)
                        Spacer(Modifier.width(4.dp))
                        Text(stringResource(R.string.panel_learn))
                    }
                }
            }
        }
    }
}

fun copy(ctx: Context, text: String) {
    val cm = ctx.getSystemService(ClipboardManager::class.java)
    cm.setPrimaryClip(ClipData.newPlainText("VELA", text))
    Toast.makeText(ctx, R.string.copied, Toast.LENGTH_SHORT).show()
}
