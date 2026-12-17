package it.vela.xdcc.ui.screens

import android.Manifest
import android.content.pm.PackageManager
import android.os.Build
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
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
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.text.input.TextFieldState
import androidx.compose.foundation.text.input.rememberTextFieldState
import androidx.compose.foundation.text.input.setTextAndPlaceCursorAtEnd
import androidx.compose.material3.OutlinedSecureTextField
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.Delete
import androidx.compose.material.icons.rounded.Dns
import androidx.compose.material.icons.rounded.Edit
import androidx.compose.material.icons.rounded.ExpandLess
import androidx.compose.material.icons.rounded.ExpandMore
import androidx.compose.material.icons.rounded.Lock
import androidx.compose.material.icons.rounded.LockOpen
import androidx.compose.material.icons.rounded.Terminal
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import android.widget.Toast
import it.vela.xdcc.download.LocalNetworkAccess
import androidx.compose.material3.ExtendedFloatingActionButton
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.SnackbarResult
import androidx.compose.material3.Switch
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
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import it.vela.xdcc.R
import it.vela.xdcc.ui.components.velaCardColors
import it.vela.xdcc.container
import it.vela.xdcc.data.FieldError
import it.vela.xdcc.data.ProfileSecrets
import it.vela.xdcc.data.ServerProfile
import it.vela.xdcc.data.ServerProfileValidator
import it.vela.xdcc.irc.ConnState
import it.vela.xdcc.ui.Texts
import it.vela.xdcc.ui.components.EmptyState
import it.vela.xdcc.ui.components.StatusDot
import it.vela.xdcc.ui.components.connStateColor
import it.vela.xdcc.ui.theme.LocalVelaColors
import it.vela.xdcc.ui.theme.VelaShapes
import kotlinx.coroutines.launch

