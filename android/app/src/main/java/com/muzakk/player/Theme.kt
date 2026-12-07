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

/** Same palette as the desktop player: dark terminal with Claude-orange accents. */
object Pal {
    private fun c(s: String) = Color.parseColor(s)
    val bg = c("#141413")
    val panel = c("#1c1c1a")
    val line = c("#2e2e2b")
    val fg = c("#ecebe6")
    val white = c("#ffffff")
    val dim = c("#8b8a84")
    val faint = c("#5a5954")
    val claude = c("#d97757")
    val claudeHi = c("#f2a582")
    val green = c("#4eba65")
    val cyan = c("#4fd6e8")
    val blue = c("#7aa2f7")
    val purple = c("#b48cff")
    val pink = c("#f472b6")
    val yellow = c("#e8c468")
    val red = c("#ff6b80")
    val curBg = c("#1f3150")
    val playBg = c("#2b1d17")
    val barBg = c("#2a2a27")

    private val stops = intArrayOf(claude, pink, purple, blue)

    fun gradient(t: Float): Int {
        val x = t.coerceIn(0f, 1f) * (stops.size - 1)
        val i = min(x.toInt(), stops.size - 2)
        val f = x - i
        val a = stops[i]
        val b = stops[i + 1]
        fun ch(sh: Int): Int {
            val p = (a shr sh) and 255
            val q = (b shr sh) and 255
            return (p + (q - p) * f).roundToInt()
        }
        return Color.rgb(ch(16), ch(8), ch(0))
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
