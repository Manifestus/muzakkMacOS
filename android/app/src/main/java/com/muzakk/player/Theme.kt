package com.muzakk.player

import android.graphics.Color
import android.graphics.Paint
import android.graphics.Typeface
import android.text.SpannableStringBuilder
import android.text.Spanned
import android.text.style.ForegroundColorSpan
import android.text.style.RelativeSizeSpan
import android.text.style.StyleSpan
import kotlin.math.min
import kotlin.math.roundToInt

/**
 * The live palette, the same themes as the desktop player (1.5). A theme is 15 base
 * colours (THEME_BASE); the rest is derived like the desktop's derive_palette. Changing
 * theme recreates the activity, so views just read Pal when they are built.
 */
object Pal {
    private fun c(s: String) = Color.parseColor(s)

    var bg = c("#141413"); var panel = c("#1c1c1a"); var line = c("#2e2e2b")
    var fg = c("#ecebe6"); var white = c("#ffffff"); var dim = c("#8b8a84"); var faint = c("#5a5954")
    var claude = c("#d97757"); var claudeHi = c("#f2a582")
    var green = c("#4eba65"); var cyan = c("#4fd6e8"); var blue = c("#7aa2f7")
    var purple = c("#b48cff"); var pink = c("#f472b6"); var yellow = c("#e8c468"); var red = c("#ff6b80")
    var curBg = c("#1f3150"); var playBg = c("#2b1d17"); var barBg = c("#2a2a27")
    var btn = c("#262624")
    var name = "Claude"

    private var stops = intArrayOf(claude, pink, purple, blue)

    /** Themes in the desktop's order (no Custom on Android). */
    val THEMES: List<String> get() = THEME_BASE.keys.toList()

    /** The picture shipped for a theme (assets/backgrounds), as on the desktop. */
    val THEME_BACKGROUNDS = mapOf("Halo Reach" to "halo-reach.jpg", "PlayStation" to "playstation.jpg")
    const val DEFAULT_THEME = "Halo Reach"
    const val BG_DIM = 0.6f
    val THEME_BG_DIM = mapOf("PlayStation" to 0.7f, "Halo Reach" to 0.5f)

    // keys: bg panel fg dim claude claudeHi curBg hi cyan purple yellow green red pink blue
    val THEME_BASE: Map<String, Array<String>> = linkedMapOf(
        "Claude" to arrayOf("#141413", "#1c1c1a", "#ecebe6", "#8b8a84", "#d97757", "#f2a582", "#1f3150",
            "#ffffff", "#4fd6e8", "#b48cff", "#e8c468", "#4eba65", "#ff6b80", "#f472b6", "#7aa2f7"),
        "Forest" to arrayOf("#12170f", "#1a2116", "#e2e4d0", "#9ea58a", "#8c9a4a", "#c9d38a", "#3a4a28",
            "#f4f6e6", "#a8c47e", "#c4ab7c", "#d6b25a", "#73ac5c", "#c0663f", "#b38a5c", "#86a17c"),
        "Halo Reach" to arrayOf("#081833", "#0d2244", "#dce9ff", "#8ba6d3", "#38ccff", "#a2eaff", "#1b3f78",
            "#ffffff", "#5ae2ff", "#bcaaff", "#d3c6ff", "#5ff0d2", "#ff74ad", "#c9a0ff", "#71a9ff"),
        "PlayStation" to arrayOf("#05070f", "#0b1020", "#dfe6f5", "#8793b0", "#4f8dff", "#a9c8ff", "#1c2f5e",
            "#ffffff", "#8fc4f2", "#b3a7e8", "#c9d2e6", "#40e2a0", "#ff6666", "#ff8df4", "#6f9dff"),
        "Demon's Souls" to arrayOf("#0b0a08", "#13110d", "#e2d5b5", "#9d8d6b", "#d1a42b", "#f2d170", "#3b301d",
            "#fff4d6", "#c8a36a", "#a98b5b", "#e8c048", "#a9a157", "#b4463a", "#cb8b48", "#8e7c5d"),
        "Bloodborne" to arrayOf("#070506", "#100b0c", "#e6dcd6", "#9a8a86", "#b3122e", "#e0475f", "#4a0f19",
            "#ffe9ec", "#c7a49a", "#9b6b7a", "#c99a5b", "#8a9a6a", "#d0213e", "#a8324a", "#7d6a8f"),
        "Bodycam" to arrayOf("#2a2c2b", "#323533", "#c9ccc5", "#8a8f88", "#a3a88f", "#d1d4bf", "#4b5049",
            "#f0f2ea", "#9aa7a6", "#a39a8c", "#b8b08a", "#8f9c7c", "#a87468", "#9e8a80", "#8495a0"),
        "Matrix" to arrayOf("#000000", "#020902", "#00e83c", "#00a12a", "#00ff41", "#b4ffc4", "#063d14",
            "#b4ffc4", "#00e83c", "#00e83c", "#00ff41", "#00ff41", "#00e83c", "#00e83c", "#00e83c"),
        "Windows Classic" to arrayOf("#c0c0c0", "#d4d0c8", "#000000", "#404040", "#000080", "#0000c0", "#000080",
            "#ffffff", "#000000", "#000000", "#000000", "#006400", "#a00000", "#800080", "#000080"),
    )

