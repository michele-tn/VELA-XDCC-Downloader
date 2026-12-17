package it.vela.xdcc.dcc

import java.net.InetAddress

/** Rules for accepting an offer (CONTRACTS §15). */
data class OfferPolicy(
    val allowLocalHosts: Boolean = false,
    val minPort: Int = 1024,
    val maxPort: Int = 65535,
    /** Passive/reverse DCC (port 0 + token): the bot connects to a port we open. */
    val allowPassive: Boolean = true,
)

sealed interface OfferVerdict {
    data class Accept(val address: InetAddress, val port: Int) : OfferVerdict
    /** Acceptable passive offer: a port is opened and communicated to the bot with the same [token]. */
    data class AcceptPassive(val token: String) : OfferVerdict
    data class Reject(val error: DccError, val detail: String) : OfferVerdict
}

/**
 * Validates a DCC SEND offer before any connection. The address is
 * always a literal (integer, IPv4 or IPv6, see [IpCodec]): no DNS
 * resolution, so the connection goes exactly to the validated IP.
 */
object OfferValidator {
    fun validate(
        offer: DccMessage.Send,
        fromNick: String,
        expectedBot: String,
        freeBytes: Long?,
        policy: OfferPolicy,
    ): OfferVerdict {
        if (!fromNick.equals(expectedBot, ignoreCase = true)) {
            return OfferVerdict.Reject(DccError.UNEXPECTED_SENDER, fromNick)
        }
        val size = offer.size
        if (size != null && size <= 0L) return OfferVerdict.Reject(DccError.BAD_SIZE, size.toString())
        if (size != null && freeBytes != null && size > freeBytes) return OfferVerdict.Reject(DccError.NO_SPACE, size.toString())
        if (offer.passive) {
            // In passive mode the bot's IP is not contacted: only the token to hand back matters.
            if (!policy.allowPassive) return OfferVerdict.Reject(DccError.PASSIVE_UNSUPPORTED, offer.filename)
            return OfferVerdict.AcceptPassive(offer.token ?: return OfferVerdict.Reject(DccError.PASSIVE_UNSUPPORTED, offer.filename))
        }
        if (offer.port !in policy.minPort..policy.maxPort) return OfferVerdict.Reject(DccError.BAD_PORT, offer.port.toString())
        // getByName on an IP literal does not query DNS (InetAddress javadoc).
        val addr = InetAddress.getByName(offer.host.address)
        if (!DccAddressPolicy.isAllowed(addr, policy.allowLocalHosts)) {
            return OfferVerdict.Reject(DccError.BLOCKED_HOST, "${offer.host.address} (${DccAddressPolicy.classify(addr)})")
        }
        return OfferVerdict.Accept(addr, offer.port)
    }
}
