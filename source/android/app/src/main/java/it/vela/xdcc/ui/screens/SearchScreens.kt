package it.vela.xdcc.ui.screens

import android.content.ClipData
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import it.vela.xdcc.ui.components.velaCardColors
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.Sort
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.ContentCopy
import androidx.compose.material.icons.rounded.Download
import androidx.compose.material.icons.rounded.FilterList
import androidx.compose.material.icons.rounded.Search
import androidx.compose.material.icons.rounded.SearchOff
import androidx.compose.material.icons.rounded.Source
import androidx.compose.material3.Badge
import androidx.compose.material3.BadgedBox
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.InputChip
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.RadioButton
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.SheetValue
import androidx.compose.material3.rememberBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.ClipEntry
import androidx.compose.ui.platform.LocalClipboard
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalResources
import androidx.compose.ui.res.pluralStringResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import it.vela.xdcc.R
import it.vela.xdcc.container
import it.vela.xdcc.data.AppSettings
import it.vela.xdcc.data.SearchFilter
import it.vela.xdcc.data.SearchMode
import it.vela.xdcc.data.SearchOutcome
import it.vela.xdcc.data.SourceKind
import it.vela.xdcc.ui.theme.LocalVelaColors
import it.vela.xdcc.data.SearchHit
import it.vela.xdcc.data.SizeRange
import it.vela.xdcc.data.SortOrder
import it.vela.xdcc.data.search.FileType
import it.vela.xdcc.data.search.Quality
import it.vela.xdcc.data.search.QueryParser
import it.vela.xdcc.download.DownloadRequest
import it.vela.xdcc.irc.ConnState
import it.vela.xdcc.irc.SizeFormat
import it.vela.xdcc.irc.Xdcc
import it.vela.xdcc.ui.Texts
import it.vela.xdcc.ui.components.EmptyState
import it.vela.xdcc.ui.components.StatusDot
import it.vela.xdcc.ui.components.connStateColor
import it.vela.xdcc.ui.theme.Monospace
import it.vela.xdcc.ui.theme.VelaShapes
import it.vela.xdcc.ui.theme.velaGradient
import kotlinx.coroutines.launch

/** Opacity of the previous results while new ones load (D-052). */
private const val DIMMED_ALPHA = 0.55f

/** Languages offered in the filter: only codes the classifier can recognize. */
private val FILTER_LANGUAGES = listOf("IT", "EN", "DE", "FR", "ES", "JA", "MULTI")

private fun typeLabel(t: FileType) = when (t) {
    FileType.VIDEO -> R.string.type_video
    FileType.AUDIO -> R.string.type_audio
    FileType.DOCUMENT -> R.string.type_document
    FileType.ARCHIVE -> R.string.type_archive
    FileType.OTHER -> R.string.type_other
}

private fun qualityLabel(q: Quality) = when (q) {
    Quality.SD -> "SD"
    Quality.HD720 -> "720p"
    Quality.HD1080 -> "1080p"
    Quality.UHD4K -> "4K"
}

private fun sizeLabel(r: SizeRange) = when (r) {
    SizeRange.UNDER_100M -> R.string.size_under_100m
    SizeRange.FROM_100M_TO_1G -> R.string.size_100m_1g
    SizeRange.FROM_1G_TO_5G -> R.string.size_1g_5g
    SizeRange.OVER_5G -> R.string.size_over_5g
}

private fun sortLabel(s: SortOrder) = when (s) {
    SortOrder.RELEVANCE -> R.string.sort_relevance
    SortOrder.SIZE_DESC -> R.string.sort_size_desc
    SortOrder.SIZE_ASC -> R.string.sort_size_asc
    SortOrder.RECENT -> R.string.sort_recent
}

/** Download request from the indexed pack: network = resolved server profile (the user's or created from the directory). */
private fun SearchHit.toRequest(profileId: Long, serverName: String) = DownloadRequest(
    networkId = profileId.toString(),
    serverName = serverName,
    channel = row.channel.ifEmpty { null },
    bot = row.bot,
    pack = row.packNumber,
    listedName = row.name,
    listedSize = row.sizeBytes,
)

private fun SearchHit.xdccCommand() = "/msg ${row.bot} xdcc send #${row.packNumber}"

/**
 * Search: instant search while typing in the user's sources
 * or in the global index (with consent, scope and typed
 * outcomes, M6_DESIGN §1, §5), recognition of a pasted XDCC command.
 */
