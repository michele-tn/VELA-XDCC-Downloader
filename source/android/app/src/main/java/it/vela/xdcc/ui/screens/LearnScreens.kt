package it.vela.xdcc.ui.screens

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.School
import androidx.compose.material.icons.rounded.TaskAlt
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.selection.toggleable
import androidx.compose.material3.Checkbox
import androidx.compose.material3.TextButton
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.semantics.Role
import it.vela.xdcc.irc.VerificationPath
import kotlinx.coroutines.launch
import androidx.compose.material.icons.rounded.Shield
import androidx.compose.material3.Card
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import it.vela.xdcc.R
import it.vela.xdcc.ui.components.velaCardColors
import it.vela.xdcc.container
import it.vela.xdcc.irc.ConnState
import it.vela.xdcc.irc.Direction
import it.vela.xdcc.irc.LearnTopic
import it.vela.xdcc.ui.Texts
import it.vela.xdcc.ui.components.NavRow
import it.vela.xdcc.ui.theme.Monospace
import it.vela.xdcc.ui.theme.VelaShapes

@Composable
fun LearnListScreen(onOpen: (LearnTopic) -> Unit, onBack: () -> Unit) {
    val ctx = LocalContext.current
    val repo = ctx.container.settings
    val settings by repo.settings.collectAsStateWithLifecycle(initialValue = null)
    val scope = rememberCoroutineScope()
    var showPath by rememberSaveable { mutableStateOf(false) }
    Scaffold(topBar = { BackTopBar(stringResource(R.string.learn_title), onBack) }) { pad ->
        LazyColumn(Modifier.padding(pad).fillMaxSize(), contentPadding = PaddingValues(bottom = 96.dp)) {
            settings?.let { st ->
                val done = st.verifiedSteps
                val n = VerificationPath.STEPS.count { it.name in done }
                item { SectionHeader(stringResource(R.string.verify_section)) }
                item {
                    NavRow(Icons.Rounded.TaskAlt, stringResource(R.string.verify_title, n, VerificationPath.STEPS.size), stringResource(R.string.verify_desc)) { showPath = !showPath }
                }
                if (showPath) {
                    items(VerificationPath.STEPS) { t ->
                        val checked = t.name in done
                        VerifyRow(Texts.learn(ctx, t, "title"), Texts.verifyTask(ctx, t), checked) { v ->
                            scope.launch { repo.update { s -> s.copy(verifiedSteps = if (v) s.verifiedSteps + t.name else s.verifiedSteps - t.name) } }
                        }
                    }
                    if (n > 0) {
                        item {
                            TextButton(onClick = { scope.launch { repo.update { it.copy(verifiedSteps = emptySet()) } } }, modifier = Modifier.padding(horizontal = 8.dp).heightIn(min = 48.dp)) {
                                Text(stringResource(R.string.verify_reset))
                            }
                        }
                    }
                }
            }
            item { SectionHeader(stringResource(R.string.learn_main_section)) }
            items(LearnTopic.entries.filter { !it.security }) { t -> TopicRow(t, Icons.Rounded.School, Texts.learn(ctx, t, "title"), Texts.learn(ctx, t, "purpose"), onOpen) }
            item { SectionHeader(stringResource(R.string.learn_security_section)) }
            items(LearnTopic.entries.filter { it.security }) { t -> TopicRow(t, Icons.Rounded.Shield, Texts.learn(ctx, t, "title"), Texts.learn(ctx, t, "purpose"), onOpen) }
        }
    }
}

/** Path step: automatic tick from real traffic or manual; the whole row is the target (≥ 56 dp). */
@Composable
private fun VerifyRow(title: String, task: String, checked: Boolean, onChange: (Boolean) -> Unit) {
    Row(
        Modifier.fillMaxWidth().heightIn(min = 56.dp).toggleable(value = checked, role = Role.Checkbox, onValueChange = onChange).padding(horizontal = 16.dp, vertical = 8.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Checkbox(checked = checked, onCheckedChange = null)
        Column(Modifier.padding(start = 12.dp)) {
            Text(title, style = MaterialTheme.typography.bodyLarge)
            Text(task, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
    }
}

@Composable
private fun SectionHeader(text: String) {
    Text(
        text, style = MaterialTheme.typography.titleSmall, color = MaterialTheme.colorScheme.primary,
        modifier = Modifier.padding(start = 16.dp, top = 16.dp, bottom = 4.dp).semantics { heading() },
    )
}

@Composable
private fun TopicRow(t: LearnTopic, icon: androidx.compose.ui.graphics.vector.ImageVector, title: String, purpose: String, onOpen: (LearnTopic) -> Unit) {
    NavRow(icon, title, purpose) { onOpen(t) }
}

/**
 * Learning card: what it is for, syntax, example — taken
 * from the real session when available, otherwise commented —,
 * variants, replies, errors, equivalent in classic clients.
 */
@Composable
fun LearnCardScreen(topic: LearnTopic, entryId: Long?, onBack: () -> Unit, onTryConsole: (String) -> Unit) {
    val ctx = LocalContext.current
    val c = ctx.container
    val examples by c.commandLog.examples.collectAsStateWithLifecycle()
    val conns by c.connections.connections.collectAsStateWithLifecycle()
    val real = entryId?.let { c.commandLog.find(it) } ?: examples[topic]
    val connected = conns.values.any { it.state == ConnState.CONNECTED }
    Scaffold(topBar = { BackTopBar(Texts.learn(ctx, topic, "title"), onBack) }) { pad ->
        Column(
            Modifier.padding(pad).fillMaxSize().verticalScroll(rememberScrollState()).padding(start = 16.dp, top = 16.dp, end = 16.dp, bottom = 96.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            Section(stringResource(R.string.learn_s_purpose), Texts.learn(ctx, topic, "purpose"))
            Section(stringResource(R.string.learn_s_syntax), Texts.learn(ctx, topic, "syntax"), mono = true)
            if (real != null) {
                Section(stringResource(R.string.learn_s_example), real.wireText + "\n" + Texts.explanation(ctx, real.explanation), mono = true)
                if (real.direction == Direction.OUT && !real.wireText.contains("****")) {
                    OutlinedButton(onClick = { onTryConsole(real.wireText) }, enabled = connected, modifier = Modifier.heightIn(min = 48.dp)) {
                        Text(stringResource(R.string.learn_try_console))
                    }
                    if (!connected) Text(stringResource(R.string.learn_try_needs_server), style = MaterialTheme.typography.bodySmall)
                }
            } else {
                Section(stringResource(R.string.learn_s_example_default), Texts.learn(ctx, topic, "example"), mono = true)
            }
            Section(stringResource(R.string.learn_s_variants), Texts.learn(ctx, topic, "variants"))
            Section(stringResource(R.string.learn_s_replies), Texts.learn(ctx, topic, "replies"))
            Section(stringResource(R.string.learn_s_errors), Texts.learn(ctx, topic, "errors"))
            Section(stringResource(R.string.learn_s_classic), Texts.learn(ctx, topic, "classic"), mono = true)
        }
    }
}

@Composable
private fun Section(title: String, body: String, mono: Boolean = false) {
    Card(shape = VelaShapes.card, colors = velaCardColors(), modifier = Modifier.fillMaxWidth()) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Text(title, style = MaterialTheme.typography.titleSmall, color = MaterialTheme.colorScheme.primary, modifier = Modifier.semantics { heading() })
            Text(body, style = if (mono) MaterialTheme.typography.bodyMedium.merge(Monospace) else MaterialTheme.typography.bodyMedium)
        }
    }
}
