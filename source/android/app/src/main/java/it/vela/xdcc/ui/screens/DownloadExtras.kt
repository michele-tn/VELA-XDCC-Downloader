package it.vela.xdcc.ui.screens

import android.content.ActivityNotFoundException
import android.content.ClipData
import android.content.Context
import android.content.Intent
import android.provider.DocumentsContract
import android.provider.MediaStore
import android.widget.Toast
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.ClipEntry
import androidx.compose.ui.platform.LocalClipboard
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.dp
import androidx.core.net.toUri
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import it.vela.xdcc.R
import it.vela.xdcc.container
import it.vela.xdcc.dcc.ContentSafety
import it.vela.xdcc.download.AndroidPartStorage
import it.vela.xdcc.download.DownloadRecord
import it.vela.xdcc.download.DownloadRequest
import it.vela.xdcc.irc.Xdcc
import it.vela.xdcc.ui.theme.Monospace
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.IOException

/** Readable path of the published file (for "Copy path"); null if unknown. */
fun publishedPath(r: DownloadRecord): String? {
    val ref = r.resultRef ?: return null
    val name = r.fileName ?: return null
    val uri = ref.toUri()
    if (uri.authority == MediaStore.AUTHORITY) return "Download/${AndroidPartStorage.SUBDIR}/$name"
    // Typical SAF document ID "primary:Download/VELA/x.mkv": already readable; otherwise just the name.
    val docId = try {
        DocumentsContract.getDocumentId(uri)
    } catch (e: IllegalArgumentException) {
        null
    }
    return docId?.substringAfter(':')?.takeIf { it.isNotEmpty() } ?: name
}

/** "Open": only on explicit action, with the app chosen by the user; never automatic execution. */
fun openPublished(ctx: Context, r: DownloadRecord) {
    val uri = r.resultRef?.toUri() ?: return
    val type = ctx.contentResolver.getType(uri) ?: "application/octet-stream"
    val intent = Intent(Intent.ACTION_VIEW).setDataAndType(uri, type).addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
    try {
        ctx.startActivity(Intent.createChooser(intent, ctx.getString(R.string.action_open_file)))
    } catch (e: ActivityNotFoundException) {
        Toast.makeText(ctx, R.string.open_no_app, Toast.LENGTH_SHORT).show()
    }
}

fun sharePublished(ctx: Context, r: DownloadRecord) {
    val uri = r.resultRef?.toUri() ?: return
    val send = Intent(Intent.ACTION_SEND)
        .setType(ctx.contentResolver.getType(uri) ?: "application/octet-stream")
        .putExtra(Intent.EXTRA_STREAM, uri)
        .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
    send.clipData = ClipData.newRawUri(r.fileName, uri)
    try {
        ctx.startActivity(Intent.createChooser(send, ctx.getString(R.string.action_share)))
    } catch (e: ActivityNotFoundException) {
        Toast.makeText(ctx, R.string.open_no_app, Toast.LENGTH_SHORT).show()
    }
}

/**
 * Warning before opening executables, scripts, packages or documents with
 * macros: real name with the extension highlighted, double extension
 * flagged. For other files "Open" proceeds directly.
 */
@Composable
fun RiskyOpenDialog(r: DownloadRecord, onDismiss: () -> Unit) {
    val ctx = LocalContext.current
    val name = r.fileName.orEmpty()
    val a = ContentSafety.assess(name)
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(R.string.risky_title)) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(
                    buildAnnotatedString {
                        append(name.dropLast(a.extension.length))
                        withStyle(SpanStyle(fontWeight = FontWeight.Bold, color = MaterialTheme.colorScheme.error)) { append(a.extension.uppercase()) }
                    },
                    style = MaterialTheme.typography.titleSmall.merge(Monospace),
                )
                Text(stringResource(R.string.risky_body, a.extension.uppercase()))
                if (a.disguised) Text(stringResource(R.string.risky_disguised), color = MaterialTheme.colorScheme.error)
            }
        },
        confirmButton = { TextButton(onClick = { onDismiss(); openPublished(ctx, r) }) { Text(stringResource(R.string.risky_open_anyway)) } },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(R.string.action_cancel)) } },
    )
}

