package it.vela.xdcc.irc

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import java.io.File

/** Loads the cases of a shared fixture (CONTRACTS §10) from the monorepo's `fixtures/` folder. */
object Fixtures {
    fun cases(name: String): List<JsonObject> {
        val dir = System.getProperty("vela.fixtures") ?: error("vela.fixtures property not set")
        val root = Json.parseToJsonElement(File(dir, name).readText(Charsets.UTF_8)).jsonObject
        return (root["cases"] as JsonArray).map { it.jsonObject }
    }
}
