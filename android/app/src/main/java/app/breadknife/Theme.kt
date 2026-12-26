package app.breadknife

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color

// The teal of the app icon (docknife/ui/app_icon.py).
private val Teal = Color(0xFF119C90)
private val TealLight = Color(0xFF2FD0BE)
private val TealDeep = Color(0xFF0A6F68)

private val Light = lightColorScheme(
    primary = TealDeep,
    onPrimary = Color.White,
    primaryContainer = Color(0xFFCFF7F1),
    onPrimaryContainer = Color(0xFF00201D),
    secondary = Teal,
    tertiary = Color(0xFF4A5C92),
    error = Color(0xFFB3261E),
)

private val Dark = darkColorScheme(
    primary = TealLight,
    onPrimary = Color(0xFF003732),
    primaryContainer = TealDeep,
    onPrimaryContainer = Color(0xFFCFF7F1),
    secondary = TealLight,
    tertiary = Color(0xFFB4C5FF),
)

/** Lacquer black: the colour of everything that will be removed. */
val Lacquer = Color(0xFF121218)

@Composable
fun DocKnifeTheme(content: @Composable () -> Unit) {
    MaterialTheme(colorScheme = if (isSystemInDarkTheme()) Dark else Light, content = content)
}
