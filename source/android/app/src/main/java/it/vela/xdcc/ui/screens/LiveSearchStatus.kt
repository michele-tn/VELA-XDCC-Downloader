package it.vela.xdcc.ui.screens

import android.provider.Settings as AndroidSettings
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Block
import androidx.compose.material.icons.rounded.CheckCircle
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.ErrorOutline
import androidx.compose.material.icons.rounded.HourglassTop
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material.icons.rounded.Settings
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.pluralStringResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import it.vela.xdcc.R
import it.vela.xdcc.search.LiveStatus
import it.vela.xdcc.search.ProviderState
import it.vela.xdcc.search.SearchUi
import it.vela.xdcc.ui.theme.LocalVelaColors
import kotlinx.coroutines.delay

/*
 * Search status visible at all times (D-052; Nielsen heuristic 1, Material 3 progress
 * indicators), port of `windows/src/vela/ui/live_status.py`: indeterminate spinner, per-provider
 * state in words with an icon (never colour alone), elapsed time after [SLOW_AFTER_S] with the
 * provider limit, actionable errors, Stop / Retry / Settings, one polite announcement at start,
 * end and cancellation.
 */

/** After this many seconds the status shows the elapsed time and the provider limit. */
const val SLOW_AFTER_S = 10

/**
 * false if the user removed animations (Developer options / Accessibility "Remove animations":
 * `Settings.Global.ANIMATOR_DURATION_SCALE` = 0): the indicators are then static.
 */
@Composable
fun rememberAnimationsEnabled(): Boolean {
    val ctx = LocalContext.current
    return remember(ctx) { AndroidSettings.Global.getFloat(ctx.contentResolver, AndroidSettings.Global.ANIMATOR_DURATION_SCALE, 1f) != 0f }
}

/** Indeterminate circular indicator (static arc with animations removed), announced as "Search in progress". */
@Composable
fun SearchSpinner(modifier: Modifier = Modifier, size: Int = 24) {
    val cd = stringResource(R.string.search_spinner_cd)
    val m = modifier.size(size.dp).clearAndSetSemantics { contentDescription = cd }
    if (rememberAnimationsEnabled()) {
        CircularProgressIndicator(modifier = m, strokeWidth = 2.5.dp)
    } else {
        CircularProgressIndicator(progress = { 0.75f }, modifier = m, strokeWidth = 2.5.dp)
    }
}

@Composable
private fun providerText(p: ProviderState): String {
    val state = when (p.status) {
        LiveStatus.DONE -> pluralStringResource(R.plurals.live_state_hits, p.hits, p.hits)
        LiveStatus.WAITING -> stringResource(R.string.live_state_waiting)
        LiveStatus.RUNNING -> stringResource(R.string.live_state_running)
        LiveStatus.ERROR -> stringResource(R.string.live_state_error)
        LiveStatus.CANCELLED -> stringResource(R.string.live_state_cancelled)
    }
    return stringResource(R.string.live_provider_state, p.label, state)
}

/** User-language message with probable cause and action; never a raw code. */
@Composable
private fun errorText(p: ProviderState): String = when (p.error) {
    "IDX-NET" -> stringResource(R.string.search_live_err_net, p.label)
    "IDX-AUTH" -> stringResource(R.string.search_live_err_auth, p.label)
    "IDX-RATE" -> stringResource(R.string.search_live_err_rate, p.label, maxOf(1, p.retryAfterS))
    "IDX-FORMAT" -> stringResource(R.string.search_live_err_format, p.label)
    "IDX-TIMEOUT" -> stringResource(R.string.search_live_err_timeout, p.label, (p.timeoutMs / 1000).toInt())
    else -> stringResource(R.string.search_live_err_sync, p.label)
}

/**
 * Live status under the search field (global mode with a query). [spinner] false where the
 * screen already shows one next to the field. [clock] is the controller's monotonic clock.
 */
