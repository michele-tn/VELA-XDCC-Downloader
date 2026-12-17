package it.vela.xdcc.ui.screens

import android.content.ClipData
import androidx.compose.animation.core.FastOutSlowInEasing
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.tween
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.automirrored.rounded.OpenInNew
import androidx.compose.material.icons.rounded.BugReport
import androidx.compose.material.icons.rounded.Cancel
import androidx.compose.material.icons.rounded.CheckCircle
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.ContentCopy
import androidx.compose.material.icons.rounded.DeleteOutline
import androidx.compose.material.icons.rounded.Downloading
import androidx.compose.material.icons.rounded.ErrorOutline
import androidx.compose.material.icons.rounded.Fingerprint
import androidx.compose.material.icons.rounded.FolderCopy
import androidx.compose.material.icons.rounded.HourglassTop
import androidx.compose.material.icons.rounded.MoreVert
import androidx.compose.material.icons.rounded.Pause
import androidx.compose.material.icons.rounded.PauseCircle
import androidx.compose.material.icons.rounded.PlayArrow
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material.icons.rounded.RestartAlt
import androidx.compose.material.icons.rounded.Schedule
import androidx.compose.material.icons.rounded.Share
import androidx.compose.material.icons.rounded.Speed
import androidx.compose.material.icons.rounded.Sync
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Surface
import androidx.compose.material3.VerticalDivider
import androidx.compose.ui.Alignment
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.semantics.ProgressBarRangeInfo
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.progressBarRangeInfo
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import it.vela.xdcc.ui.components.rememberReduceMotion
import it.vela.xdcc.ui.components.velaCardColors
import it.vela.xdcc.ui.theme.LocalVelaColors
import it.vela.xdcc.ui.theme.velaGradient
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.ClearAll
import androidx.compose.material.icons.rounded.Download
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.ui.res.pluralStringResource
import it.vela.xdcc.dcc.ContentSafety
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.TopAppBarDefaults
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.runtime.produceState
import androidx.compose.ui.platform.ClipEntry
import androidx.compose.ui.platform.LocalClipboard
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontFamily
import it.vela.xdcc.data.DownloadLogEntity
import it.vela.xdcc.download.UnexpectedOffer
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import it.vela.xdcc.R
import it.vela.xdcc.container
import it.vela.xdcc.dcc.DownloadState
import it.vela.xdcc.download.DownloadProgress
import it.vela.xdcc.download.DownloadRecord
import it.vela.xdcc.irc.SizeFormat
import it.vela.xdcc.ui.Texts
import it.vela.xdcc.ui.components.EmptyState
import it.vela.xdcc.ui.theme.VelaShapes
import kotlinx.coroutines.launch

private val ACTIVE = setOf(
    DownloadState.CONNECTING, DownloadState.JOINING, DownloadState.REQUEST_SENT, DownloadState.OFFER_RECEIVED,
    DownloadState.TRANSFERRING, DownloadState.WAITING_RESUME,
)
private val QUEUED = setOf(DownloadState.QUEUED_LOCAL, DownloadState.QUEUED_BOT)

