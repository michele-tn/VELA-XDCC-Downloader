package it.vela.xdcc.service

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import androidx.core.app.NotificationCompat
import androidx.lifecycle.LifecycleService
import androidx.lifecycle.lifecycleScope
import it.vela.xdcc.MainActivity
import it.vela.xdcc.R
import it.vela.xdcc.container
import it.vela.xdcc.dcc.DownloadState
import it.vela.xdcc.download.DownloadProgress
import it.vela.xdcc.download.DownloadRecord
import it.vela.xdcc.irc.ConnState
import it.vela.xdcc.irc.SizeFormat
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.launch

/**
 * Foreground service (dataSync type) active only while there are
 * IRC connections or downloads in progress. The persistent
 * notification shows the current file, percentage, speed and the
 * Pause/Resume/Cancel actions; at the end of a download or on a final error
 * a separate notification is posted. On Android 15+ the dataSync type has a
 * time limit: in [onTimeout] connections and transfers are
 * closed cleanly (DECISIONS D-012).
 */
class ConnectionService : LifecycleService() {
    private val notified = HashMap<Long, DownloadState>()

    override fun onCreate() {
        super.onCreate()
        ensureChannels()
        startForeground(NOTIFICATION_ID, buildNotification(0, null, null), ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC)
        val c = container
        lifecycleScope.launch {
            combine(c.connections.connections, c.downloads.records, c.downloads.progress) { conns, recs, prog -> Triple(conns, recs, prog) }
                .collect { (conns, recs, prog) ->
                    val activeConns = conns.values.count { it.state != ConnState.DISCONNECTED && it.state != ConnState.FAILED_FINAL }
                    val busy = recs.values.filter { it.state in BUSY }
                    notifyFinished(recs.values)
                    if (activeConns == 0 && busy.isEmpty()) {
                        stopForeground(STOP_FOREGROUND_REMOVE)
                        stopSelf()
                    } else {
                        val current = busy.firstOrNull { it.state == DownloadState.TRANSFERRING } ?: recs.values.firstOrNull { it.state == DownloadState.PAUSED_USER }
                        getSystemService(NotificationManager::class.java).notify(NOTIFICATION_ID, buildNotification(activeConns, current, current?.let { prog[it.id] }))
                    }
                }
        }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        super.onStartCommand(intent, flags, startId)
        val id = intent?.getLongExtra(EXTRA_ID, -1L) ?: -1L
        if (id >= 0) {
            val engine = container.downloads
            lifecycleScope.launch {
                when (intent?.action) {
                    ACTION_PAUSE -> engine.pause(id)
                    ACTION_RESUME -> engine.resume(id)
                    // From the notification the partial file is kept: deletion is chosen in the app.
                    ACTION_CANCEL -> engine.cancel(id, deletePart = false)
                }
            }
        }
        return START_NOT_STICKY
    }

    override fun onTimeout(startId: Int, fgsType: Int) {
        val c = container
        c.scope.launch {
            c.downloads.records.value.values.filter { it.state == DownloadState.TRANSFERRING }.forEach { c.downloads.pause(it.id) }
            c.connections.disconnectAll()
        }
        stopForeground(STOP_FOREGROUND_REMOVE)
        stopSelf()
    }

    private fun ensureChannels() {
        val nm = getSystemService(NotificationManager::class.java)
        nm.createNotificationChannel(
            NotificationChannel(CHANNEL_ID, getString(R.string.notif_channel_name), NotificationManager.IMPORTANCE_LOW).apply {
                description = getString(R.string.notif_channel_desc)
            },
        )
        nm.createNotificationChannel(
            NotificationChannel(EVENTS_CHANNEL_ID, getString(R.string.notif_events_name), NotificationManager.IMPORTANCE_DEFAULT).apply {
                description = getString(R.string.notif_events_desc)
            },
        )
    }

