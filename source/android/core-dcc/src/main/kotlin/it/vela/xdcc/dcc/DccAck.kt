package it.vela.xdcc.dcc

/**
 * DCC SEND ACK: after each block the receiver sends the total bytes
 * received as an unsigned 32-bit big-endian integer. For files over
 * 4 GiB the counter wraps (modulo 2^32): this is the behaviour expected
 * by bots that accept ACKs on large files. The real byte counts stay `Long`
 * (CONTRACTS §2).
 */
object DccAck {
    fun encode(totalBytes: Long): ByteArray {
        require(totalBytes >= 0) { "negative received bytes" }
        val v = totalBytes and 0xFFFF_FFFFL
        return byteArrayOf(
            (v ushr 24).toByte(),
            (v ushr 16).toByte(),
            (v ushr 8).toByte(),
            v.toByte(),
        )
    }

    fun decode(bytes: ByteArray): Long {
        require(bytes.size == 4)
        return ((bytes[0].toLong() and 0xFF) shl 24) or
            ((bytes[1].toLong() and 0xFF) shl 16) or
            ((bytes[2].toLong() and 0xFF) shl 8) or
            (bytes[3].toLong() and 0xFF)
    }
}