@Composable
fun SearchScreen(onAddServer: () -> Unit, onSources: () -> Unit, onResults: () -> Unit, onDownloads: () -> Unit, onDirectory: () -> Unit, onSettings: () -> Unit) {
    val ctx = LocalContext.current
    val c = ctx.container
    val conns by c.connections.connections.collectAsStateWithLifecycle()
    val sources by c.index.observeSources().collectAsStateWithLifecycle(initialValue = emptyList())
    val settings by c.settings.settings.collectAsStateWithLifecycle(initialValue = AppSettings())
    val outcome by c.search.outcome.collectAsStateWithLifecycle()
    val states by c.globalStore.observeStates().collectAsStateWithLifecycle(initialValue = emptyList())
    val labels = remember(sources, states) { sourceLabels(sources, states) }
    val allTotal by c.index.observeTotal().collectAsStateWithLifecycle(initialValue = 0)
    val localTotal by c.index.observeLocalTotal().collectAsStateWithLifecycle(initialValue = 0)
    val total = if (settings.searchMode == SearchMode.GLOBAL_INDEX) allTotal else localTotal
    val query by c.search.query.collectAsStateWithLifecycle()
    val ui by c.search.ui.collectAsStateWithLifecycle()
    val profiles by c.servers.observeProfiles().collectAsStateWithLifecycle(initialValue = emptyList())
    val connected = conns.values.firstOrNull { it.state == ConnState.CONNECTED } ?: conns.values.firstOrNull()
    val pasted = remember(query) { Xdcc.parse(query) }
    val scope = rememberCoroutineScope()

    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState())) {
        // Gradient allowed (Search header). Text in inverseOnSurface: minimum ratio along the whole gradient
        // 5.63:1 (dark, worst point ~78 % toward magenta) and 5.66:1 (light); onPrimary dropped to 4.18:1 midway.
        Column(
            Modifier.fillMaxWidth()
                .clip(RoundedCornerShape(bottomStart = 28.dp, bottomEnd = 28.dp))
                .background(velaGradient(MaterialTheme.colorScheme))
                .statusBarsPadding()
                .padding(start = 20.dp, end = 20.dp, top = 20.dp, bottom = 24.dp),
            verticalArrangement = Arrangement.spacedBy(4.dp),
        ) {
            val onHero = MaterialTheme.colorScheme.inverseOnSurface
            Text(stringResource(R.string.app_name), style = MaterialTheme.typography.headlineMedium, fontWeight = FontWeight.Bold, color = onHero)
            Text(stringResource(R.string.tagline), style = MaterialTheme.typography.bodyLarge, color = onHero)
            val statusText = connected?.let { "${it.serverName} · ${Texts.connState(ctx, it.state)}" } ?: stringResource(R.string.conn_none)
            val statusCd = stringResource(R.string.conn_status_cd, statusText)
            // Status pill on a solid surfaceContainerLowest background: onSurface text 16.2:1 (dark) / 17.8:1 (light), never text on the gradient.
            Surface(
                shape = RoundedCornerShape(50), color = MaterialTheme.colorScheme.surfaceContainerLowest,
                modifier = Modifier.padding(top = 12.dp).semantics(mergeDescendants = true) { contentDescription = statusCd },
            ) {
                Row(Modifier.heightIn(min = 36.dp).padding(horizontal = 14.dp, vertical = 6.dp), verticalAlignment = Alignment.CenterVertically) {
                    StatusDot(connStateColor(connected?.state))
                    Spacer(Modifier.width(8.dp))
                    Text(statusText, style = MaterialTheme.typography.labelLarge, color = MaterialTheme.colorScheme.onSurface, maxLines = 2, overflow = TextOverflow.Ellipsis)
                }
            }
        }
        // 104 dp bottom margin: the panel's floating button does not cover the last control (verified on emulator).
        Column(Modifier.padding(start = 16.dp, top = 20.dp, end = 16.dp, bottom = 104.dp), verticalArrangement = Arrangement.spacedBy(16.dp)) {
            ModeSelector(settings)
            val global = settings.searchMode == SearchMode.GLOBAL_INDEX
            if (global) {
                ScopeSection(settings, onExclusions = onDirectory)
                IndexStatusLine(total)
            }
            val localSources = sources.filterNot { SourceKind.isGlobal(it.kind) }
            // Local: needs the user's sources; global: needs an index (typed outcome, CONTRACTS §12).
            val hasSources = if (global) outcome != SearchOutcome.INDEX_MISSING && outcome != SearchOutcome.INDEX_UNAUTHORIZED else localSources.isNotEmpty()
            OutlinedTextField(
                value = query,
                onValueChange = { c.search.query.value = it },
                // Global mode: typing is always possible, the live search can fill an empty index (D-051).
                enabled = hasSources || global || query.isNotEmpty(),
                singleLine = true,
                leadingIcon = { Icon(Icons.Rounded.Search, contentDescription = null) },
                trailingIcon = {
                    // Immediate feedback next to the field (< 100 ms, D-052) while local or live results load.
                    val busy = query.isNotBlank() && (ui.loading || ui.liveRunning)
                    if (busy || query.isNotEmpty()) {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            if (busy) SearchSpinner(size = 20)
                            if (query.isNotEmpty()) {
                                IconButton(onClick = { c.search.query.value = "" }) { Icon(Icons.Rounded.Close, contentDescription = stringResource(R.string.action_clear)) }
                            }
                        }
                    }
                },
                label = { Text(stringResource(R.string.search_field_label)) },
                supportingText = {
                    Text(
                        if (hasSources || global) pluralStringResource(R.plurals.search_field_hint, total, total, if (global) sources.size else localSources.size)
                        else stringResource(R.string.search_field_no_sources),
                    )
                },
                // Large field (64 dp, 20 dp radius) on a tonal container, primary border when active.
                shape = VelaShapes.card,
                colors = OutlinedTextFieldDefaults.colors(
                    focusedContainerColor = MaterialTheme.colorScheme.surfaceContainerHigh,
                    unfocusedContainerColor = MaterialTheme.colorScheme.surfaceContainerHigh,
                    disabledContainerColor = MaterialTheme.colorScheme.surfaceContainer,
                    unfocusedBorderColor = MaterialTheme.colorScheme.outlineVariant,
                ),
                textStyle = MaterialTheme.typography.bodyLarge,
                modifier = Modifier.fillMaxWidth().heightIn(min = 64.dp),
            )
            // Status under the field (where the action happened): providers, elapsed time, errors, Stop/Retry.
            if (global && query.isNotBlank()) {
                LiveSearchStatus(
                    ui, c.search.clock,
                    onStop = { c.search.cancelLive() },
                    onRetry = { c.search.forgetLive(); c.search.refresh() },
                    onSettings = onSettings,
                )
                NoResultsHelp(ui, settings)
            }
            if (pasted != null) {
                PastedCommandCard(
                    bot = pasted.bot, packs = pasted.packs,
                    profiles = profiles.map { it.id to it.name },
                    onDownload = { profileId, profileName ->
                        scope.launch {
                            for (p in pasted.packs) c.downloads.enqueue(DownloadRequest(profileId.toString(), profileName, null, pasted.bot, p, null, null))
                            onDownloads()
                        }
                    },
                )
            }
            // While a live search runs the index may be about to appear: "searching" is shown, not "missing".
            if (global) GlobalOutcomeState(if (ui.liveRunning) SearchOutcome.OK else outcome)
            when {
                global && !hasSources -> Unit
                !hasSources -> {
                    EmptyState(Icons.Rounded.SearchOff, stringResource(R.string.search_empty_title), stringResource(R.string.search_empty_body))
                    Button(onClick = onSources, shape = VelaShapes.button, modifier = Modifier.fillMaxWidth().heightIn(min = 56.dp)) {
                        Icon(Icons.Rounded.Source, contentDescription = null)
                        Spacer(Modifier.width(8.dp))
                        Text(stringResource(R.string.action_add_source))
                    }
                    if (profiles.isEmpty()) {
                        OutlinedButton(onClick = onAddServer, shape = VelaShapes.button, modifier = Modifier.fillMaxWidth().heightIn(min = 56.dp)) {
                            Text(stringResource(R.string.action_add_server))
                        }
                    }
                }
                ui.queried -> {
                    // Previous results stay visible but attenuated while the new ones load (never an empty screen).
                    Column(Modifier.alpha(if (ui.loading) DIMMED_ALPHA else 1f), verticalArrangement = Arrangement.spacedBy(16.dp)) {
                        // "Show 0 results" would be a dead end: hidden (the empty state explains why, D-054).
                        if (ui.total > 0) {
                            Button(onClick = onResults, shape = VelaShapes.button, modifier = Modifier.fillMaxWidth().heightIn(min = 56.dp)) {
                                Text(pluralStringResource(R.plurals.search_show_results, ui.total, ui.total))
                            }
                        }
                        ui.hits.take(3).forEach { h -> ResultCard(listOf(h), QueryParser.parse(query).include.map { it.text }, labels[h.row.sourceId], onClick = onResults) }
                    }
                }
            }
            Text(stringResource(R.string.legal_notice), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
    }
}