@Composable
fun ServersScreen(onEdit: (Long) -> Unit, onBack: () -> Unit, onConsole: () -> Unit) {
    val ctx = LocalContext.current
    val c = ctx.container
    val profiles by c.servers.observeProfiles().collectAsStateWithLifecycle(initialValue = emptyList())
    val conns by c.connections.connections.collectAsStateWithLifecycle()
    val scope = rememberCoroutineScope()
    var askNotif by remember { mutableStateOf<ServerProfile?>(null) }
    val notifLauncher = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { }
    var askLocal by remember { mutableStateOf<ServerProfile?>(null) }
    var pendingLocal by remember { mutableStateOf<ServerProfile?>(null) }

    fun doConnect(p: ServerProfile) = scope.launch { c.servers.get(p.id)?.let { c.connections.connect(it) } }
    val localLauncher = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { ok ->
        pendingLocal?.let { p ->
            pendingLocal = null
            if (!ok) Toast.makeText(ctx, R.string.local_network_denied, Toast.LENGTH_LONG).show()
            doConnect(p)
        }
    }

    // Server on a local network on Android 17+: first the explanation, then the system permission.
    fun connect(p: ServerProfile) = scope.launch {
        if (!LocalNetworkAccess.granted(ctx) && LocalNetworkAccess.isLocalHost(p.host)) askLocal = p else doConnect(p)
    }

    Scaffold(
        topBar = { BackTopBar(stringResource(R.string.servers_title), onBack) },
        floatingActionButton = {
            val label = stringResource(R.string.action_add_server)
            ExtendedFloatingActionButton(
                onClick = { onEdit(0) },
                icon = { Icon(Icons.Rounded.Add, contentDescription = null) },
                text = { Text(label) },
                modifier = Modifier.semantics { contentDescription = label },
            )
        },
    ) { pad ->
        if (profiles.isEmpty()) {
            Column(Modifier.padding(pad).fillMaxSize(), verticalArrangement = Arrangement.Center) {
                EmptyState(Icons.Rounded.Dns, stringResource(R.string.servers_empty_title), stringResource(R.string.servers_empty_body))
            }
        } else {
            LazyColumn(
                Modifier.padding(pad).fillMaxSize(),
                contentPadding = androidx.compose.foundation.layout.PaddingValues(16.dp),
                verticalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                items(profiles, key = { it.id }) { p ->
                    val info = conns[p.id]
                    val state = info?.state ?: ConnState.DISCONNECTED
                    Card(shape = VelaShapes.card, colors = velaCardColors()) {
                        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                            Row(verticalAlignment = Alignment.CenterVertically) {
                                Icon(if (p.tls) Icons.Rounded.Lock else Icons.Rounded.LockOpen, contentDescription = null, tint = MaterialTheme.colorScheme.primary)
                                Spacer(Modifier.width(8.dp))
                                Column(Modifier.weight(1f)) {
                                    Text(p.name, style = MaterialTheme.typography.titleMedium)
                                    Text("${p.host}:${p.port}", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                }
                            }
                            Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.semantics { liveRegion = LiveRegionMode.Polite }) {
                                StatusDot(connStateColor(state))
                                Spacer(Modifier.width(8.dp))
                                Text(
                                    Texts.connState(ctx, state) + (info?.nick?.let { " · $it" } ?: ""),
                                    style = MaterialTheme.typography.bodyMedium,
                                )
                            }
                            info?.lastError?.takeIf { state == ConnState.FAILED_FINAL || state == ConnState.RECONNECT_WAIT }?.let { code ->
                                val t = Texts.error(ctx, code)
                                Text(t.what, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.error)
                                Text("${t.cause} ${t.action}", style = MaterialTheme.typography.bodySmall)
                                Text(stringResource(R.string.err_code_label, t.code), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                            }
                            // FlowRow: with "Disconnect" (wider) the last action wrapped letter by letter (emulator).
                            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                                val active = state != ConnState.DISCONNECTED && state != ConnState.FAILED_FINAL
                                if (active) {
                                    OutlinedButton(onClick = { scope.launch { c.connections.disconnect(p.id) } }, modifier = Modifier.heightIn(min = 48.dp)) {
                                        Text(stringResource(R.string.action_disconnect))
                                    }
                                } else {
                                    Button(onClick = {
                                        val needsAsk = Build.VERSION.SDK_INT >= 33 &&
                                            ContextCompat.checkSelfPermission(ctx, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
                                        if (needsAsk) askNotif = p else connect(p)
                                    }, modifier = Modifier.heightIn(min = 48.dp)) { Text(stringResource(R.string.action_connect)) }
                                }
                                TextButton(onClick = onConsole, modifier = Modifier.heightIn(min = 48.dp)) {
                                    Icon(Icons.Rounded.Terminal, contentDescription = null)
                                    Spacer(Modifier.width(4.dp))
                                    Text(stringResource(R.string.more_console))
                                }
                                TextButton(onClick = { onEdit(p.id) }, modifier = Modifier.heightIn(min = 48.dp)) {
                                    Icon(Icons.Rounded.Edit, contentDescription = null)
                                    Spacer(Modifier.width(4.dp))
                                    Text(stringResource(R.string.action_edit))
                                }
                            }
                        }
                    }
                }
            }
        }
    }
    askLocal?.let { p ->
        AlertDialog(
            onDismissRequest = { askLocal = null },
            title = { Text(stringResource(R.string.local_network_title)) },
            text = { Text(stringResource(R.string.local_network_body, p.host)) },
            confirmButton = {
                TextButton(onClick = {
                    askLocal = null
                    pendingLocal = p
                    localLauncher.launch(LocalNetworkAccess.PERMISSION)
                }) { Text(stringResource(R.string.notif_permission_allow)) }
            },
            dismissButton = { TextButton(onClick = { askLocal = null; doConnect(p) }) { Text(stringResource(R.string.notif_permission_later)) } },
        )
    }
    askNotif?.let { p ->
        // Explanation before the system request.
        AlertDialog(
            onDismissRequest = { askNotif = null; connect(p) },
            title = { Text(stringResource(R.string.notif_permission_title)) },
            text = { Text(stringResource(R.string.notif_permission_body)) },
            confirmButton = {
                TextButton(onClick = {
                    askNotif = null
                    if (Build.VERSION.SDK_INT >= 33) notifLauncher.launch(Manifest.permission.POST_NOTIFICATIONS)
                    connect(p)
                }) { Text(stringResource(R.string.notif_permission_allow)) }
            },
            dismissButton = { TextButton(onClick = { askNotif = null; connect(p) }) { Text(stringResource(R.string.notif_permission_later)) } },
        )
    }
}

