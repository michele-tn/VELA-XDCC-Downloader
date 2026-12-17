package it.vela.xdcc.diagnostics

import android.content.Context
import android.net.Uri
import android.os.Build
import it.vela.xdcc.BuildConfig
import it.vela.xdcc.connection.PanelEntry
import it.vela.xdcc.data.DownloadLogEntity
import it.vela.xdcc.download.DownloadRecord
import it.vela.xdcc.irc.Direction
import it.vela.xdcc.irc.LogMasker
import java.io.IOException
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/**
 * Manual log export: only on user action,
 * to the file the user chooses with the system picker.
 * Contains the panel traffic (last in-memory entries) and the
 * download transitions, with nicks, channels, file names, hosts, IPs and
 * credentials masked by [LogMasker]. Nothing is sent over the network.
 */
object LogExporter {
    fun build(entries: List<PanelEntry>, downloads: Collection<DownloadRecord>, transitions: List<DownloadLogEntity>, nowMs: Long): String {
        val m = LogMasker()
        downloads.forEach { r ->
            m.knownNick(r.request.bot)
            r.fileName?.let(m::knownFile)
            r.request.listedName?.let(m::knownFile)
            m.knownServer(r.request.serverName)
        }
        entries.forEach { m.knownServer(it.serverName); m.learn(it.wireText) }
        val fmt = SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.ROOT)
        val sb = StringBuilder()
        sb.append("VELA ").append(BuildConfig.VERSION_NAME).append(" · Android ").append(Build.VERSION.SDK_INT)
            .append(" · ").append(fmt.format(Date(nowMs))).append('\n')
        sb.append("# Masked data: nicks, channels, file names, hosts, IPs and credentials are replaced by placeholders.\n\n")
        sb.append("## Command panel (").append(entries.size).append(")\n")
        for (e in entries) {
            sb.append(fmt.format(Date(e.atMs))).append(' ')
                .append(m.mask(e.serverName)).append(' ')
                .append(if (e.direction == Direction.OUT) ">> " else "<< ")
                .append(m.mask(e.wireText))
                .append(e.origin?.let { "  [$it]" } ?: "")
                .append('\n')
        }
        sb.append("\n## Download (").append(downloads.size).append(")\n")
        val byId = transitions.groupBy { it.downloadId }
        for (r in downloads.sortedBy { it.createdAt }) {
            sb.append("#").append(r.id).append(' ').append(m.mask(r.fileName ?: r.request.listedName ?: "?"))
                .append(" · ").append(r.state.name).append(" · offset ").append(r.offset)
                .append(r.size?.let { "/$it" } ?: "").append(r.errorCode?.let { " · $it" } ?: "").append('\n')
            for (t in byId[r.id].orEmpty()) {
                sb.append("   ").append(fmt.format(Date(t.atMs))).append(' ').append(t.fromState).append(" —").append(t.event)
                    .append("→ ").append(t.toState ?: "·").append(t.note?.let { "  " + m.mask(it) } ?: "").append('\n')
            }
        }
        return sb.toString()
    }

    /** Writes [text] to the URI chosen by the user; false if the write fails. */
    fun write(ctx: Context, uri: Uri, text: String): Boolean = try {
        ctx.contentResolver.openOutputStream(uri, "w")?.use { it.write(text.toByteArray(Charsets.UTF_8)) } != null
    } catch (e: IOException) {
        false
    } catch (e: SecurityException) {
        false
    }
}