@Composable
private fun PastedCommandCard(bot: String, packs: List<Int>, profiles: List<Pair<Long, String>>, onDownload: (Long, String) -> Unit) {
    var menu by remember { mutableStateOf(false) }
    var chosen by remember(profiles) { mutableStateOf(profiles.singleOrNull()) }
    Card(shape = VelaShapes.card, colors = velaCardColors(), modifier = Modifier.fillMaxWidth()) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(stringResource(R.string.pasted_title), style = MaterialTheme.typography.titleMedium)
            Text(stringResource(R.string.pasted_body, bot, packs.joinToString(", ") { "#$it" }), style = MaterialTheme.typography.bodyMedium)
            if (profiles.isEmpty()) {
                Text(stringResource(R.string.pasted_no_server), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            } else {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    OutlinedButton(onClick = { menu = true }, modifier = Modifier.heightIn(min = 48.dp)) { Text(chosen?.second ?: stringResource(R.string.pasted_choose_server)) }
                    DropdownMenu(expanded = menu, onDismissRequest = { menu = false }) {
                        profiles.forEach { p -> DropdownMenuItem(text = { Text(p.second) }, onClick = { chosen = p; menu = false }) }
                    }
                }
                Text(stringResource(R.string.pasted_channel_note), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                Button(onClick = { chosen?.let { onDownload(it.first, it.second) } }, enabled = chosen != null, shape = VelaShapes.button, modifier = Modifier.fillMaxWidth().heightIn(min = 56.dp)) {
                    Icon(Icons.Rounded.Download, contentDescription = null)
                    Spacer(Modifier.width(8.dp))
                    Text(stringResource(R.string.action_download))
                }
            }
        }
    }
}

