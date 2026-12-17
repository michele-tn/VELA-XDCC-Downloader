package it.vela.xdcc

import it.vela.xdcc.irc.CommandExplainer
import it.vela.xdcc.irc.Direction
import it.vela.xdcc.irc.ErrorCode
import it.vela.xdcc.irc.IrcParser
import it.vela.xdcc.irc.LearnTopic
import it.vela.xdcc.ui.Texts
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

/**
 * Every templateId and labelId produced by CommandExplainer must have its
 * text in IT and EN, with the same placeholders; when rendering the cases of the
 * shared fixtures no unreplaced {placeholder} must remain.
 */
class ExplainerResourcesTest {
    private val langs = mapOf("it" to ResourceFiles.italian, "en" to ResourceFiles.english, "de" to ResourceFiles.german)
    private val explainerSource = ResourceFiles.source("android/core-irc/src/main/kotlin/it/vela/xdcc/irc/CommandExplainer.kt")

    @Test
    fun everyTemplateAndFieldLabelIsTranslated() {
        val ids = Regex("\"((?:explain|field)\\.[A-Za-z0-9_.]+)\"").findAll(explainerSource).map { it.groupValues[1] }.toSet()
        assertTrue("template extraction failed", ids.size > 50)
        for (id in ids) {
            val key = Texts.resourceNameFor(id)
            for ((lang, map) in langs) assertNotNull("$lang: missing $key", map[key])
            assertEquals("different placeholders in $key", ResourceFiles.placeholders(ResourceFiles.italian[key]!!), ResourceFiles.placeholders(ResourceFiles.english[key]!!))
        }
    }

    @Test
    fun fixtureExplanationsRenderWithoutLeftoverPlaceholders() {
        val explainer = CommandExplainer()
        val root = Json.parseToJsonElement(File(System.getProperty("vela.fixtures"), "explainer.json").readText()).jsonObject
        for (c in root["cases"]!!.jsonArray) {
            val input = c.jsonObject["input"]!!.jsonObject
            val own = input["ownNick"]?.takeIf { it !is JsonNull }?.jsonPrimitive?.content
            val msg = IrcParser.parse(input["raw"]!!.jsonPrimitive.content)!!
            val e = explainer.explain(msg, Direction.valueOf(input["direction"]!!.jsonPrimitive.content), own)
            for ((lang, map) in langs) {
                val rendered = Texts.fill(map.getValue(Texts.resourceNameFor(e.templateId)), e.args)
                assertFalse("$lang ${c.jsonObject["id"]}: leftover placeholder in \"$rendered\"", ResourceFiles.placeholders(rendered).isNotEmpty())
            }
        }
    }

    @Test
    fun everyLearnCardHasAllSectionsInBothLanguages() {
        val sections = listOf("title", "purpose", "syntax", "example", "variants", "replies", "errors", "classic")
        for (t in LearnTopic.entries) for (s in sections) for ((lang, map) in langs) {
            val v = map["learn_${t.name.lowercase()}_$s"]
            assertTrue("$lang: card ${t.name} has no section $s", !v.isNullOrBlank())
        }
    }

    @Test
    fun everyErrorCodeHasWhatCauseAction() {
        for (code in ErrorCode.entries) for (part in listOf("what", "cause", "action")) for ((lang, map) in langs) {
            val key = "err_" + code.code.lowercase().replace('-', '_') + "_" + part
            assertTrue("$lang: missing $key", !map[key].isNullOrBlank())
        }
    }

    @Test
    fun italianAndEnglishHaveSameKeysAndFormatArguments() {
        assertEquals("keys only in IT", emptySet<String>(), ResourceFiles.italian.keys - ResourceFiles.english.keys)
        assertEquals("keys only in EN", emptySet<String>(), ResourceFiles.english.keys - ResourceFiles.italian.keys)
        for (k in ResourceFiles.italian.keys) {
            assertEquals("different format arguments in $k", ResourceFiles.formatArgs(ResourceFiles.italian[k]!!), ResourceFiles.formatArgs(ResourceFiles.english[k]!!))
        }
    }

    /** German (M4): same keys, format arguments and {name} placeholders as Italian. */
    @Test
    fun germanHasSameKeysAndFormatArguments() {
        val de = ResourceFiles.german
        assertEquals("keys missing in DE", emptySet<String>(), ResourceFiles.italian.keys - de.keys)
        assertEquals("keys only in DE", emptySet<String>(), de.keys - ResourceFiles.italian.keys)
        val named = Regex("\\{[a-zA-Z]+\\}")
        for (k in ResourceFiles.italian.keys) {
            val itText = ResourceFiles.italian[k]!!
            assertEquals("different format arguments in $k", ResourceFiles.formatArgs(itText), ResourceFiles.formatArgs(de[k]!!))
            assertEquals("different placeholders in $k", named.findAll(itText).map { m -> m.value }.toSortedSet(), named.findAll(de[k]!!).map { m -> m.value }.toSortedSet())
        }
    }

    @Test
    fun connectionStatesAreTranslated() {
        for (s in it.vela.xdcc.irc.ConnState.entries) for ((lang, map) in langs) {
            assertNotNull("$lang: missing conn_state_${s.name}", map["conn_state_${s.name}"])
        }
    }
}
