package it.vela.xdcc.globalindex

import android.content.Context
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequest
import androidx.work.PeriodicWorkRequest
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import it.vela.xdcc.container
import java.util.concurrent.TimeUnit

/**
 * Periodic checks of the global index endpoint sources (M6_DESIGN
 * §3.6). WorkManager wakes up every 15 minutes (the minimum allowed for
 * periodic work, equal to the effective minimum cadence) with a network
 * constraint; which sources to check is decided by the engine from `next_check_at`
 * (chosen cadence, jitter, backoff, Retry-After, budget). With manual
 * cadence the work is cancelled.
 */
class GlobalIndexWorker(ctx: Context, params: WorkerParameters) : CoroutineWorker(ctx, params) {
    override suspend fun doWork(): Result {
        val c = applicationContext.container
        for (id in c.globalSync.dueSources()) {
            if (isStopped) break
            c.globalSync.sync(id) // the outcome stays in the source state
        }
        return Result.success()
    }

    companion object {
        private const val PERIODIC = "global-index-sync"
        private const val CATCH_UP = "global-index-catchup"

        private fun constraints() = Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build()

        fun apply(ctx: Context, intervalMin: Int, hasEndpoints: Boolean) {
            val wm = WorkManager.getInstance(ctx)
            if (intervalMin == 0 || !hasEndpoints) {
                wm.cancelUniqueWork(PERIODIC)
                return
            }
            val req = PeriodicWorkRequest.Builder(GlobalIndexWorker::class.java, GlobalIndexSync.MIN_INTERVAL_MIN.toLong(), TimeUnit.MINUTES)
                .setConstraints(constraints())
                .build()
            wm.enqueueUniquePeriodicWork(PERIODIC, ExistingPeriodicWorkPolicy.UPDATE, req)
        }

        /** Recovery at startup: immediate check (with network) of expired sources. */
        fun catchUp(ctx: Context) {
            val req = OneTimeWorkRequest.Builder(GlobalIndexWorker::class.java).setConstraints(constraints()).build()
            WorkManager.getInstance(ctx).enqueueUniqueWork(CATCH_UP, ExistingWorkPolicy.KEEP, req)
        }
    }
}