@Composable
fun LiveSearchStatus(
    ui: SearchUi,
    clock: () -> Long,
    onStop: () -> Unit,
    onRetry: () -> Unit,
    onSettings: () -> Unit,
    modifier: Modifier = Modifier,
    spinner: Boolean = false,
) {
    if (ui.providers.isEmpty()) {
        if (spinner && ui.loading) SearchSpinner(modifier, 20)
        return
    }
    val running = ui.liveRunning
    var now by remember { mutableLongStateOf(clock()) }
    LaunchedEffect(running, ui.liveStartedMs) {
        while (running) {
            now = clock()
            delay(1_000)
        }
    }
    val failed = ui.providers.filter { it.status == LiveStatus.ERROR }
    val stopped = ui.providers.any { it.status == LiveStatus.CANCELLED }
    val warning = LocalVelaColors.current.warning
    Column(modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(4.dp)) {
        // One compact text that changes only at start, end and cancellation: announced politely, no chatter.
        val summary = when {
            running -> stringResource(R.string.search_announce_started)
            stopped -> stringResource(R.string.search_announce_cancelled)
            else -> pluralStringResource(R.plurals.search_announce_done, ui.total, ui.total)
        }
        Row(verticalAlignment = Alignment.CenterVertically) {
            if (spinner && (running || ui.loading)) {
                SearchSpinner(size = 20)
                Spacer(Modifier.width(8.dp))
            }
            Text(
                summary, style = MaterialTheme.typography.labelLarge,
                modifier = Modifier.weight(1f).semantics { liveRegion = LiveRegionMode.Polite },
            )
            if (running) {
                val stopCd = stringResource(R.string.search_live_stop_cd)
                TextButton(onClick = onStop, modifier = Modifier.heightIn(min = 48.dp).semantics { contentDescription = stopCd }) {
                    Icon(Icons.Rounded.Close, contentDescription = null, modifier = Modifier.size(18.dp))
                    Spacer(Modifier.width(4.dp))
                    Text(stringResource(R.string.search_live_stop))
                }
            }
        }
        ui.providers.forEach { p ->
            Row(verticalAlignment = Alignment.CenterVertically) {
                val (icon, tint) = when (p.status) {
                    LiveStatus.WAITING, LiveStatus.RUNNING -> Icons.Rounded.HourglassTop to MaterialTheme.colorScheme.onSurfaceVariant
                    LiveStatus.DONE -> Icons.Rounded.CheckCircle to MaterialTheme.colorScheme.primary
                    LiveStatus.ERROR -> Icons.Rounded.ErrorOutline to warning
                    LiveStatus.CANCELLED -> Icons.Rounded.Block to MaterialTheme.colorScheme.onSurfaceVariant
                }
                Icon(icon, contentDescription = null, tint = tint, modifier = Modifier.size(18.dp))
                Spacer(Modifier.width(8.dp))
                Text(providerText(p), style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
        }
        val seconds = if (ui.liveStartedMs > 0) ((now - ui.liveStartedMs) / 1000).toInt() else 0
        if (running && seconds >= SLOW_AFTER_S) {
            val limit = (ui.providers.filter { it.active }.maxOfOrNull { it.timeoutMs } ?: 0L) / 1000
            Text(stringResource(R.string.search_live_elapsed, seconds, limit.toInt()), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        if (!running) {
            failed.forEach { p ->
                Row(verticalAlignment = Alignment.Top) {
                    Icon(Icons.Rounded.ErrorOutline, contentDescription = null, tint = warning, modifier = Modifier.size(18.dp))
                    Spacer(Modifier.width(8.dp))
                    Text(errorText(p), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurface)
                }
            }
            if (failed.isNotEmpty()) {
                val ok = ui.providers.any { it.status == LiveStatus.DONE }
                Text(
                    stringResource(if (ok) R.string.search_live_partial else R.string.search_live_all_failed),
                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
            if (failed.isNotEmpty() || stopped) {
                FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    TextButton(onClick = onRetry, modifier = Modifier.heightIn(min = 48.dp)) {
                        Icon(Icons.Rounded.Refresh, contentDescription = null, modifier = Modifier.size(18.dp))
                        Spacer(Modifier.width(4.dp))
                        Text(stringResource(R.string.action_retry))
                    }
                    if (failed.any { it.error == "IDX-AUTH" }) {
                        TextButton(onClick = onSettings, modifier = Modifier.heightIn(min = 48.dp)) {
                            Icon(Icons.Rounded.Settings, contentDescription = null, modifier = Modifier.size(18.dp))
                            Spacer(Modifier.width(4.dp))
                            Text(stringResource(R.string.search_live_settings))
                        }
                    }
                }
            }
        }
    }
}
