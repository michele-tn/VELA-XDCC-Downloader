package it.vela.xdcc

import android.content.Context
import android.content.res.Configuration
import android.graphics.Color
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.runtime.LaunchedEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import it.vela.xdcc.data.AppLanguage
import it.vela.xdcc.data.AppSettings
import it.vela.xdcc.data.ThemeMode
import it.vela.xdcc.ui.VelaRoot
import it.vela.xdcc.ui.theme.VelaTheme
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import java.util.Locale

class MainActivity : ComponentActivity() {

    /**
     * App language (System/Italian/English): applied to the Activity
     * context. Synchronous read of a single value from DataStore
     * at startup, acceptable for a few bytes (DECISIONS D-013).
     */
    override fun attachBaseContext(newBase: Context) {
        val lang = runBlocking { newBase.container.settings.settings.first().language }
        super.attachBaseContext(wrapLocale(newBase, lang))
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        val initialLanguage = runBlocking { container.settings.settings.first().language }
        setContent {
            val settings = container.settings.settings.collectAsStateWithLifecycle(initialValue = AppSettings(language = initialLanguage)).value
            LaunchedEffect(settings.language) {
                if (settings.language != initialLanguage) recreate()
            }
            // System bars follow the theme chosen in the app, not the system one:
            // with "Dark" forced on a phone in light theme the status bar icons
            // stayed dark on a dark background (verified on emulator). Transparent bars:
            // the background is drawn by the app's Scaffold/NavigationBar.
            val darkBars = when (settings.theme) {
                ThemeMode.SYSTEM -> isSystemInDarkTheme()
                ThemeMode.DARK -> true
                ThemeMode.LIGHT -> false
            }
            LaunchedEffect(darkBars) {
                val style = SystemBarStyle.auto(Color.TRANSPARENT, Color.TRANSPARENT) { darkBars }
                enableEdgeToEdge(style, style)
            }
            VelaTheme(mode = settings.theme, dynamicColor = settings.dynamicColor) {
                VelaRoot(settings)
            }
        }
    }

    override fun onStart() {
        super.onStart()
        container.restoreDownloadsOnce()
    }

    companion object {
        fun wrapLocale(base: Context, lang: AppLanguage): Context {
            val tag = lang.tag ?: return base
            val locale = Locale.forLanguageTag(tag)
            val cfg = Configuration(base.resources.configuration)
            cfg.setLocale(locale)
            return base.createConfigurationContext(cfg)
        }
    }
}
