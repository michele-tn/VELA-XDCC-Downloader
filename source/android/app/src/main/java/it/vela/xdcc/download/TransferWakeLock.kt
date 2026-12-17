package it.vela.xdcc.download

import android.content.Context
import android.os.PowerManager

/**
 * Partial wake lock only while at least one DCC transfer is active.
 * Renewed with a timeout so it never stays on by
 * mistake: if the process forgets to release it, it expires on its own.
 */
class TransferWakeLock(context: Context) {
    private val lock = context.getSystemService(PowerManager::class.java)
        .newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "VELA:transfer")
        .apply { setReferenceCounted(false) }

    @Synchronized
    fun update(transferring: Boolean) {
        if (transferring) {
            lock.acquire(TIMEOUT_MS)
        } else if (lock.isHeld) {
            lock.release()
        }
    }

    private companion object {
        const val TIMEOUT_MS = 30L * 60 * 1000
    }
}