/** Profile form with inline validation (Nielsen 5) and advanced options in progressive disclosure (Hick). */
@Composable
fun ServerEditScreen(profileId: Long, onDone: () -> Unit) {
    val ctx = LocalContext.current
    val c = ctx.container
    val scope = rememberCoroutineScope()
    var loaded by rememberSaveable { mutableStateOf(profileId == 0L) }
    var name by rememberSaveable { mutableStateOf("") }
    var host by rememberSaveable { mutableStateOf("") }
    var port by rememberSaveable { mutableStateOf("6697") }
    var tls by rememberSaveable { mutableStateOf(true) }
    var nick by rememberSaveable { mutableStateOf("") }
    var altNick by rememberSaveable { mutableStateOf("") }
    var username by rememberSaveable { mutableStateOf("vela") }
    var realname by rememberSaveable { mutableStateOf("VELA") }
    var autoJoin by rememberSaveable { mutableStateOf("") }
    var advanced by rememberSaveable { mutableStateOf(false) }
    val serverPassword = rememberTextFieldState()
    var saslAccount by rememberSaveable { mutableStateOf("") }
    val saslPassword = rememberTextFieldState()
    var perform by rememberSaveable { mutableStateOf("") }
    var channelKeys by remember { mutableStateOf<Map<String, String>>(emptyMap()) }
    var touched by rememberSaveable { mutableStateOf(false) }
    var confirmDelete by remember { mutableStateOf(false) }
    val snackbar = remember { SnackbarHostState() }

    LaunchedEffect(profileId) {
        if (profileId != 0L && !loaded) {
            c.servers.get(profileId)?.let { p ->
                name = p.name; host = p.host; port = p.port.toString(); tls = p.tls
                nick = p.nick.orEmpty(); altNick = p.altNick.orEmpty(); username = p.username; realname = p.realname
                autoJoin = p.autoJoin.joinToString("\n"); saslAccount = p.saslAccount.orEmpty()
                serverPassword.setTextAndPlaceCursorAtEnd(p.secrets.serverPassword.orEmpty()); saslPassword.setTextAndPlaceCursorAtEnd(p.secrets.saslPassword.orEmpty())
                perform = p.secrets.performCommands.joinToString("\n"); channelKeys = p.secrets.channelKeys
                advanced = serverPassword.text.isNotEmpty() || saslAccount.isNotEmpty() || perform.isNotEmpty()
            }
            loaded = true
        }
    }

    fun model() = ServerProfile(
        id = profileId, name = name, host = host.trim(), port = port.toIntOrNull() ?: -1, tls = tls,
        nick = nick.trim().ifEmpty { null }, altNick = altNick.trim().ifEmpty { null },
        username = username, realname = realname, saslAccount = saslAccount.trim().ifEmpty { null },
        autoJoin = autoJoin.lines().map { it.trim() }.filter { it.isNotEmpty() },
        secrets = ProfileSecrets(
            serverPassword = serverPassword.text.toString().ifEmpty { null }, saslPassword = saslPassword.text.toString().ifEmpty { null },
            performCommands = perform.lines().map { it.trim() }.filter { it.isNotEmpty() },
            channelKeys = channelKeys,
        ),
    )
    val errors: List<FieldError> = if (touched) ServerProfileValidator.validate(model()) else emptyList()
    // Validator messages (data) resolved with explicit R references, not by name.
    val messages = mapOf(
        "error_field_required" to stringResource(R.string.error_field_required),
        "error_host_invalid" to stringResource(R.string.error_host_invalid),
        "error_port_invalid" to stringResource(R.string.error_port_invalid),
        "error_nick_invalid" to stringResource(R.string.error_nick_invalid),
        "error_username_invalid" to stringResource(R.string.error_username_invalid),
        "error_channel_invalid" to stringResource(R.string.error_channel_invalid),
    )
    fun err(field: String): String? = errors.firstOrNull { it.field == field }?.let { e -> messages[e.messageId] ?: e.messageId }

    Scaffold(
        topBar = {
            BackTopBar(stringResource(if (profileId == 0L) R.string.server_new_title else R.string.server_edit_title), onDone) {
                if (profileId != 0L) {
                    androidx.compose.material3.IconButton(onClick = { confirmDelete = true }) {
                        Icon(Icons.Rounded.Delete, contentDescription = stringResource(R.string.action_delete))
                    }
                }
            }
        },
        snackbarHost = { SnackbarHost(snackbar) },
    ) { pad ->
        Column(
            Modifier.padding(pad).fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            Field(name, { name = it; touched = true }, R.string.field_label_name, err("name"))
            Field(host, { host = it; touched = true }, R.string.field_label_host, err("host"), keyboard = KeyboardType.Uri)
            Field(port, { port = it.filter(Char::isDigit).take(5); touched = true }, R.string.field_label_port, err("port"), keyboard = KeyboardType.Number)
            Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.fillMaxWidth().heightIn(min = 56.dp)) {
                Column(Modifier.weight(1f)) {
                    Text(stringResource(R.string.field_label_tls), style = MaterialTheme.typography.bodyLarge)
                    Text(
                        stringResource(if (tls) R.string.field_label_tls_desc else R.string.field_label_tls_off_warning),
                        style = MaterialTheme.typography.bodySmall,
                        color = if (tls) MaterialTheme.colorScheme.onSurfaceVariant else LocalVelaColors.current.warning,
                    )
                }
                Switch(checked = tls, onCheckedChange = {
                    tls = it
                    if (it && port == "6667") port = "6697" else if (!it && port == "6697") port = "6667"
                })
            }
            Field(nick, { nick = it; touched = true }, R.string.field_label_nick, err("nick"))
            Field(altNick, { altNick = it; touched = true }, R.string.field_label_alt_nick, err("altNick"))
            Field(autoJoin, { autoJoin = it; touched = true }, R.string.field_label_autojoin, err("autoJoin"), singleLine = false)

            TextButton(onClick = { advanced = !advanced }, modifier = Modifier.heightIn(min = 48.dp)) {
                Icon(if (advanced) Icons.Rounded.ExpandLess else Icons.Rounded.ExpandMore, contentDescription = null)
                Spacer(Modifier.width(4.dp))
                Text(stringResource(R.string.section_advanced))
            }
            if (advanced) {
                Field(username, { username = it; touched = true }, R.string.field_label_username, err("username"))
                Field(realname, { realname = it; touched = true }, R.string.field_label_realname, err("realname"))
                SecretField(serverPassword, R.string.field_label_server_password)
                Field(saslAccount, { saslAccount = it }, R.string.field_label_sasl_account, null)
                SecretField(saslPassword, R.string.field_label_sasl_password)
                Field(perform, { perform = it }, R.string.field_label_perform, null, singleLine = false)
                Text(stringResource(R.string.field_label_secrets_note), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            Button(
                onClick = {
                    touched = true
                    val m = model()
                    if (ServerProfileValidator.validate(m).isEmpty()) scope.launch { c.servers.save(m); onDone() }
                },
                shape = VelaShapes.button,
                modifier = Modifier.fillMaxWidth().heightIn(min = 56.dp),
            ) { Text(stringResource(R.string.action_save)) }
        }
    }
    if (confirmDelete) {
        AlertDialog(
            onDismissRequest = { confirmDelete = false },
            title = { Text(stringResource(R.string.server_delete_confirm_title)) },
            text = { Text(stringResource(R.string.server_delete_confirm_body)) },
            confirmButton = {
                TextButton(onClick = {
                    confirmDelete = false
                    scope.launch {
                        c.connections.disconnect(profileId)
                        c.servers.delete(profileId)
                        onDone()
                    }
                }) { Text(stringResource(R.string.action_delete)) }
            },
            dismissButton = { TextButton(onClick = { confirmDelete = false }) { Text(stringResource(R.string.action_cancel)) } },
        )
    }
}

@Composable
private fun Field(
    value: String,
    onChange: (String) -> Unit,
    label: Int,
    error: String?,
    keyboard: KeyboardType = KeyboardType.Text,
    singleLine: Boolean = true,
) {
    OutlinedTextField(
        value = value,
        onValueChange = onChange,
        label = { Text(stringResource(label)) },
        isError = error != null,
        supportingText = error?.let { { Text(it) } },
        singleLine = singleLine,
        minLines = if (singleLine) 1 else 2,
        keyboardOptions = KeyboardOptions(keyboardType = keyboard),
        shape = VelaShapes.field,
        modifier = Modifier.fillMaxWidth(),
    )
}

/** Password field: text never shown in clear, no keyboard suggestions. */
@Composable
private fun SecretField(state: TextFieldState, label: Int) {
    OutlinedSecureTextField(
        state = state,
        label = { Text(stringResource(label)) },
        shape = VelaShapes.field,
        modifier = Modifier.fillMaxWidth(),
    )
}
