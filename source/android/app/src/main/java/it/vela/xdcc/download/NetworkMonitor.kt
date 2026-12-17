package it.vela.xdcc.download

import android.content.Context
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

/** State of the default network, without polling. */
data class NetworkStatus(val available: Boolean, val unmeteredLike: Boolean, val networkId: String?)

/**
 * Observes the default network with `registerDefaultNetworkCallback`.
 * "Wi-Fi" for the "Wi-Fi only" option = Wi-Fi or Ethernet transport.
 * [onChanged] receives the switch from one network to another (not the first availability).
 */
class NetworkMonitor(context: Context, private val onChanged: () -> Unit) {
    private val cm = context.getSystemService(ConnectivityManager::class.java)
    private val _status = MutableStateFlow(NetworkStatus(available = true, unmeteredLike = false, networkId = null))
    val status: StateFlow<NetworkStatus> = _status.asStateFlow()

    private val callback = object : ConnectivityManager.NetworkCallback() {
        override fun onCapabilitiesChanged(network: Network, caps: NetworkCapabilities) {
            val wifi = caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) || caps.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET)
            val previous = _status.value.networkId
            val id = network.toString()
            _status.value = NetworkStatus(available = true, unmeteredLike = wifi, networkId = id)
            if (previous != null && previous != id) onChanged()
        }

        override fun onLost(network: Network) {
            if (_status.value.networkId == network.toString()) _status.value = NetworkStatus(available = false, unmeteredLike = false, networkId = null)
        }
    }

    fun start() {
        cm.registerDefaultNetworkCallback(callback)
    }
}
