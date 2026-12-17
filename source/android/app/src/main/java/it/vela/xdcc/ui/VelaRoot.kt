package it.vela.xdcc.ui

import androidx.activity.compose.BackHandler
import androidx.compose.animation.core.FastOutSlowInEasing
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.tween
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.foundation.background
import androidx.compose.foundation.gestures.Orientation
import androidx.compose.foundation.gestures.draggable
import androidx.compose.foundation.gestures.rememberDraggableState
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.Download
import androidx.compose.material.icons.automirrored.outlined.FormatListBulleted
import androidx.compose.material.icons.outlined.MoreHoriz
import androidx.compose.material.icons.outlined.Search
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Download
import androidx.compose.material.icons.automirrored.rounded.FormatListBulleted
import androidx.compose.material.icons.rounded.MoreHoriz
import androidx.compose.material.icons.rounded.Search
import androidx.compose.material.icons.rounded.Terminal
import androidx.compose.material3.ExtendedFloatingActionButton
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.VerticalDivider
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.foundation.layout.consumeWindowInsets
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.navigation.NavHostController
import androidx.navigation.NavType
import androidx.navigation.compose.NavHost
import androidx.navigation.compose.composable
import androidx.navigation.compose.currentBackStackEntryAsState
import androidx.navigation.compose.rememberNavController
import androidx.navigation.navArgument
import it.vela.xdcc.R
import it.vela.xdcc.container
import it.vela.xdcc.data.AppSettings
import it.vela.xdcc.irc.LearnTopic
import it.vela.xdcc.ui.components.rememberReduceMotion
import it.vela.xdcc.ui.panel.CommandPanelContent
import it.vela.xdcc.ui.screens.ConsoleScreen
import it.vela.xdcc.ui.screens.DirectoryScreen
import it.vela.xdcc.ui.screens.DownloadsScreen
import it.vela.xdcc.ui.screens.LearnCardScreen
import it.vela.xdcc.ui.screens.LearnListScreen
import it.vela.xdcc.ui.screens.MoreScreen
import it.vela.xdcc.ui.screens.ResultsScreen
import it.vela.xdcc.ui.screens.SearchScreen
import it.vela.xdcc.ui.screens.ServerEditScreen
import it.vela.xdcc.ui.screens.ServersScreen
import it.vela.xdcc.ui.screens.SettingsScreen
import it.vela.xdcc.ui.screens.SourcesScreen

object Routes {
    const val SEARCH = "search"
    const val RESULTS = "results"
    const val DOWNLOADS = "downloads"
    const val MORE = "more"
    const val SERVERS = "servers"
    const val SOURCES = "sources"
    const val DIRECTORY = "directory"
    const val SERVER_EDIT = "server/{id}"
    const val CONSOLE = "console"
    const val SETTINGS = "settings"
    const val LEARN = "learn"
    const val LEARN_CARD = "learn/{topic}?entry={entry}"
    fun serverEdit(id: Long) = "server/$id"
    fun learnCard(topic: LearnTopic, entry: Long?) = "learn/${topic.name}?entry=${entry ?: -1}"
}

private data class Tab(val route: String, val label: Int, val selected: ImageVector, val unselected: ImageVector)

private val tabs = listOf(
    Tab(Routes.SEARCH, R.string.nav_search, Icons.Rounded.Search, Icons.Outlined.Search),
    Tab(Routes.RESULTS, R.string.nav_results, Icons.AutoMirrored.Rounded.FormatListBulleted, Icons.AutoMirrored.Outlined.FormatListBulleted),
    Tab(Routes.DOWNLOADS, R.string.nav_downloads, Icons.Rounded.Download, Icons.Outlined.Download),
    Tab(Routes.MORE, R.string.nav_more, Icons.Rounded.MoreHoriz, Icons.Outlined.MoreHoriz),
)

/** Command panel heights on phone (peek 25 %, half 50 %, full 92 %). */
private val panelStops = listOf(0.25f, 0.5f, 0.92f)