/**
 * Downloads: status, progress, speed, queue position,
 * error with code and suggested action; pause/resume/retry/cancel
 * according to the transitions allowed by CONTRACTS §1. Cancelling with a
 * `.part` present asks whether to delete it (never silently).
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun DownloadsScreen() {
    val c = LocalContext.current.container
    val records by c.downloads.records.collectAsStateWithLifecycle()
    val progress by c.downloads.progress.collectAsStateWithLifecycle()
    val blocked by c.serviceBlocked.collectAsStateWithLifecycle()
    val list = remember(records) { records.values.sortedByDescending { it.createdAt } }
    val unexpected by c.downloads.unexpectedOffers.collectAsStateWithLifecycle()
    var askCancel by remember { mutableStateOf<DownloadRecord?>(null) }
    var diagnostics by remember { mutableStateOf<DownloadRecord?>(null) }
    var risky by remember { mutableStateOf<DownloadRecord?>(null) }
    var sha by remember { mutableStateOf<DownloadRecord?>(null) }
    var manual by remember { mutableStateOf(false) }
    var askClear by remember { mutableStateOf(false) }
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    val clipboard = LocalClipboard.current
    val reduceMotion = rememberReduceMotion()

    Column(Modifier.fillMaxSize()) {
        TopAppBar(
            title = { Text(stringResource(R.string.nav_downloads)) },
            colors = TopAppBarDefaults.topAppBarColors(containerColor = MaterialTheme.colorScheme.background),
            actions = {
                if (list.any { it.state.terminal }) {
                    IconButton(onClick = { askClear = true }) { Icon(Icons.Rounded.ClearAll, contentDescription = stringResource(R.string.action_remove_finished)) }
                }
                IconButton(onClick = { manual = true }) { Icon(Icons.Rounded.Add, contentDescription = stringResource(R.string.manual_title)) }
            },
        )
        val totalSpeed = list.filter { it.state == DownloadState.TRANSFERRING }.sumOf { progress[it.id]?.bytesPerSecond ?: 0L }
        SummaryRow(list.count { it.state in ACTIVE }, list.count { it.state in QUEUED }, totalSpeed)
        if (blocked) {
            Text(stringResource(R.string.service_blocked), color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall, modifier = Modifier.padding(16.dp, 4.dp))
        }
        unexpected.forEach { o ->
            UnexpectedOfferCard(
                o,
                onAccept = { scope.launch { c.downloads.acceptUnexpected(o.id, serverNameFor(records.values, o.networkId)) } },
                onReject = { c.downloads.rejectUnexpected(o.id) },
            )
        }
        if (list.isEmpty()) {
            Spacer(Modifier.weight(1f))
            EmptyState(Icons.Rounded.Download, stringResource(R.string.downloads_empty_title), stringResource(R.string.downloads_empty_body))
            Spacer(Modifier.weight(1f))
        } else {
            // 104 dp at the bottom: the last card scrolls above the command panel's floating button (56 dp + margins).
            LazyColumn(contentPadding = PaddingValues(16.dp, 8.dp, 16.dp, 104.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                items(list, key = { it.id }) { r ->
                    DownloadCard(
                        r, progress[r.id], reduceMotion,
                        onPause = { scope.launch { c.downloads.pause(r.id) } },
                        onResume = { scope.launch { c.downloads.resume(r.id) } },
                        onRetry = { scope.launch { c.downloads.retry(r.id) } },
                        onRestart = { scope.launch { c.downloads.restartFromZero(r.id) } },
                        onCancel = {
                            if (r.offset > 0) askCancel = r else scope.launch { c.downloads.cancel(r.id, deletePart = false) }
                        },
                        onRemove = { scope.launch { c.downloads.remove(r.id) } },
                        onCopyName = { scope.launch { clipboard.setClipEntry(ClipEntry(ClipData.newPlainText("file", displayName(r)))) } },
                        onDiagnostics = { diagnostics = r },
                        onOpen = { if (ContentSafety.assess(r.fileName.orEmpty()).risky) risky = r else openPublished(ctx, r) },
                        onShare = { sharePublished(ctx, r) },
                        onCopyPath = { publishedPath(r)?.let { p -> scope.launch { clipboard.setClipEntry(ClipEntry(ClipData.newPlainText("path", p))) } } },
                        onSha = { sha = r },
                    )
                }
            }
        }
    }

    diagnostics?.let { r -> DiagnosticsDialog(r) { diagnostics = null } }
    risky?.let { r -> RiskyOpenDialog(r) { risky = null } }
    sha?.let { r -> Sha256Dialog(r) { sha = null } }
    if (manual) ManualAddDialog(onDismiss = { manual = false }, onAdded = { manual = false })
    if (askClear) {
        val n = list.count { it.state.terminal }
        AlertDialog(
            onDismissRequest = { askClear = false },
            title = { Text(stringResource(R.string.action_remove_finished)) },
            text = { Text(pluralStringResource(R.plurals.remove_finished_body, n, n)) },
            confirmButton = {
                TextButton(onClick = {
                    askClear = false
                    scope.launch { list.filter { it.state.terminal }.forEach { c.downloads.remove(it.id) } }
                }) { Text(stringResource(R.string.action_remove)) }
            },
            dismissButton = { TextButton(onClick = { askClear = false }) { Text(stringResource(R.string.action_cancel)) } },
        )
    }

    askCancel?.let { r ->
        AlertDialog(
            onDismissRequest = { askCancel = null },
            title = { Text(stringResource(R.string.cancel_title)) },
            text = { Text(stringResource(R.string.cancel_body, SizeFormat.human(r.offset))) },
            confirmButton = {
                TextButton(onClick = { scope.launch { c.downloads.cancel(r.id, deletePart = true) }; askCancel = null }) { Text(stringResource(R.string.cancel_delete_part)) }
            },
            dismissButton = {
                TextButton(onClick = { scope.launch { c.downloads.cancel(r.id, deletePart = false) }; askCancel = null }) { Text(stringResource(R.string.cancel_keep_part)) }
            },
        )
    }
}

/** Status tone (download status colors): one color = one meaning, always with icon and text. */
private enum class Tone { ACTIVE, WAITING, DONE, ERROR, PAUSED }

