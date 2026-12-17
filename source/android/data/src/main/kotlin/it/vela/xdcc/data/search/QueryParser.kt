package it.vela.xdcc.data.search

/** Search term: word, phrase (in quotes) or prefix (`word*`). */
data class QueryTerm(val text: String, val phrase: Boolean = false, val prefix: Boolean = false)

data class ParsedQuery(val include: List<QueryTerm>, val exclude: List<QueryTerm>) {
    val isEmpty: Boolean get() = include.isEmpty()
}

/**
 * User search grammar (CONTRACTS §7): implicit AND of words,
 * quoted phrases, exclusion with `-`, trailing `*` as prefix.
 * The input is reduced to words of letters/digits (other characters
 * separate), so no FTS/SQL syntax reaches the database. Cases in
 * `fixtures/query_parse.json`, identical on Android and Windows.
 */
object QueryParser {
    const val MAX_TERMS = 12
    private val wordChars = Regex("""[\p{L}\p{N}]+""")

    fun parse(input: String): ParsedQuery {
        val include = ArrayList<QueryTerm>()
        val exclude = ArrayList<QueryTerm>()
        var i = 0
        val s = input.trim()
        while (i < s.length) {
            if (s[i].isWhitespace()) { i++; continue }
            var negative = false
            if (s[i] == '-' && i + 1 < s.length && !s[i + 1].isWhitespace()) { negative = true; i++ }
            val terms: List<QueryTerm>
            if (s[i] == '"') {
                val close = s.indexOf('"', i + 1)
                val end = if (close < 0) s.length else close
                val words = wordChars.findAll(s.substring(i + 1, end).lowercase()).map { it.value }.toList()
                i = if (close < 0) s.length else close + 1
                terms = when (words.size) {
                    0 -> emptyList()
                    1 -> listOf(QueryTerm(words[0]))
                    else -> listOf(QueryTerm(words.joinToString(" "), phrase = true))
                }
            } else {
                var end = i
                while (end < s.length && !s[end].isWhitespace()) end++
                val token = s.substring(i, end)
                i = end
                val prefix = token.endsWith("*")
                val words = wordChars.findAll(token.lowercase()).map { it.value }.toList()
                // "foo.bar" becomes two words; the prefix applies only to the last one.
                terms = words.mapIndexed { idx, w -> QueryTerm(w, prefix = prefix && idx == words.lastIndex) }
            }
            if (negative) exclude += terms else include += terms
        }
        return ParsedQuery(include.distinct().take(MAX_TERMS), exclude.distinct().take(MAX_TERMS))
    }

    const val WORD_PREFIX_MIN = 3

    /**
     * Included plain terms of at least [WORD_PREFIX_MIN] characters also match longer words that
     * start with them ("pattern" finds "Patterns", D-053). Phrases, short terms and exclusions keep
     * the exact-word rule (an exclusion "-cam" must not hide "camera"): call it on included terms only.
     */
    fun withWordPrefix(terms: List<QueryTerm>): List<QueryTerm> = terms.map { t ->
        if (t.phrase || t.prefix || t.text.codePointCount(0, t.text.length) < WORD_PREFIX_MIN) t else t.copy(prefix = true)
    }

    /**
     * Splits included terms into whole-word (FTS) terms and loose terms matched inside words (D-055):
     * a term shorter than [WORD_PREFIX_MIN] ("4" and "8" from "4.8", "v2") is a substring of the
     * normalized name, because names glue numbers to letters ("v4.8" is indexed as "v4" and "8").
     * Longer terms keep FTS with the word prefix of D-053 ("1080p", "x264"); a query of loose terms
     * only stays all-FTS (a substring scan of millions of names would break the 300 ms target, §7).
     */
    fun splitLoose(terms: List<QueryTerm>): Pair<List<QueryTerm>, List<QueryTerm>> {
        val loose = terms.filter { t -> !t.phrase && t.text.codePointCount(0, t.text.length) < WORD_PREFIX_MIN }
        val words = terms.filter { it !in loose }
        return if (words.isEmpty()) terms to emptyList() else words to loose
    }

    /**
     * Safe MATCH expression for FTS4 (SQLite FTS3/4 query syntax):
     * each term in double quotes, prefix as `"word*"`.
     * Terms contain only letters/digits: no operator comes from the user.
     */
    fun toMatch(terms: List<QueryTerm>): String = terms.joinToString(" ") { t ->
        "\"" + t.text.replace("\"", "\"\"") + (if (t.prefix && !t.phrase) "*" else "") + "\""
    }
}