/**
 * Results (CONTRACTS §16): compact bar
 * ≤56 dp with Filters button and badge, removable chips of the active filters,
 * short sorting; sheet with the full sections and a count
 * preview. Paginated list with "same file, N sources" groups.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun ResultsScreen(onSearch: () -> Unit, onDownloads: () -> Unit, onSettings: () -> Unit) {
    val ctx = LocalContext.current
    val c = ctx.container
    val ui by c.search.ui.collectAsStateWithLifecycle()
    val filter by c.search.filter.collectAsStateWithLifecycle()
    val query by c.search.query.collectAsStateWithLifecycle()
    val terms = remember(query) { QueryParser.parse(query).include.map { it.text } }
    var sheet by remember { mutableStateOf(false) }
    var detail by remember { mutableStateOf<List<SearchHit>?>(null) }
    val snackbar = remember { SnackbarHostState() }
    val scope = rememberCoroutineScope()
    val listState = rememberLazyListState()
    val groups = remember(ui.hits) { ui.groups }
    val nearEnd by remember { derivedStateOf { listState.layoutInfo.visibleItemsInfo.lastOrNull()?.index ?: 0 } }
    LaunchedEffect(nearEnd, groups.size) { if (groups.isNotEmpty() && nearEnd >= groups.size - 10) c.search.loadMore() }
    val queuedText = stringResource(R.string.download_queued)
    val openText = stringResource(R.string.action_open_downloads)
    val sources by c.index.observeSources().collectAsStateWithLifecycle(initialValue = emptyList())
    val states by c.globalStore.observeStates().collectAsStateWithLifecycle(initialValue = emptyList())
    val labels = remember(sources, states) { sourceLabels(sources, states) }
    val settings by c.settings.settings.collectAsStateWithLifecycle(initialValue = AppSettings())
    val outcome by c.search.outcome.collectAsStateWithLifecycle()
    val resources = LocalResources.current

    fun download(h: SearchHit) {
        scope.launch {
            // Global result (profile_id < 0): profile with the same host or created from the directory (M6_DESIGN §4).
            val res = c.directory.resolveProfile(h.row.profileId)
            if (res == null) {
                snackbar.showSnackbar(Texts.errorByCode(ctx, "IDX-SYNC").what)
                return@launch
            }
            c.downloads.enqueue(h.toRequest(res.profileId, res.name))
            if (res.created) snackbar.showSnackbar(resources.getString(R.string.profile_created_from_directory, res.name))
            if (snackbar.showSnackbar(queuedText, actionLabel = openText) == androidx.compose.material3.SnackbarResult.ActionPerformed) onDownloads()
        }
    }

    Column(Modifier.fillMaxSize()) {
        FilterBar(filter, onOpen = { sheet = true }, onChange = { c.search.filter.value = it })
        HorizontalDivider(color = MaterialTheme.colorScheme.outline)
        if (!ui.queried) {
            Column(Modifier.fillMaxSize().padding(16.dp), verticalArrangement = Arrangement.Center) {
                EmptyState(Icons.Rounded.Search, stringResource(R.string.results_empty_title), stringResource(R.string.results_empty_body))
                TextButton(onClick = onSearch, modifier = Modifier.align(Alignment.CenterHorizontally)) { Text(stringResource(R.string.action_go_search)) }
            }
        } else {
            Text(
                pluralStringResource(R.plurals.results_count, ui.total, ui.total, query),
                style = MaterialTheme.typography.labelLarge,
                modifier = Modifier.padding(horizontal = 16.dp, vertical = 8.dp),
            )
            if (settings.searchMode == SearchMode.GLOBAL_INDEX && query.isNotBlank()) {
                LiveSearchStatus(
                    ui, c.search.clock,
                    onStop = { c.search.cancelLive() },
                    onRetry = { c.search.forgetLive(); c.search.refresh() },
                    onSettings = onSettings,
                    modifier = Modifier.padding(horizontal = 16.dp),
                    spinner = true,
                )
                NoResultsHelp(ui, settings, Modifier.padding(horizontal = 16.dp, vertical = 8.dp))
            }
            if (settings.searchMode == SearchMode.GLOBAL_INDEX && outcome == SearchOutcome.INDEX_STALE) {
                Text(
                    stringResource(R.string.search_global_stale), style = MaterialTheme.typography.bodySmall, color = LocalVelaColors.current.warning,
                    modifier = Modifier.padding(horizontal = 16.dp),
                )
            }
            if (ui.total == 0 && !ui.liveRunning && !noResultsHelpVisible(ui, settings)) {
                EmptyState(Icons.Rounded.SearchOff, stringResource(R.string.results_none_title), stringResource(R.string.results_none_body), Modifier.padding(16.dp))
            }
            LazyColumn(state = listState, modifier = Modifier.alpha(if (ui.loading && !ui.loadingMore) DIMMED_ALPHA else 1f), contentPadding = PaddingValues(16.dp, 0.dp, 16.dp, 104.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                items(groups, key = { it.first().row.id }) { g -> ResultCard(g, terms, labels[g.first().row.sourceId], onClick = { detail = g }, onDownload = { download(g.first()) }) }
            }
        }
        SnackbarHost(snackbar)
    }

    if (sheet) FilterSheet(filter, onDismiss = { sheet = false }, onApply = { c.search.filter.value = it; sheet = false })
    detail?.let { g -> DetailSheet(g, onDismiss = { detail = null }, onDownload = { h -> detail = null; download(h) }) }
}

@Composable
private fun FilterBar(filter: SearchFilter, onOpen: () -> Unit, onChange: (SearchFilter) -> Unit) {
    var sortMenu by remember { mutableStateOf(false) }
    val removeCd = stringResource(R.string.filter_remove_cd)
    Row(
        Modifier.fillMaxWidth().height(56.dp).padding(horizontal = 8.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        val filtersCd = pluralStringResource(R.plurals.filters_cd, filter.activeCount, filter.activeCount)
        BadgedBox(badge = { if (filter.activeCount > 0) Badge { Text("${filter.activeCount}") } }) {
            FilledTonalButton(onClick = onOpen, modifier = Modifier.semantics { contentDescription = filtersCd }) {
                Icon(Icons.Rounded.FilterList, contentDescription = null)
                Spacer(Modifier.width(4.dp))
                Text(stringResource(R.string.filters))
            }
        }
        Row(Modifier.weight(1f).horizontalScroll(rememberScrollState()).padding(horizontal = 8.dp), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            filter.types.forEach { t ->
                ActiveChip(stringResource(typeLabel(t)), removeCd) { onChange(filter.copy(types = filter.types - t)) }
            }
            filter.sizes.forEach { s ->
                ActiveChip(stringResource(sizeLabel(s)), removeCd) { onChange(filter.copy(sizes = filter.sizes - s)) }
            }
            filter.qualities.forEach { q ->
                ActiveChip(qualityLabel(q), removeCd) { onChange(filter.copy(qualities = filter.qualities - q)) }
            }
            filter.languages.forEach { l ->
                ActiveChip(l, removeCd) { onChange(filter.copy(languages = filter.languages - l)) }
            }
        }
        Column {
            TextButton(onClick = { sortMenu = true }) {
                Icon(Icons.AutoMirrored.Rounded.Sort, contentDescription = null)
                Spacer(Modifier.width(4.dp))
                Text(stringResource(sortLabel(filter.sort)), maxLines = 1)
            }
            DropdownMenu(expanded = sortMenu, onDismissRequest = { sortMenu = false }) {
                SortOrder.entries.forEach { s ->
                    DropdownMenuItem(text = { Text(stringResource(sortLabel(s))) }, onClick = { onChange(filter.copy(sort = s)); sortMenu = false })
                }
            }
        }
    }
}

@Composable
private fun ActiveChip(label: String, removeCd: String, onRemove: () -> Unit) {
    InputChip(
        selected = true, onClick = onRemove, label = { Text(label) },
        trailingIcon = { Icon(Icons.Rounded.Close, contentDescription = "$removeCd $label") },
    )
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun FilterSheet(initial: SearchFilter, onDismiss: () -> Unit, onApply: (SearchFilter) -> Unit) {
    val ctx = LocalContext.current
    var draft by remember { mutableStateOf(initial) }
    var preview by remember { mutableIntStateOf(-1) }
    LaunchedEffect(draft) { preview = ctx.container.search.previewCount(draft) }
    ModalBottomSheet(onDismissRequest = onDismiss, sheetState = rememberBottomSheetState(SheetValue.Hidden)) {
        Column(Modifier.verticalScroll(rememberScrollState()).padding(horizontal = 16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
            Text(stringResource(R.string.filters), style = MaterialTheme.typography.titleLarge)
            Section(stringResource(R.string.filter_type)) {
                FileType.entries.forEach { t ->
                    FilterChip(draft.types.contains(t), onClick = { draft = draft.copy(types = draft.types.toggle(t)) }, label = { Text(stringResource(typeLabel(t))) })
                }
            }
            Section(stringResource(R.string.filter_size)) {
                SizeRange.entries.forEach { s ->
                    FilterChip(draft.sizes.contains(s), onClick = { draft = draft.copy(sizes = draft.sizes.toggle(s)) }, label = { Text(stringResource(sizeLabel(s))) })
                }
            }
            Section(stringResource(R.string.filter_quality)) {
                Quality.entries.forEach { q ->
                    FilterChip(draft.qualities.contains(q), onClick = { draft = draft.copy(qualities = draft.qualities.toggle(q)) }, label = { Text(qualityLabel(q)) })
                }
            }
            Section(stringResource(R.string.filter_language)) {
                FILTER_LANGUAGES.forEach { l ->
                    FilterChip(draft.languages.contains(l), onClick = { draft = draft.copy(languages = draft.languages.toggle(l)) }, label = { Text(l) })
                }
            }
            Text(stringResource(R.string.filter_heuristic_note), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            Text(stringResource(R.string.filter_sort), style = MaterialTheme.typography.titleSmall)
            SortOrder.entries.forEach { s ->
                Row(
                    Modifier.fillMaxWidth().heightIn(min = 48.dp).selectable(draft.sort == s, role = Role.RadioButton) { draft = draft.copy(sort = s) },
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    RadioButton(selected = draft.sort == s, onClick = null)
                    Text(stringResource(sortLabel(s)), modifier = Modifier.padding(start = 12.dp))
                }
            }
            Row(Modifier.fillMaxWidth().padding(vertical = 16.dp), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                OutlinedButton(onClick = { draft = SearchFilter(initial.query) }, modifier = Modifier.weight(1f).heightIn(min = 48.dp)) {
                    Text(stringResource(R.string.filter_reset))
                }
                Button(onClick = { onApply(draft) }, modifier = Modifier.weight(1f).heightIn(min = 48.dp)) {
                    Text(if (preview >= 0) pluralStringResource(R.plurals.filter_show_n, preview, preview) else stringResource(R.string.filter_show))
                }
            }
        }
    }
}

private fun <T> Set<T>.toggle(v: T): Set<T> = if (contains(v)) this - v else this + v

@Composable
private fun Section(title: String, content: @Composable () -> Unit) {
    Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Text(title, style = MaterialTheme.typography.titleSmall)
        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) { content() }
    }
}

/** Searched terms in primary bold (result card): contrast 10.2:1 dark, 5.4:1 light on the card. */
private fun highlight(name: String, terms: List<String>, accent: Color): AnnotatedString = buildAnnotatedString {
    val lower = name.lowercase()
    val marks = BooleanArray(name.length)
    for (t in terms) {
        var i = lower.indexOf(t)
        while (i >= 0 && t.isNotEmpty()) {
            for (k in i until minOf(name.length, i + t.length)) marks[k] = true
            i = lower.indexOf(t, i + t.length)
        }
    }
    var i = 0
    while (i < name.length) {
        val bold = marks[i]
        var j = i
        while (j < name.length && marks[j] == bold) j++
        if (bold) withStyle(SpanStyle(fontWeight = FontWeight.Bold, color = accent)) { append(name.substring(i, j)) } else append(name.substring(i, j))
        i = j
    }
}