private fun toneOf(s: DownloadState): Tone = when (s) {
    DownloadState.CONNECTING, DownloadState.JOINING, DownloadState.REQUEST_SENT, DownloadState.OFFER_RECEIVED, DownloadState.TRANSFERRING -> Tone.ACTIVE
    DownloadState.QUEUED_LOCAL, DownloadState.QUEUED_BOT, DownloadState.WAITING_RESUME -> Tone.WAITING
    DownloadState.COMPLETED -> Tone.DONE
    DownloadState.FAILED_RETRYABLE, DownloadState.FAILED_FINAL -> Tone.ERROR
    DownloadState.PAUSED_USER, DownloadState.PAUSED_NETWORK, DownloadState.CANCELLED -> Tone.PAUSED
}

private fun stateIcon(s: DownloadState): ImageVector = when (s) {
    DownloadState.TRANSFERRING -> Icons.Rounded.Downloading
    DownloadState.CONNECTING, DownloadState.JOINING, DownloadState.REQUEST_SENT, DownloadState.OFFER_RECEIVED -> Icons.Rounded.Sync
    DownloadState.QUEUED_LOCAL, DownloadState.QUEUED_BOT, DownloadState.WAITING_RESUME -> Icons.Rounded.HourglassTop
    DownloadState.COMPLETED -> Icons.Rounded.CheckCircle
    DownloadState.FAILED_RETRYABLE, DownloadState.FAILED_FINAL -> Icons.Rounded.ErrorOutline
    DownloadState.PAUSED_USER, DownloadState.PAUSED_NETWORK -> Icons.Rounded.PauseCircle
    DownloadState.CANCELLED -> Icons.Rounded.Cancel
}

/** Tone color (primary, warning, tertiary, error, onSurfaceVariant). */
@Composable
private fun toneColor(t: Tone): Color = when (t) {
    Tone.ACTIVE -> MaterialTheme.colorScheme.primary
    Tone.WAITING -> LocalVelaColors.current.warning
    Tone.DONE -> LocalVelaColors.current.success
    Tone.ERROR -> MaterialTheme.colorScheme.error
    Tone.PAUSED -> MaterialTheme.colorScheme.onSurfaceVariant
}

/**
 * Status chip: solid background of the status color with its "on" color (token
 * pairs, contrast ≥5.1:1 in both themes); when paused/cancelled the chip
 * has a border and onSurfaceVariant text.
 */
@Composable
private fun StateChip(state: DownloadState, label: String) {
    val tone = toneOf(state)
    val extra = LocalVelaColors.current
    val cs = MaterialTheme.colorScheme
    val (bg, fg) = when (tone) {
        Tone.ACTIVE -> cs.primary to cs.onPrimary
        Tone.WAITING -> extra.warning to extra.onWarning
        Tone.DONE -> cs.tertiary to cs.onTertiary
        Tone.ERROR -> cs.error to cs.onError
        Tone.PAUSED -> Color.Transparent to cs.onSurfaceVariant
    }
    Surface(
        shape = VelaShapes.chip, color = bg, contentColor = fg,
        border = if (tone == Tone.PAUSED) BorderStroke(1.dp, cs.outline) else null,
    ) {
        Row(Modifier.padding(start = 8.dp, end = 10.dp, top = 4.dp, bottom = 4.dp), verticalAlignment = Alignment.CenterVertically) {
            Icon(stateIcon(state), contentDescription = null, modifier = Modifier.size(16.dp))
            Spacer(Modifier.width(6.dp))
            Text(label, style = MaterialTheme.typography.labelLarge)
        }
    }
}

