package it.vela.xdcc.data.search

/** Pack read from an announce or a packlist. */
data class ParsedPack(
    val number: Int,
    val name: String,
    val sizeBytes: Long?,
    val gets: Int?,
    /** Bot declared in the line (JSON packlist); null = the source's bot or the announce sender. */
    val bot: String? = null,
)

/**
 * Tolerant parser of the pack list lines of XDCC bots (format
 * typical of iroffer-style lists and variants: pack number, downloads
 * done, size in square brackets, name). mIRC formatting codes
 * removed before parsing. Unrecognized lines:
 * null, never guessed. Documented cases in `fixtures/announce_parse.json`.
 */
object AnnounceParser {
    private val formatting = Regex("""\u0003(\d{1,2}(,\d{1,2})?)?|[\u0002\u000F\u0016\u001D\u001F]""")
    private const val SIZE = """([\d.,]+\s*[KMGT]?(?:i?B)?)"""

    /** `#12  5x [700M] name` and variants with separators. */
    private val listLine = Regex("""^#(\d{1,6})\s*[|┃:]?\s*(\d+)x\s*[|┃]?\s*\[\s*$SIZE\s*]\s*[|┃]?\s*(.+)$""", RegexOption.IGNORE_CASE)

    /** `#12 [700M] name` (without download counter). */
    private val noGets = Regex("""^#(\d{1,6})\s*[|┃:]?\s*\[\s*$SIZE\s*]\s*[|┃]?\s*(.+)$""", RegexOption.IGNORE_CASE)

    /** `Pack #12: name (700M)` or `Pack #12 - name [700M]`. */
    private val packWord = Regex("""^pack\s*#(\d{1,6})\s*[:\-]\s*(.+?)\s*[(\[]\s*$SIZE\s*[)\]]\s*$""", RegexOption.IGNORE_CASE)

    fun strip(text: String): String = formatting.replace(text, "")

    fun parseLine(raw: String): ParsedPack? {
        val line = strip(raw).trim()
        listLine.matchEntire(line)?.let { m ->
            return pack(m.groupValues[1], m.groupValues[4], m.groupValues[3], m.groupValues[2])
        }
        noGets.matchEntire(line)?.let { m ->
            return pack(m.groupValues[1], m.groupValues[3], m.groupValues[2], null)
        }
        packWord.matchEntire(line)?.let { m ->
            return pack(m.groupValues[1], m.groupValues[2], m.groupValues[3], null)
        }
        return null
    }

    private fun pack(number: String, name: String, size: String, gets: String?): ParsedPack? {
        val n = number.toIntOrNull() ?: return null
        val cleanName = name.trim().trimEnd('|', '┃').trim()
        if (n <= 0 || cleanName.isEmpty() || cleanName.length > 400) return null
        return ParsedPack(n, cleanName, SizeParser.parse(size), gets?.toIntOrNull())
    }
}