@Composable
private fun ResultCard(group: List<SearchHit>, terms: List<String>, source: String?, onClick: () -> Unit, onDownload: (() -> Unit)? = null) {
    val h = group.first()
    Card(
        shape = VelaShapes.card,
        colors = velaCardColors(),
        modifier = Modifier.fillMaxWidth().clickable(onClick = onClick),
    ) {
        // Full-width name (not split by the button), then metadata; badge and compact Download button on the same row, on the right.
        Column(Modifier.padding(start = 16.dp, top = 14.dp, bottom = 12.dp, end = 12.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Text(
                highlight(h.row.name, terms, MaterialTheme.colorScheme.primary),
                style = MaterialTheme.typography.titleMedium, maxLines = 2, overflow = TextOverflow.Ellipsis,
            )
            Text(
                listOfNotNull(h.row.bot, "#${h.row.packNumber}", h.row.sizeBytes?.let(SizeFormat::human)).joinToString(" · ") +
                    " · " + h.row.network + if (h.row.channel.isNotEmpty()) " ${h.row.channel}" else "",
                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                maxLines = 2, overflow = TextOverflow.Ellipsis,
            )
            Row(verticalAlignment = Alignment.CenterVertically) {
                FlowRow(
                    Modifier.weight(1f), horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(4.dp),
                ) {
                    Tag(stringResource(typeLabel(FileType.valueOf(h.row.type))), TagKind.TYPE)
                    h.row.quality?.let { Tag(qualityLabel(Quality.valueOf(it)), TagKind.QUALITY) }
                    h.row.languages.split(',').filter { it.isNotEmpty() }.forEach { Tag(it, TagKind.TYPE) }
                    if (group.size > 1) Tag(pluralStringResource(R.plurals.result_sources_n, group.size, group.size), TagKind.TYPE)
                    if (h.stale) Tag(stringResource(R.string.result_stale), TagKind.WARN)
                    // Provenance always visible (CONTRACTS §12): local source or index publisher.
                    source?.let { Tag(stringResource(R.string.result_source_badge, it), TagKind.TYPE) }
                }
                if (onDownload != null) {
                    Spacer(Modifier.width(8.dp))
                    // Primary action = primary (tonal primaryContainer), 48 dp, icon + label (never icon only).
                    val cd = stringResource(R.string.action_download_cd, h.row.name)
                    FilledTonalButton(
                        onClick = onDownload, shape = VelaShapes.button,
                        colors = ButtonDefaults.filledTonalButtonColors(
                            containerColor = MaterialTheme.colorScheme.primaryContainer,
                            contentColor = MaterialTheme.colorScheme.onPrimaryContainer,
                        ),
                        contentPadding = PaddingValues(start = 12.dp, end = 16.dp),
                        modifier = Modifier.heightIn(min = 48.dp).semantics { contentDescription = cd },
                    ) {
                        Icon(Icons.Rounded.Download, contentDescription = null, modifier = Modifier.size(20.dp))
                        Spacer(Modifier.width(6.dp))
                        Text(stringResource(R.string.action_download), maxLines = 1)
                    }
                }
            }
        }
    }
}

private enum class TagKind { TYPE, QUALITY, WARN }

/** 8 dp badge: neutral type/language, quality in magenta (accent), outdated data in error. */
@Composable
private fun Tag(text: String, kind: TagKind) {
    val cs = MaterialTheme.colorScheme
    val (bg, fg) = when (kind) {
        TagKind.TYPE -> cs.surfaceContainerHighest to cs.onSurfaceVariant
        TagKind.QUALITY -> cs.secondaryContainer to cs.onSecondaryContainer
        TagKind.WARN -> cs.errorContainer to cs.onErrorContainer
    }
    Surface(
        shape = VelaShapes.badge, color = bg, contentColor = fg,
        border = if (kind == TagKind.TYPE) BorderStroke(1.dp, cs.outlineVariant) else null,
    ) {
        Text(text, style = MaterialTheme.typography.labelMedium, modifier = Modifier.padding(horizontal = 8.dp, vertical = 3.dp))
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun DetailSheet(group: List<SearchHit>, onDismiss: () -> Unit, onDownload: (SearchHit) -> Unit) {
    val ctx = LocalContext.current
    val clipboard = LocalClipboard.current
    val scope = rememberCoroutineScope()
    var selected by remember(group) { mutableStateOf(group.first()) }
    val h = selected
    ModalBottomSheet(onDismissRequest = onDismiss) {
        Column(Modifier.verticalScroll(rememberScrollState()).padding(horizontal = 16.dp).padding(bottom = 24.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            SelectionContainer { Text(h.row.name, style = MaterialTheme.typography.titleMedium) }
            Meta(stringResource(R.string.meta_bot), h.row.bot)
            Meta(stringResource(R.string.meta_pack), "#${h.row.packNumber}")
            Meta(stringResource(R.string.meta_size), h.row.sizeBytes?.let { "${SizeFormat.human(it)} ($it B)" } ?: stringResource(R.string.meta_unknown))
            Meta(stringResource(R.string.meta_network), h.row.network)
            Meta(stringResource(R.string.meta_channel), h.row.channel.ifEmpty { stringResource(R.string.meta_none) })
            h.row.gets?.let { Meta(stringResource(R.string.meta_gets), it.toString()) }
            Meta(stringResource(R.string.meta_seen), Texts.ago(ctx, h.row.lastSeenAt))
            if (h.stale) Text(stringResource(R.string.result_stale_explain), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error)
            Text(stringResource(R.string.meta_why_order), style = MaterialTheme.typography.titleSmall)
            Text(
                listOfNotNull(
                    stringResource(R.string.why_terms),
                    if (h.nameStartsWithQuery) stringResource(R.string.why_starts) else null,
                    if (h.fresh) stringResource(R.string.why_fresh) else stringResource(R.string.why_not_fresh),
                ).joinToString(" · "),
                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            Text(stringResource(R.string.meta_command), style = MaterialTheme.typography.titleSmall)
            Surface(shape = VelaShapes.chip, color = MaterialTheme.colorScheme.surfaceContainerHighest) {
                SelectionContainer { Text(h.xdccCommand(), style = Monospace, modifier = Modifier.padding(12.dp).fillMaxWidth()) }
            }
            if (group.size > 1) {
                Text(pluralStringResource(R.plurals.result_alternatives, group.size, group.size), style = MaterialTheme.typography.titleSmall)
                group.forEach { alt ->
                    Row(
                        Modifier.fillMaxWidth().heightIn(min = 48.dp).selectable(alt == h, role = Role.RadioButton) { selected = alt },
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        RadioButton(selected = alt == h, onClick = null)
                        Text(
                            "${alt.row.bot} #${alt.row.packNumber} · ${alt.row.network} · ${Texts.ago(ctx, alt.row.lastSeenAt)}" +
                                if (alt == group.first()) " · " + stringResource(R.string.result_recommended) else "",
                            modifier = Modifier.padding(start = 12.dp), style = MaterialTheme.typography.bodyMedium,
                        )
                    }
                }
            }
            Row(horizontalArrangement = Arrangement.spacedBy(12.dp), modifier = Modifier.padding(top = 8.dp)) {
                Button(onClick = { onDownload(h) }, modifier = Modifier.weight(1f).heightIn(min = 56.dp), shape = VelaShapes.button) {
                    Icon(Icons.Rounded.Download, contentDescription = null)
                    Spacer(Modifier.width(8.dp))
                    Text(stringResource(R.string.action_download))
                }
                OutlinedButton(
                    onClick = { scope.launch { clipboard.setClipEntry(ClipEntry(ClipData.newPlainText("xdcc", h.xdccCommand()))) } },
                    modifier = Modifier.weight(1f).heightIn(min = 56.dp), shape = VelaShapes.button,
                ) {
                    Icon(Icons.Rounded.ContentCopy, contentDescription = null)
                    Spacer(Modifier.width(8.dp))
                    Text(stringResource(R.string.action_copy_command))
                }
            }
        }
    }
}

@Composable
private fun Meta(label: String, value: String) {
    Row(Modifier.fillMaxWidth()) {
        Text(label, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.width(120.dp))
        Text(value, style = MaterialTheme.typography.bodyMedium)
    }
}
