package it.vela.xdcc.ui

import android.annotation.SuppressLint
import android.content.Context
import it.vela.xdcc.R
import it.vela.xdcc.irc.ErrorCode
import it.vela.xdcc.irc.Explanation
import it.vela.xdcc.irc.LearnTopic

/**
 * Localized rendering of the structured data of core-irc. Templates
 * contain {name} placeholders replaced with the real values of the session
 * (never generic, disconnected text). If a template were missing the
 * raw identifier is shown: the ExplainerResourcesTest prevents
 * that from happening in production.
 */
object Texts {
    @SuppressLint("DiscouragedApi")
    private fun stringByName(ctx: Context, name: String): String? {
        val id = ctx.resources.getIdentifier(name, "string", ctx.packageName)
        return if (id == 0) null else ctx.getString(id)
    }

    fun resourceNameFor(templateId: String) = templateId.replace('.', '_')

    fun explanation(ctx: Context, e: Explanation): String {
        val template = stringByName(ctx, resourceNameFor(e.templateId)) ?: return e.templateId
        return fill(template, e.args)
    }

    fun fill(template: String, args: Map<String, String>): String {
        var out = template
        for ((k, v) in args) out = out.replace("{$k}", v)
        return out
    }

    fun fieldLabel(ctx: Context, labelId: String): String = stringByName(ctx, resourceNameFor(labelId)) ?: labelId

    data class ErrorText(val what: String, val cause: String, val action: String, val code: String)

    fun error(ctx: Context, code: ErrorCode): ErrorText {
        val key = "err_" + code.code.lowercase().replace('-', '_')
        return ErrorText(
            what = stringByName(ctx, "${key}_what") ?: code.code,
            cause = stringByName(ctx, "${key}_cause").orEmpty(),
            action = stringByName(ctx, "${key}_action").orEmpty(),
            code = code.code,
        )
    }

    /** Download engine and index errors, identified by the stable code `AREA-NNN` (CONTRACTS §8). */
    fun errorByCode(ctx: Context, code: String): ErrorText {
        val key = "err_" + code.lowercase().replace('-', '_')
        return ErrorText(
            what = stringByName(ctx, "${key}_what") ?: code,
            cause = stringByName(ctx, "${key}_cause").orEmpty(),
            action = stringByName(ctx, "${key}_action").orEmpty(),
            code = code,
        )
    }

    /** Guided action of the verification path for card [t]. */
    fun verifyTask(ctx: Context, t: it.vela.xdcc.irc.LearnTopic): String =
        stringByName(ctx, "verify_task_${t.name.lowercase()}") ?: t.name

    fun downloadState(ctx: Context, state: it.vela.xdcc.dcc.DownloadState): String =
        stringByName(ctx, "dl_state_${state.name}") ?: state.name

    /** "now", "5 min ago", "3 h ago", "2 d ago". */
    fun ago(ctx: Context, atMs: Long, nowMs: Long = System.currentTimeMillis()): String {
        val m = ((nowMs - atMs) / 60_000).coerceAtLeast(0)
        return when {
            m < 1 -> ctx.getString(R.string.ago_now)
            m < 60 -> ctx.getString(R.string.ago_minutes, m)
            m < 60 * 24 -> ctx.getString(R.string.ago_hours, m / 60)
            else -> ctx.getString(R.string.ago_days, m / (60 * 24))
        }
    }

    fun learn(ctx: Context, topic: LearnTopic, section: String): String =
        stringByName(ctx, "learn_${topic.name.lowercase()}_$section").orEmpty()

    fun connState(ctx: Context, state: it.vela.xdcc.irc.ConnState): String =
        stringByName(ctx, "conn_state_${state.name}") ?: state.name

    fun originLabel(ctx: Context, origin: String?): String? = when (origin) {
        null -> null
        "autojoin" -> ctx.getString(R.string.origin_autojoin)
        "perform" -> ctx.getString(R.string.origin_perform)
        "console" -> ctx.getString(R.string.origin_console)
        else -> origin
    }
}