    /** The colours each theme shows as swatches in the theme list. */
    fun swatches(name: String): IntArray {
        val b = THEME_BASE[name] ?: return IntArray(0)
        return intArrayOf(c(b[0]), c(b[1]), c(b[2]), c(b[4]), c(b[6]), c(b[8]), c(b[9]))
    }

    private fun blend(a: Int, b: Int, t: Float): Int {
        fun ch(sh: Int) = (((a shr sh) and 255) + (((b shr sh) and 255) - ((a shr sh) and 255)) * t).roundToInt()
        return Color.rgb(ch(16), ch(8), ch(0))
    }

    fun apply(theme: String) {
        val n = if (theme in THEME_BASE) theme else DEFAULT_THEME
        val b = THEME_BASE.getValue(n).map { c(it) }
        name = n
        if (n == "Claude") {         // Claude keeps its handmade palette, like the desktop
            bg = c("#141413"); panel = c("#1c1c1a"); line = c("#2e2e2b"); fg = c("#ecebe6")
            white = c("#ffffff"); dim = c("#8b8a84"); faint = c("#5a5954"); claude = c("#d97757")
            claudeHi = c("#f2a582"); green = c("#4eba65"); cyan = c("#4fd6e8"); blue = c("#7aa2f7")
            purple = c("#b48cff"); pink = c("#f472b6"); yellow = c("#e8c468"); red = c("#ff6b80")
            curBg = c("#1f3150"); playBg = c("#2b1d17"); barBg = c("#2a2a27"); btn = c("#262624")
        } else {
            bg = b[0]; panel = b[1]; fg = b[2]; dim = b[3]; claude = b[4]; claudeHi = b[5]; curBg = b[6]
            white = b[7]; cyan = b[8]; purple = b[9]; yellow = b[10]; green = b[11]; red = b[12]
            pink = b[13]; blue = b[14]
            line = blend(bg, fg, .13f); faint = blend(bg, fg, .36f); playBg = blend(bg, claude, .15f)
            barBg = blend(bg, fg, .09f); btn = blend(bg, fg, .08f)
        }
        stops = intArrayOf(claude, pink, purple, blue)
    }

    /** On a background picture the faintest text is lifted to "dim" (desktop rule). */
    fun pictured() {
        faint = dim
    }

    fun gradient(t: Float): Int {
        val x = t.coerceIn(0f, 1f) * (stops.size - 1)
        val i = min(x.toInt(), stops.size - 2)
        return blend(stops[i], stops[i + 1], x - i)
    }

    /** True for light themes (Windows Classic): the status bar icons turn dark. */
    fun light(): Boolean {
        val r = Color.red(bg); val g = Color.green(bg); val b = Color.blue(bg)
        return 0.2126 * r + 0.7152 * g + 0.0722 * b > 140
    }
}

val MONO: Typeface = Typeface.MONOSPACE
val MONO_BOLD: Typeface = Typeface.create(Typeface.MONOSPACE, Typeface.BOLD)

val VERBS = listOf(
    "Grooving", "Vibing", "Jamming", "Bopping", "Noodling", "Shredding", "Boogieing",
    "Rocking", "Swaying", "Humming", "Headbanging", "Moonwalking", "Riffing", "Crooning",
)

/** Text glyphs, checked against the installed fonts (fallback to ASCII if missing). */
object Glyph {
    private val p = Paint()
    private fun pick(s: String, alt: String) = try {
        if (p.hasGlyph(s)) s else alt
    } catch (e: Exception) {
        alt
    }

    val note = pick("♪", "*")        // ♪
    val on = pick("●", "*")          // ●
    val off = pick("○", "o")         // ○
    val sep = pick("│", "|")         // │
    val dot = pick("·", "-")         // ·
    val ell = pick("…", "...")       // …
    val yt = pick("►", ">")          // ►
}

/** Builder for multi-coloured text, like the desktop RichLine parts. */
class Rich {
    private val sb = SpannableStringBuilder()

    fun add(text: CharSequence, color: Int, bold: Boolean = false, scale: Float = 1f): Rich {
        val s = sb.length
        sb.append(text)
        val e = sb.length
        if (e > s) {
            sb.setSpan(ForegroundColorSpan(color), s, e, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
            if (bold) sb.setSpan(StyleSpan(Typeface.BOLD), s, e, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
            if (scale != 1f) sb.setSpan(RelativeSizeSpan(scale), s, e, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
        }
        return this
    }

    fun raw(text: CharSequence): Rich {
        sb.append(text); return this
    }

    fun build(): CharSequence = sb
}

fun rich(block: Rich.() -> Unit): CharSequence = Rich().apply(block).build()

fun fmtTime(ms: Long): String {
    val sec = maxOf(0L, ms / 1000)
    val h = sec / 3600
    val m = (sec % 3600) / 60
    val s = sec % 60
    return if (h > 0) "%d:%02d:%02d".format(h, m, s) else "%d:%02d".format(m, s)
}

fun plural(n: Int, word: String) = if (n == 1) "1 $word" else "$n ${word}s"
