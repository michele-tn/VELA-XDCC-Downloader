package it.vela.xdcc.data.search

/**
 * Sizes as bot lists show them ("700M", "1.4G",
 * "350 KB", "1,2GB"). Binary multiples (1024), as in iroffer-style
 * lists. The value is indicative: the certain size is the one in the DCC offer.
 */
object SizeParser {
    private val re = Regex("""^\s*(\d+(?:[.,]\d+)?)\s*([KMGT]?)(?:i?B)?\s*$""", RegexOption.IGNORE_CASE)

    fun parse(text: String): Long? {
        val m = re.matchEntire(text) ?: return null
        val n = m.groupValues[1].replace(',', '.').toDoubleOrNull() ?: return null
        val mult = when (m.groupValues[2].uppercase()) {
            "" -> 1.0
            "K" -> 1024.0
            "M" -> 1024.0 * 1024
            "G" -> 1024.0 * 1024 * 1024
            "T" -> 1024.0 * 1024 * 1024 * 1024
            else -> return null
        }
        val v = n * mult
        return if (v <= 0 || v > 1e15) null else v.toLong()
    }
}
