package it.vela.xdcc.ui.theme

import android.os.Build
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.ColorScheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Shapes
import androidx.compose.material3.Typography
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.dynamicDarkColorScheme
import androidx.compose.material3.dynamicLightColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.Immutable
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import it.vela.xdcc.data.ThemeMode

/** Semantic colors outside the Material scheme ("warning" token and download states). */
@Immutable
data class VelaExtraColors(val warning: Color, val onWarning: Color, val success: Color)

val LocalVelaColors = staticCompositionLocalOf { VelaExtraColors(VelaDark.warning, VelaDark.onWarning, VelaDark.tertiary) }

private val DarkScheme = darkColorScheme(
    primary = VelaDark.primary, onPrimary = VelaDark.onPrimary,
    primaryContainer = VelaDark.primaryContainer, onPrimaryContainer = VelaDark.onPrimaryContainer,
    secondary = VelaDark.secondary, onSecondary = VelaDark.onSecondary,
    secondaryContainer = VelaDark.secondaryContainer, onSecondaryContainer = VelaDark.onSecondaryContainer,
    tertiary = VelaDark.tertiary, onTertiary = VelaDark.onTertiary,
    error = VelaDark.error, onError = VelaDark.onError,
    errorContainer = VelaDark.errorContainer, onErrorContainer = VelaDark.onErrorContainer,
    background = VelaDark.background, onBackground = VelaDark.onBackground,
    surface = VelaDark.surface, onSurface = VelaDark.onSurface,
    surfaceVariant = VelaDark.surfaceVariant, onSurfaceVariant = VelaDark.onSurfaceVariant,
    outline = VelaDark.outline, outlineVariant = VelaDark.outlineVariant,
    // Tonal roles from the v2 tokens: without them cards, navigation bar and sheets used Material's default greys.
    surfaceTint = VelaDark.primary,
    surfaceDim = VelaDark.surfaceDim, surfaceBright = VelaDark.surfaceBright,
    surfaceContainerLowest = VelaDark.surfaceContainerLowest, surfaceContainerLow = VelaDark.surfaceContainerLow,
    surfaceContainer = VelaDark.surfaceContainer, surfaceContainerHigh = VelaDark.surfaceContainerHigh,
    surfaceContainerHighest = VelaDark.surfaceContainerHighest,
    inverseSurface = VelaDark.inverseSurface, inverseOnSurface = VelaDark.inverseOnSurface, inversePrimary = VelaDark.inversePrimary,
    scrim = VelaDark.scrim,
)

private val LightScheme = lightColorScheme(
    primary = VelaLight.primary, onPrimary = VelaLight.onPrimary,
    primaryContainer = VelaLight.primaryContainer, onPrimaryContainer = VelaLight.onPrimaryContainer,
    secondary = VelaLight.secondary, onSecondary = VelaLight.onSecondary,
    secondaryContainer = VelaLight.secondaryContainer, onSecondaryContainer = VelaLight.onSecondaryContainer,
    tertiary = VelaLight.tertiary, onTertiary = VelaLight.onTertiary,
    error = VelaLight.error, onError = VelaLight.onError,
    errorContainer = VelaLight.errorContainer, onErrorContainer = VelaLight.onErrorContainer,
    background = VelaLight.background, onBackground = VelaLight.onBackground,
    surface = VelaLight.surface, onSurface = VelaLight.onSurface,
    surfaceVariant = VelaLight.surfaceVariant, onSurfaceVariant = VelaLight.onSurfaceVariant,
    outline = VelaLight.outline, outlineVariant = VelaLight.outlineVariant,
    // Tonal roles from the v2 tokens: without them cards, navigation bar and sheets used Material's default greys.
    surfaceTint = VelaLight.primary,
    surfaceDim = VelaLight.surfaceDim, surfaceBright = VelaLight.surfaceBright,
    surfaceContainerLowest = VelaLight.surfaceContainerLowest, surfaceContainerLow = VelaLight.surfaceContainerLow,
    surfaceContainer = VelaLight.surfaceContainer, surfaceContainerHigh = VelaLight.surfaceContainerHigh,
    surfaceContainerHighest = VelaLight.surfaceContainerHighest,
    inverseSurface = VelaLight.inverseSurface, inverseOnSurface = VelaLight.inverseOnSurface, inversePrimary = VelaLight.inversePrimary,
    scrim = VelaLight.scrim,
)

/** Shapes: card/sheet 20 dp, chip 12, buttons/fields 16, badge 8. */
object VelaShapes {
    val card = RoundedCornerShape(20.dp)
    val chip = RoundedCornerShape(12.dp)
    val button = RoundedCornerShape(16.dp)
    val field = RoundedCornerShape(16.dp)
    val badge = RoundedCornerShape(8.dp)
}

val Monospace = TextStyle(fontFamily = FontFamily.Monospace)

private fun typography(): Typography {
    val base = Typography()
    return base.copy(headlineMedium = base.headlineMedium.copy(fontWeight = FontWeight.SemiBold))
}

/** Gradient allowed only on the Search header and the active progress bar (primary → secondary). */
fun velaGradient(scheme: ColorScheme): Brush = Brush.linearGradient(listOf(scheme.primary, scheme.secondary))

@Composable
fun VelaTheme(mode: ThemeMode, dynamicColor: Boolean, content: @Composable () -> Unit) {
    val dark = when (mode) {
        ThemeMode.SYSTEM -> isSystemInDarkTheme()
        ThemeMode.DARK -> true
        ThemeMode.LIGHT -> false
    }
    val ctx = LocalContext.current
    val scheme = when {
        dynamicColor && Build.VERSION.SDK_INT >= Build.VERSION_CODES.S -> if (dark) dynamicDarkColorScheme(ctx) else dynamicLightColorScheme(ctx)
        dark -> DarkScheme
        else -> LightScheme
    }
    val extra = if (dark) VelaExtraColors(VelaDark.warning, VelaDark.onWarning, VelaDark.tertiary)
    else VelaExtraColors(VelaLight.warning, VelaLight.onWarning, VelaLight.tertiary)
    CompositionLocalProvider(LocalVelaColors provides extra) {
        MaterialTheme(
            colorScheme = scheme,
            typography = typography(),
            shapes = Shapes(small = VelaShapes.chip, medium = VelaShapes.button, large = VelaShapes.card),
            content = content,
        )
    }
}
