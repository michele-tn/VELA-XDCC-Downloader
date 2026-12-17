package it.vela.xdcc

import org.w3c.dom.Element
import java.io.File
import javax.xml.parsers.DocumentBuilderFactory

/** Direct reading of the project's resource files (JVM tests, no emulator). */
object ResourceFiles {
    val repoRoot: File = File(System.getProperty("vela.repoRoot") ?: error("vela.repoRoot not set"))
    private val res = File(repoRoot, "android/app/src/main/res")

    val italian: Map<String, String> by lazy { load(File(res, "values-it/strings.xml")) }
    val english: Map<String, String> by lazy { load(File(res, "values/strings.xml")) }
    val german: Map<String, String> by lazy { load(File(res, "values-de/strings.xml")) }

    fun source(relative: String): String = File(repoRoot, relative).readText()

    private fun load(f: File): Map<String, String> {
        val doc = DocumentBuilderFactory.newInstance().newDocumentBuilder().parse(f)
        val nodes = doc.getElementsByTagName("string")
        return (0 until nodes.length).associate { i ->
            val e = nodes.item(i) as Element
            e.getAttribute("name") to unescape(e.textContent)
        }
    }

    /** aapt escape for strings: \' \" \n \\ and leading \@ / \?. */
    fun unescape(s: String): String {
        val sb = StringBuilder()
        var i = 0
        while (i < s.length) {
            val ch = s[i]
            if (ch == '\\' && i + 1 < s.length) {
                when (val n = s[i + 1]) {
                    'n' -> sb.append('\n')
                    't' -> sb.append('\t')
                    else -> sb.append(n)
                }
                i += 2
            } else {
                sb.append(ch); i++
            }
        }
        return sb.toString()
    }

    private val placeholder = Regex("\\{([A-Za-z]+)\\}")
    fun placeholders(s: String): Set<String> = placeholder.findAll(s).map { it.groupValues[1] }.toSet()

    private val format = Regex("%\\d+\\$[sd]")
    fun formatArgs(s: String): Set<String> = format.findAll(s).map { it.value }.toSet()
}
