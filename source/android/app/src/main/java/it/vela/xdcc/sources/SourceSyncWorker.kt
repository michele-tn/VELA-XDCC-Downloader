package it.vela.xdcc.sources

import android.content.Context
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.NetworkType
import androidx.work.PeriodicWorkRequest
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import it.vela.xdcc.container
import it.vela.xdcc.data.AppSettings
import it.vela.xdcc.data.SourceKind
import kotlinx.coroutines.flow.first
import java.util.concurrent.TimeUnit

/**
 * Periodic refresh of the packlist URLs chosen by the user (every
 * hour, configurable). Contacts only the URLs of the active sources;
 * no other host. Announcements in channels do not need polling.
 */
class SourceSyncWorker(ctx: Context, params: WorkerParameters) : CoroutineWorker(ctx, params) {
    override suspend fun doWork(): Result {
        val c = applicationContext.container
        if (!c.settings.settings.first().periodicSync) return Result.success()
        val due = c.index.allSources().filter { it.enabled && it.kind == SourceKind.PACKLIST_URL.name && it.url.isNotEmpty() }
        for (s in due) {
            if (isStopped) break
            c.sourceSync.syncUrl(s.id) // the outcome stays on the source (last error/last success)
        }
        return Result.success()
    }

    companion object {
        private const val NAME = "packlist-sync"

        /** Schedules or cancels the work according to settings; UPDATE keeps the cadence if nothing changes. */
        fun apply(ctx: Context, s: AppSettings) {
            val wm = WorkManager.getInstance(ctx)
            if (!s.periodicSync) {
                wm.cancelUniqueWork(NAME)
                return
            }
            val constraints = Constraints.Builder()
                .setRequiredNetworkType(if (s.syncWifiOnly) NetworkType.UNMETERED else NetworkType.CONNECTED)
                .build()
            val req = PeriodicWorkRequest.Builder(SourceSyncWorker::class.java, s.syncIntervalHours.toLong(), TimeUnit.HOURS)
                .setConstraints(constraints)
                .build()
            wm.enqueueUniquePeriodicWork(NAME, ExistingPeriodicWorkPolicy.UPDATE, req)
        }
    }
}