    /** One notification for each download that becomes completed or permanently failed while the service is active. */
    private fun notifyFinished(all: Collection<DownloadRecord>) {
        val nm = getSystemService(NotificationManager::class.java)
        for (r in all) {
            val before = notified.put(r.id, r.state)
            if (before == null || before == r.state) continue
            val text = when (r.state) {
                DownloadState.COMPLETED -> getString(R.string.notif_done, displayName(r))
                DownloadState.FAILED_FINAL -> getString(R.string.notif_failed, displayName(r), r.errorCode ?: "")
                else -> continue
            }
            nm.notify(
                EVENT_BASE + (r.id % 100_000).toInt(),
                NotificationCompat.Builder(this, EVENTS_CHANNEL_ID)
                    .setSmallIcon(R.drawable.ic_stat_vela)
                    .setContentTitle(text)
                    .setContentIntent(openApp())
                    .setAutoCancel(true)
                    .build(),
            )
        }
    }

    private fun displayName(r: DownloadRecord) = r.fileName ?: r.request.listedName ?: "#${r.request.pack}"

    private fun openApp(): PendingIntent = PendingIntent.getActivity(
        this, 0, Intent(this, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP),
        PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
    )

    private fun action(action: String, id: Long, label: Int): NotificationCompat.Action {
        val pi = PendingIntent.getService(
            this, (action.hashCode() * 31 + id).toInt(), actionIntent(this, action, id),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        return NotificationCompat.Action(0, getString(label), pi)
    }

    private fun buildNotification(activeConns: Int, current: DownloadRecord?, p: DownloadProgress?): Notification {
        val b = NotificationCompat.Builder(this, CHANNEL_ID)
            .setSmallIcon(R.drawable.ic_stat_vela)
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .setContentIntent(openApp())
            .setCategory(NotificationCompat.CATEGORY_SERVICE)
        if (current == null) {
            return b.setContentTitle(getString(R.string.notif_connected, activeConns)).setContentText(getString(R.string.notif_body)).build()
        }
        val pos = p?.position ?: current.offset
        val size = current.size
        b.setContentTitle(displayName(current))
        if (current.state == DownloadState.TRANSFERRING) {
            val percent = if (size != null && size > 0) (pos * 100 / size).toInt() else -1
            val speed = p?.bytesPerSecond ?: 0
            b.setContentText(
                listOfNotNull(
                    if (percent >= 0) "$percent %" else SizeFormat.human(pos),
                    if (speed > 0) getString(R.string.dl_speed, SizeFormat.human(speed)) else null,
                ).joinToString(" · "),
            )
            if (percent >= 0) b.setProgress(100, percent, false) else b.setProgress(0, 0, true)
            b.addAction(action(ACTION_PAUSE, current.id, R.string.action_pause))
        } else {
            b.setContentText(getString(R.string.dl_state_PAUSED_USER))
            b.addAction(action(ACTION_RESUME, current.id, R.string.action_resume))
        }
        b.addAction(action(ACTION_CANCEL, current.id, R.string.action_cancel_download))
        return b.build()
    }

    companion object {
        const val CHANNEL_ID = "connections"
        const val EVENTS_CHANNEL_ID = "download_events"
        const val NOTIFICATION_ID = 1
        private const val EVENT_BASE = 1000
        const val ACTION_PAUSE = "it.vela.xdcc.action.PAUSE"
        const val ACTION_RESUME = "it.vela.xdcc.action.RESUME"
        const val ACTION_CANCEL = "it.vela.xdcc.action.CANCEL"
        const val EXTRA_ID = "download_id"

        private val BUSY = setOf(
            DownloadState.CONNECTING, DownloadState.JOINING, DownloadState.REQUEST_SENT, DownloadState.QUEUED_BOT,
            DownloadState.OFFER_RECEIVED, DownloadState.TRANSFERRING, DownloadState.WAITING_RESUME,
        )

        fun actionIntent(ctx: Context, action: String, id: Long): Intent =
            Intent(ctx, ConnectionService::class.java).setAction(action).putExtra(EXTRA_ID, id)
    }
}