@Composable
fun VelaRoot(settings: AppSettings) {
    val ctx = LocalContext.current
    val nav = rememberNavController()
    val entries by ctx.container.commandLog.entries.collectAsStateWithLifecycle()
    val reduceMotion = rememberReduceMotion()
    var panelOpen by rememberSaveable { mutableStateOf(false) }
    val onLearn: (LearnTopic, Long?) -> Unit = { t, id -> nav.navigate(Routes.learnCard(t, id)) }
    val onTryConsole: (String) -> Unit = { text ->
        ctx.container.consolePrefill.value = text
        nav.navigate(Routes.CONSOLE)
    }

    BoxWithConstraints(Modifier.fillMaxSize()) {
        val wide = maxWidth >= 840.dp
        if (wide) {
            // Wide screens: side-by-side panel, collapsible.
            Row(Modifier.fillMaxSize()) {
                Box(Modifier.weight(1f)) { MainScaffold(nav, panelOpen, { panelOpen = !panelOpen }) }
                if (panelOpen) {
                    VerticalDivider(color = MaterialTheme.colorScheme.outline)
                    Surface(color = MaterialTheme.colorScheme.surface, modifier = Modifier.width(400.dp).fillMaxHeight()) {
                        Column {
                            PanelHeader(onClose = { panelOpen = false })
                            CommandPanelContent(entries, settings.detailedExplanations, onLearn, onTryConsole, reduceMotion)
                        }
                    }
                }
            }
        } else {
            MainScaffold(nav, panelOpen, { panelOpen = !panelOpen })
            if (panelOpen) {
                BackHandler { panelOpen = false }
                PhonePanel(
                    maxHeightPx = with(LocalDensity.current) { maxHeight.toPx() },
                    reduceMotion = reduceMotion,
                    onClose = { panelOpen = false },
                ) {
                    CommandPanelContent(entries, settings.detailedExplanations, onLearn, onTryConsole, reduceMotion)
                }
            }
        }
    }
}

@Composable
private fun MainScaffold(nav: NavHostController, panelOpen: Boolean, togglePanel: () -> Unit) {
    val backStack by nav.currentBackStackEntryAsState()
    val current = backStack?.destination?.route
    Scaffold(
        bottomBar = {
            // Explicit tonal container (surfaceContainer token), not the default grey.
            NavigationBar(containerColor = MaterialTheme.colorScheme.surfaceContainer) {
                tabs.forEach { tab ->
                    val selected = current == tab.route
                    NavigationBarItem(
                        selected = selected,
                        onClick = {
                            nav.navigate(tab.route) {
                                popUpTo(Routes.SEARCH) { saveState = true }
                                launchSingleTop = true
                                restoreState = true
                            }
                        },
                        icon = { Icon(if (selected) tab.selected else tab.unselected, contentDescription = null) },
                        // A single line: with large text the label broke mid-word ("Downlo/ads").
                        label = { Text(stringResource(tab.label), maxLines = 1, softWrap = false, overflow = TextOverflow.Ellipsis) },
                    )
                }
            }
        },
        floatingActionButton = {
            // Servers and Sources have their own floating button, the Console has the command field at the bottom:
            // the panel button covered them (verified on emulator). The panel remains reachable from the other tabs.
            if (!panelOpen && current != Routes.SERVERS && current != Routes.SOURCES && current != Routes.CONSOLE) {
                val label = stringResource(R.string.panel_title)
                ExtendedFloatingActionButton(
                    onClick = togglePanel,
                    icon = { Icon(Icons.Rounded.Terminal, contentDescription = null) },
                    text = { Text(label) },
                    // Explicit label: the ExtendedFAB text did not appear in the accessibility tree.
                    modifier = Modifier.semantics { contentDescription = label },
                )
            }
        },
    ) { padding ->
        NavHost(
            // consumeWindowInsets: the status bar is already in the Scaffold padding; without it, TopAppBar and the Search header added it a second time.
            nav, startDestination = Routes.SEARCH, modifier = Modifier.padding(padding).consumeWindowInsets(padding),
            enterTransition = { fadeIn(tween(300, easing = FastOutSlowInEasing)) },
            exitTransition = { fadeOut(tween(300, easing = FastOutSlowInEasing)) },
        ) {
            val toTab: (String) -> Unit = { route ->
                nav.navigate(route) {
                    popUpTo(Routes.SEARCH) { saveState = true }
                    launchSingleTop = true
                    restoreState = true
                }
            }
            composable(Routes.SEARCH) {
                SearchScreen(
                    onAddServer = { nav.navigate(Routes.SERVERS) },
                    onSources = { nav.navigate(Routes.SOURCES) },
                    onResults = { toTab(Routes.RESULTS) },
                    onDownloads = { toTab(Routes.DOWNLOADS) },
                    onDirectory = { nav.navigate(Routes.DIRECTORY) },
                    onSettings = { nav.navigate(Routes.SETTINGS) },
                )
            }
            composable(Routes.DIRECTORY) { DirectoryScreen(onBack = { nav.popBackStack() }) }
            composable(Routes.RESULTS) {
                ResultsScreen(onSearch = { toTab(Routes.SEARCH) }, onDownloads = { toTab(Routes.DOWNLOADS) }, onSettings = { nav.navigate(Routes.SETTINGS) })
            }
            composable(Routes.DOWNLOADS) { DownloadsScreen() }
            composable(Routes.SOURCES) { SourcesScreen(onBack = { nav.popBackStack() }, onAddServer = { nav.navigate(Routes.serverEdit(0)) }) }
            composable(Routes.MORE) { MoreScreen(onNavigate = { nav.navigate(it) }) }
            composable(Routes.SERVERS) {
                ServersScreen(onEdit = { nav.navigate(Routes.serverEdit(it)) }, onBack = { nav.popBackStack() }, onConsole = { nav.navigate(Routes.CONSOLE) })
            }
            composable(Routes.SERVER_EDIT, arguments = listOf(navArgument("id") { type = NavType.LongType })) { e ->
                ServerEditScreen(profileId = e.arguments?.getLong("id") ?: 0L, onDone = { nav.popBackStack() })
            }
            composable(Routes.CONSOLE) { ConsoleScreen(onBack = { nav.popBackStack() }) }
            composable(Routes.SETTINGS) { SettingsScreen(onBack = { nav.popBackStack() }) }
            composable(Routes.LEARN) { LearnListScreen(onOpen = { nav.navigate(Routes.learnCard(it, null)) }, onBack = { nav.popBackStack() }) }
            composable(
                Routes.LEARN_CARD,
                arguments = listOf(
                    navArgument("topic") { type = NavType.StringType },
                    navArgument("entry") { type = NavType.LongType; defaultValue = -1L },
                ),
            ) { e ->
                val topic = LearnTopic.valueOf(e.arguments?.getString("topic") ?: LearnTopic.JOIN.name)
                val entry = e.arguments?.getLong("entry")?.takeIf { it >= 0 }
                LearnCardScreen(topic, entry, onBack = { nav.popBackStack() }, onTryConsole = { text ->
                    nav.context.container.consolePrefill.value = text
                    nav.navigate(Routes.CONSOLE)
                })
            }
        }
    }
}