/**
 * 8 dp thick progress bar: primary→secondary gradient only while the
 * transfer is active, otherwise the status color.
 * The value is always the last real data; the short animation is zeroed with
 * "remove animations".
 */
@Composable
private fun DownloadProgressBar(fraction: Float, state: DownloadState, reduceMotion: Boolean) {
    val shown by animateFloatAsState(fraction, animationSpec = tween(if (reduceMotion) 0 else 250, easing = FastOutSlowInEasing), label = "progress")
    val track = MaterialTheme.colorScheme.onSurface.copy(alpha = 0.12f)
    val fill: Brush = if (state == DownloadState.TRANSFERRING) velaGradient(MaterialTheme.colorScheme) else SolidColor(toneColor(toneOf(state)))
    Box(
        Modifier.fillMaxWidth().height(8.dp).clip(RoundedCornerShape(4.dp)).background(track)
            .semantics { progressBarRangeInfo = ProgressBarRangeInfo(fraction, 0f..1f) },
    ) {
        Box(Modifier.fillMaxHeight().fillMaxWidth(shown.coerceIn(0f, 1f)).clip(RoundedCornerShape(4.dp)).background(fill))
    }
}

private class CardAction(val icon: ImageVector, val label: String, val onClick: () -> Unit)

/** Contextual action: icon with a text label below (never icon only), target ≥64 dp tall. */
@Composable
private fun ActionButton(a: CardAction, emphasized: Boolean) {
    Column(
        Modifier.widthIn(min = 72.dp, max = 112.dp).heightIn(min = 64.dp).clip(VelaShapes.chip)
            .clickable(role = Role.Button, onClick = a.onClick).padding(horizontal = 4.dp, vertical = 6.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.spacedBy(4.dp),
    ) {
        Box(
            Modifier.size(width = 52.dp, height = 32.dp)
                .background(if (emphasized) MaterialTheme.colorScheme.primaryContainer else Color.Transparent, RoundedCornerShape(16.dp)),
            contentAlignment = Alignment.Center,
        ) {
            Icon(
                a.icon, contentDescription = null,
                tint = if (emphasized) MaterialTheme.colorScheme.onPrimaryContainer else MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
        Text(
            a.label, style = MaterialTheme.typography.labelMedium, textAlign = TextAlign.Center,
            maxLines = 2, overflow = TextOverflow.Ellipsis,
        )
    }
}

@Composable
private fun DownloadCard(
    r: DownloadRecord,
    p: DownloadProgress?,
    reduceMotion: Boolean,
    onPause: () -> Unit,
    onResume: () -> Unit,
    onRetry: () -> Unit,
    onRestart: () -> Unit,
    onCancel: () -> Unit,
    onRemove: () -> Unit,
    onCopyName: () -> Unit,
    onDiagnostics: () -> Unit,
    onOpen: () -> Unit,
    onShare: () -> Unit,
    onCopyPath: () -> Unit,
    onSha: () -> Unit,
) {
    val ctx = LocalContext.current
    val position = p?.position ?: r.offset
    val size = r.size
    val name = displayName(r)
    val published = r.state == DownloadState.COMPLETED && r.resultRef != null

    // At most 3 primary actions depending on the state (CONTRACTS §1 transitions); all others in the menu.
    val aPause = CardAction(Icons.Rounded.Pause, stringResource(R.string.action_pause), onPause)
    val aResume = CardAction(Icons.Rounded.PlayArrow, stringResource(R.string.action_resume), onResume)
    val aRetry = CardAction(Icons.Rounded.Refresh, stringResource(R.string.action_retry), onRetry)
    val aRestart = CardAction(Icons.Rounded.RestartAlt, stringResource(R.string.action_restart_zero), onRestart)
    val aCancel = CardAction(Icons.Rounded.Close, stringResource(R.string.action_cancel_download), onCancel)
    val aOpen = CardAction(Icons.AutoMirrored.Rounded.OpenInNew, stringResource(R.string.action_open_file), onOpen)
    val aShare = CardAction(Icons.Rounded.Share, stringResource(R.string.action_share), onShare)
    val aCopyPath = CardAction(Icons.Rounded.FolderCopy, stringResource(R.string.action_copy_path), onCopyPath)
    val aSha = CardAction(Icons.Rounded.Fingerprint, stringResource(R.string.action_sha256), onSha)
    val aRemove = CardAction(Icons.Rounded.DeleteOutline, stringResource(R.string.action_remove), onRemove)
    val aCopyName = CardAction(Icons.Rounded.ContentCopy, stringResource(R.string.action_copy_name), onCopyName)
    val aDiag = CardAction(Icons.Rounded.BugReport, stringResource(R.string.action_diagnostics), onDiagnostics)
    val primary = buildList {
        when (r.state) {
            DownloadState.TRANSFERRING -> add(aPause)
            DownloadState.PAUSED_USER, DownloadState.PAUSED_NETWORK -> add(aResume)
            DownloadState.FAILED_RETRYABLE -> add(if (r.errorCode == "DCC-RESUME") aRestart else aRetry)
            else -> Unit
        }
        if (!r.state.terminal) add(aCancel)
        if (published) { add(aOpen); add(aShare) }
        if (toneOf(r.state) == Tone.ERROR) add(aDiag)
        if (r.state.terminal && !published) add(aRemove)
    }.take(3)
    val overflow = buildList {
        if (published) { add(aCopyPath); add(aSha) }
        add(aCopyName)
        add(aDiag)
        if (r.state.terminal) add(aRemove)
    }.filterNot { it in primary }

    Card(shape = VelaShapes.card, colors = velaCardColors(), modifier = Modifier.fillMaxWidth()) {
        Column(Modifier.padding(start = 16.dp, top = 12.dp, end = 4.dp, bottom = 8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Row(verticalAlignment = Alignment.Top) {
                Column(Modifier.weight(1f).padding(top = 4.dp), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                    Text(name, style = MaterialTheme.typography.titleMedium, maxLines = 2, overflow = TextOverflow.Ellipsis)
                    Text(
                        listOfNotNull(r.request.bot, "#${r.request.pack}", r.request.serverName, r.request.channel).joinToString(" · "),
                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                        maxLines = 2, overflow = TextOverflow.Ellipsis,
                    )
                }
                OverflowMenu(overflow, stringResource(R.string.action_more_actions_cd, name))
            }
            Column(Modifier.padding(end = 12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                val stateText = Texts.downloadState(ctx, r.state)
                val queueText = r.queuePosition?.takeIf { r.state == DownloadState.QUEUED_BOT }?.let { stringResource(R.string.dl_queue_pos, it) }
                val stateCd = listOfNotNull(stateText, queueText).joinToString(" · ")
                FlowRow(
                    horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(4.dp),
                    itemVerticalAlignment = Alignment.CenterVertically,
                    modifier = Modifier.semantics(mergeDescendants = true) { contentDescription = stateCd },
                ) {
                    StateChip(r.state, stateText)
                    if (queueText != null) Text(queueText, style = MaterialTheme.typography.labelLarge, color = LocalVelaColors.current.warning)
                }
                if (size != null && size > 0 && (position > 0 || r.state == DownloadState.TRANSFERRING)) {
                    val f = (position.toDouble() / size).coerceIn(0.0, 1.0).toFloat()
                    DownloadProgressBar(f, r.state, reduceMotion)
                    val speed = p?.bytesPerSecond?.takeIf { it > 0 && r.state == DownloadState.TRANSFERRING }
                    val eta = speed?.let { (size - position) / it }
                    FlowRow(
                        horizontalArrangement = Arrangement.spacedBy(12.dp), verticalArrangement = Arrangement.spacedBy(2.dp),
                        itemVerticalAlignment = Alignment.CenterVertically,
                    ) {
                        Text("${(f * 100).toInt()} %", style = MaterialTheme.typography.labelLarge, fontWeight = FontWeight.SemiBold)
                        Text("${SizeFormat.human(position)} / ${SizeFormat.human(size)}", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                        speed?.let { MetaWithIcon(Icons.Rounded.Speed, stringResource(R.string.dl_speed, SizeFormat.human(it))) }
                        eta?.let { MetaWithIcon(Icons.Rounded.Schedule, stringResource(R.string.dl_eta, formatEta(it))) }
                    }
                }
                r.errorCode?.let { code ->
                    val e = Texts.errorByCode(ctx, code)
                    Text("${e.what} ${e.action} ($code)", style = MaterialTheme.typography.bodySmall, color = if (r.state == DownloadState.COMPLETED) MaterialTheme.colorScheme.onSurfaceVariant else MaterialTheme.colorScheme.error)
                }
                if (r.state == DownloadState.COMPLETED) {
                    Text(stringResource(R.string.dl_saved), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
            }
            if (primary.isNotEmpty()) {
                Row(horizontalArrangement = Arrangement.spacedBy(4.dp), modifier = Modifier.offset(x = (-4).dp)) {
                    primary.forEachIndexed { i, a -> ActionButton(a, emphasized = i == 0) }
                }
            }
        }
    }
}

@Composable
private fun MetaWithIcon(icon: ImageVector, text: String) {
    Row(verticalAlignment = Alignment.CenterVertically) {
        Icon(icon, contentDescription = null, modifier = Modifier.size(14.dp), tint = MaterialTheme.colorScheme.onSurfaceVariant)
        Spacer(Modifier.width(4.dp))
        Text(text, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
    }
}

/** "More actions" menu: entries with a leading icon; no action lost compared to the previous version. */
@Composable
private fun OverflowMenu(actions: List<CardAction>, cd: String) {
    var open by remember { mutableStateOf(false) }
    Box {
        IconButton(onClick = { open = true }) { Icon(Icons.Rounded.MoreVert, contentDescription = cd) }
        DropdownMenu(expanded = open, onDismissRequest = { open = false }) {
            actions.forEach { a ->
                DropdownMenuItem(
                    text = { Text(a.label) },
                    leadingIcon = { Icon(a.icon, contentDescription = null) },
                    onClick = { open = false; a.onClick() },
                    modifier = Modifier.heightIn(min = 48.dp),
                )
            }
        }
    }
}

/** Summary at the top (Downloads screen): active, queued, real total speed. */
@Composable
private fun SummaryRow(active: Int, queued: Int, totalSpeed: Long) {
    val speedText = stringResource(R.string.dl_speed, SizeFormat.human(totalSpeed))
    val cd = stringResource(R.string.downloads_summary, active, queued) + " · " + stringResource(R.string.dl_stat_speed) + " " + speedText
    Surface(
        shape = VelaShapes.card, color = MaterialTheme.colorScheme.surfaceContainer,
        modifier = Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 4.dp).semantics(mergeDescendants = true) { contentDescription = cd },
    ) {
        Row(Modifier.height(IntrinsicSize.Min).padding(vertical = 12.dp, horizontal = 8.dp)) {
            StatTile(Icons.Rounded.Downloading, MaterialTheme.colorScheme.primary, active.toString(), stringResource(R.string.dl_stat_active), Modifier.weight(1f))
            VerticalDivider(color = MaterialTheme.colorScheme.outlineVariant)
            StatTile(Icons.Rounded.HourglassTop, LocalVelaColors.current.warning, queued.toString(), stringResource(R.string.dl_stat_queued), Modifier.weight(1f))
            VerticalDivider(color = MaterialTheme.colorScheme.outlineVariant)
            StatTile(Icons.Rounded.Speed, MaterialTheme.colorScheme.primary, speedText, stringResource(R.string.dl_stat_speed), Modifier.weight(1.3f))
        }
    }
}

@Composable
private fun StatTile(icon: ImageVector, tint: Color, value: String, label: String, modifier: Modifier = Modifier) {
    Column(modifier.padding(horizontal = 8.dp), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(2.dp)) {
        // Icon above the value: side by side, at 200% font scale the speed was truncated
        // ("24.1 …", verified on emulator). The value must never be ellipsized: it may wrap.
        Icon(icon, contentDescription = null, tint = tint, modifier = Modifier.size(20.dp))
        Text(value, style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.SemiBold, textAlign = TextAlign.Center)
        Text(label, style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant, textAlign = TextAlign.Center, maxLines = 2, overflow = TextOverflow.Ellipsis)
    }
}

private fun formatEta(seconds: Long): String {
    val h = seconds / 3600
    val m = (seconds % 3600) / 60
    val s = seconds % 60
    return if (h > 0) "%d:%02d:%02d".format(h, m, s) else "%d:%02d".format(m, s)
}

private fun displayName(r: DownloadRecord) = r.fileName ?: r.request.listedName ?: "#${r.request.pack}"

/** Server name for an accepted offer: that of the downloads already present on that network, otherwise the id. */
private fun serverNameFor(records: Collection<DownloadRecord>, networkId: String) =
    records.firstOrNull { it.request.networkId == networkId }?.request?.serverName ?: networkId

/**
 * Unsolicited DCC offer (CONTRACTS §15): never accepted automatically.
 * The user sees sender, file and declared size and decides; once accepted,
 * it still goes through the security validation (host, port, space).
 */
@Composable
private fun UnexpectedOfferCard(o: UnexpectedOffer, onAccept: () -> Unit, onReject: () -> Unit) {
    Card(
        shape = VelaShapes.card,
        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.errorContainer, contentColor = MaterialTheme.colorScheme.onErrorContainer),
        modifier = Modifier.fillMaxWidth().padding(16.dp, 4.dp),
    ) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Text(stringResource(R.string.unexpected_title), style = MaterialTheme.typography.titleSmall, color = MaterialTheme.colorScheme.onErrorContainer)
            Text(
                stringResource(R.string.unexpected_body, o.nick, o.fileName, o.size?.let(SizeFormat::human) ?: "?"),
                style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onErrorContainer,
            )
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedButton(onClick = onAccept, modifier = Modifier.heightIn(min = 48.dp)) { Text(stringResource(R.string.unexpected_accept)) }
                TextButton(onClick = onReject, modifier = Modifier.heightIn(min = 48.dp)) { Text(stringResource(R.string.unexpected_reject)) }
            }
        }
    }
}

/** Transfer diagnostics: the recorded transitions (CONTRACTS §1), most recent first. */
@Composable
private fun DiagnosticsDialog(r: DownloadRecord, onDismiss: () -> Unit) {
    val c = LocalContext.current.container
    val log by produceState<List<DownloadLogEntity>?>(null, r.id) { value = c.downloadStore.logFor(r.id) }
    val fmt = remember { SimpleDateFormat("dd/MM HH:mm:ss", Locale.getDefault()) }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(R.string.diag_title)) },
        text = {
            LazyColumn(verticalArrangement = Arrangement.spacedBy(6.dp), modifier = Modifier.heightIn(max = 420.dp)) {
                item {
                    Text(
                        stringResource(R.string.diag_header, r.request.bot, r.request.pack, r.attempts, SizeFormat.human(r.offset), r.errorCode ?: "—"),
                        style = MaterialTheme.typography.bodySmall,
                    )
                }
                val entries = log
                if (entries == null) {
                    item { Text(stringResource(R.string.diag_loading), style = MaterialTheme.typography.bodySmall) }
                } else if (entries.isEmpty()) {
                    item { Text(stringResource(R.string.diag_empty), style = MaterialTheme.typography.bodySmall) }
                } else {
                    items(entries.reversed(), key = { it.id }) { e ->
                        Text(
                            "${fmt.format(Date(e.atMs))}  ${e.fromState} —${e.event}→ ${e.toState ?: "·"}" + (e.note?.let { "\n  $it" } ?: ""),
                            style = MaterialTheme.typography.bodySmall.copy(fontFamily = FontFamily.Monospace),
                        )
                    }
                }
            }
        },
        confirmButton = { TextButton(onClick = onDismiss) { Text(stringResource(R.string.action_close)) } },
    )
}
