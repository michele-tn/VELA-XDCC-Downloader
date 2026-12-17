package it.vela.xdcc.globalindex

import it.vela.xdcc.dcc.DccAddressPolicy
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.net.InetAddress
import java.net.UnknownHostException

/**
 * Global index host: same policy as DCC hosts (CONTRACTS §15).
 * Allowed only if **all** resolved addresses are allowed; local/private
 * hosts only with "allow local hosts". Known limitation: the
 * HTTP connection resolves the name again (no IP pinning with
 * the system HTTP client over https), so a DNS that changes its answer between the
 * two resolutions is not entirely ruled out.
 */
object GlobalHostPolicy {
    suspend fun allowed(host: String, allowLocal: Boolean): Boolean = withContext(Dispatchers.IO) {
        try {
            InetAddress.getAllByName(host).all { DccAddressPolicy.isAllowed(it, allowLocal) }
        } catch (e: UnknownHostException) {
            true // name not resolved: the request will fail with a retryable IDX-SYNC
        } catch (e: SecurityException) {
            true
        }
    }
}