@Composable
private fun PanelHeader(onClose: () -> Unit, modifier: Modifier = Modifier) {
    // [modifier] applies to the drag handle.
    Column(Modifier.fillMaxWidth()) {
        HorizontalDivider(color = MaterialTheme.colorScheme.outline)
        Box(modifier.fillMaxWidth().height(24.dp), contentAlignment = Alignment.Center) {
            Box(
                Modifier.size(width = 40.dp, height = 4.dp)
                    .background(MaterialTheme.colorScheme.onSurfaceVariant, RoundedCornerShape(2.dp)),
            )
        }
        Row(Modifier.fillMaxWidth().padding(start = 16.dp, end = 4.dp), verticalAlignment = Alignment.CenterVertically) {
            Text(stringResource(R.string.panel_title), style = MaterialTheme.typography.titleMedium, modifier = Modifier.weight(1f))
            IconButton(onClick = onClose) { Icon(Icons.Rounded.Close, contentDescription = stringResource(R.string.panel_close_cd)) }
        }
    }
}

/**
 * Command panel bottom sheet with three heights and a
 * drag handle; the underlying UI keeps working (no modal
 * scrim). 350 ms animation, none if "remove animations" is on.
 */
@Composable
private fun PhonePanel(maxHeightPx: Float, reduceMotion: Boolean, onClose: () -> Unit, content: @Composable () -> Unit) {
    var target by rememberSaveable { mutableFloatStateOf(panelStops[1]) }
    var dragging by remember { mutableStateOf(false) }
    var live by remember { mutableFloatStateOf(target) }
    val animated by animateFloatAsState(
        targetValue = if (dragging) live else target,
        animationSpec = tween(if (reduceMotion || dragging) 0 else 350, easing = FastOutSlowInEasing),
        label = "panel",
    )
    val handleLabel = stringResource(R.string.panel_handle_cd)
    val drag = Modifier.semantics { contentDescription = handleLabel }.draggable(
        orientation = Orientation.Vertical,
        state = rememberDraggableState { delta ->
            live = (live - delta / maxHeightPx).coerceIn(0.1f, panelStops.last())
        },
        onDragStarted = { live = target; dragging = true },
        onDragStopped = {
            dragging = false
            if (live < panelStops.first() - 0.08f) onClose()
            else target = panelStops.minBy { kotlin.math.abs(it - live) }
        },
    )
    Box(Modifier.fillMaxSize(), contentAlignment = Alignment.BottomCenter) {
        Surface(
            color = MaterialTheme.colorScheme.surface,
            shadowElevation = 6.dp,
            shape = RoundedCornerShape(topStart = 20.dp, topEnd = 20.dp),
            modifier = Modifier.fillMaxWidth().fillMaxHeight(animated),
        ) {
            // navigationBarsPadding: the last entry ended up under the system navigation bar (emulator).
            Column(Modifier.navigationBarsPadding()) {
                PanelHeader(onClose = onClose, modifier = drag)
                Spacer(Modifier.height(4.dp))
                content()
            }
        }
    }
}
