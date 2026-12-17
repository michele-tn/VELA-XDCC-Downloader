package it.vela.xdcc.download

import android.content.Context
import android.content.pm.PackageManager
import android.os.Build
import androidx.core.content.ContextCompat
import it.vela.xdcc.dcc.DccAddressPolicy
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.net.InetAddress
import java.net.UnknownHostException

/**
 * Local network access (Android 17, API 37): apps with targetSdk 37
 * cannot reach LAN/private addresses without the runtime permission
 * `ACCESS_LOCAL_NETWORK` (verified on an API 37 emulator: the same host
 * is reachable from the shell but not from the app's UID; DECISIONS D-033).
 * The permission is requested only when really needed: IRC server with a
 * local address or local DCC hosts allowed by the user.
 */
object LocalNetworkAccess {
    const val PERMISSION = "android.permission.ACCESS_LOCAL_NETWORK"
    private const val API_LOCAL_NETWORK = 37

    fun required(): Boolean = Build.VERSION.SDK_INT >= API_LOCAL_NETWORK

    fun granted(ctx: Context): Boolean =
        !required() || ContextCompat.checkSelfPermission(ctx, PERMISSION) == PackageManager.PERMISSION_GRANTED

    /** true if [host] resolves (also) to a local/private address. DNS resolution on I/O. */
    suspend fun isLocalHost(host: String): Boolean = withContext(Dispatchers.IO) {
        try {
            InetAddress.getAllByName(host).any { !DccAddressPolicy.isAllowed(it, allowLocalHosts = false) }
        } catch (e: UnknownHostException) {
            false // name not resolved: the error will come from the connection with its own code
        } catch (e: SecurityException) {
            false
        }
    }
}