/** SHA-256 computed on request by reading the published file. */
@Composable
fun Sha256Dialog(r: DownloadRecord, onDismiss: () -> Unit) {
    val ctx = LocalContext.current
    val clipboard = LocalClipboard.current
    val scope = rememberCoroutineScope()
    var done by remember { mutableLongStateOf(0L) }
    var hash by remember { mutableStateOf<String?>(null) }
    var failed by remember { mutableStateOf(false) }
    LaunchedEffect(r.id) {
        val uri = r.resultRef?.toUri()
        hash = withContext(Dispatchers.IO) {
            try {
                uri?.let { u -> ctx.contentResolver.openInputStream(u)?.use { ContentSafety.sha256(it) { n -> done = n } } }
            } catch (e: IOException) {
                null
            } catch (e: SecurityException) {
                null // folder permission revoked
            }
        }
        failed = hash == null
    }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(R.string.sha_title)) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(r.fileName.orEmpty(), style = MaterialTheme.typography.bodySmall)
                val h = hash
                when {
                    h != null -> Text(h, style = MaterialTheme.typography.bodyMedium.merge(Monospace))
                    failed -> Text(stringResource(R.string.sha_failed), color = MaterialTheme.colorScheme.error)
                    else -> {
                        val size = r.size
                        if (size != null && size > 0) LinearProgressIndicator(progress = { (done.toFloat() / size).coerceIn(0f, 1f) }, modifier = Modifier.fillMaxWidth())
                        else LinearProgressIndicator(modifier = Modifier.fillMaxWidth())
                        Text(stringResource(R.string.sha_computing), style = MaterialTheme.typography.bodySmall)
                    }
                }
            }
        },
        confirmButton = {
            val h = hash
            if (h != null) TextButton(onClick = { scope.launch { clipboard.setClipEntry(ClipEntry(ClipData.newPlainText("sha256", h))) } }) { Text(stringResource(R.string.action_copy)) }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(R.string.action_close)) } },
    )
}

/**
 * Manual add (form + paste command, also from Downloads).
 * The pasted command fills in bot and pack; nothing is sent until
 * the user presses "Download".
 */
@Composable
fun ManualAddDialog(onDismiss: () -> Unit, onAdded: () -> Unit) {
    val c = LocalContext.current.container
    val profiles by c.servers.observeProfiles().collectAsStateWithLifecycle(initialValue = emptyList())
    val scope = rememberCoroutineScope()
    var paste by remember { mutableStateOf("") }
    var bot by remember { mutableStateOf("") }
    var packs by remember { mutableStateOf("") }
    var channel by remember { mutableStateOf("") }
    var profile by remember(profiles) { mutableStateOf(profiles.singleOrNull()?.let { it.id to it.name }) }
    var menu by remember { mutableStateOf(false) }
    val packList = Xdcc.parseRange(packs)
    val botOk = Xdcc.parse("$bot xdcc send 1") != null
    val chanOk = channel.isEmpty() || (channel.length in 2..50 && channel[0] in "#&" && channel.none { it == ' ' || it == ',' || it == '\u0007' })
    val valid = profile != null && botOk && packList != null && chanOk
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(R.string.manual_title)) },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedTextField(
                    paste,
                    { v ->
                        paste = v
                        Xdcc.parse(v)?.let { cmd -> bot = cmd.bot; packs = cmd.packs.joinToString(",") }
                    },
                    label = { Text(stringResource(R.string.manual_paste)) },
                    supportingText = { Text(stringResource(R.string.manual_paste_hint)) },
                    singleLine = true, modifier = Modifier.fillMaxWidth(),
                )
                if (profiles.isEmpty()) {
                    Text(stringResource(R.string.pasted_no_server), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error)
                } else {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        OutlinedButton(onClick = { menu = true }, modifier = Modifier.heightIn(min = 48.dp)) { Text(profile?.second ?: stringResource(R.string.pasted_choose_server)) }
                        DropdownMenu(expanded = menu, onDismissRequest = { menu = false }) {
                            profiles.forEach { p -> DropdownMenuItem(text = { Text(p.name) }, onClick = { profile = p.id to p.name; menu = false }) }
                        }
                    }
                }
                OutlinedTextField(channel, { channel = it.trim() }, label = { Text(stringResource(R.string.manual_channel)) }, isError = !chanOk, singleLine = true, modifier = Modifier.fillMaxWidth())
                OutlinedTextField(bot, { bot = it.trim() }, label = { Text(stringResource(R.string.manual_bot)) }, isError = bot.isNotEmpty() && !botOk, singleLine = true, modifier = Modifier.fillMaxWidth())
                OutlinedTextField(
                    packs, { packs = it.trim() }, label = { Text(stringResource(R.string.manual_packs)) },
                    supportingText = { Text(stringResource(R.string.manual_packs_hint, Xdcc.MAX_PACKS)) },
                    isError = packs.isNotEmpty() && packList == null, singleLine = true,
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Ascii), modifier = Modifier.fillMaxWidth(),
                )
            }
        },
        confirmButton = {
            TextButton(enabled = valid, onClick = {
                val p = profile ?: return@TextButton
                val list = packList ?: return@TextButton
                scope.launch {
                    for (n in list) c.downloads.enqueue(DownloadRequest(p.first.toString(), p.second, channel.ifEmpty { null }, bot, n, null, null))
                    onAdded()
                }
            }) { Text(stringResource(R.string.action_download)) }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(R.string.action_cancel)) } },
    )
}

