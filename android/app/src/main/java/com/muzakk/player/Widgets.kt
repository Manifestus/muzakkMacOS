package com.muzakk.player

import android.annotation.SuppressLint
import android.content.Context
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.Path
import android.view.MotionEvent
import android.view.View
import kotlin.math.PI
import kotlin.math.cos
import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToInt
import kotlin.math.sin

/**
 * The orange Claude spinner (· ✢ ✳ ✶ ✻ ✽ ...), drawn as shapes so it never depends on
 * which symbol fonts the phone has. Also shows ■ (paused) and ○ (idle).
 */
class StarView(ctx: Context) : View(ctx) {
    enum class Mode { LOGO, PLAY, PAUSE, IDLE }

    var mode = Mode.LOGO
        set(v) {
            if (field != v) { field = v; invalidate() }
        }
    var frame = 0
        set(v) {
            field = v
            if (mode == Mode.PLAY) invalidate()
        }

    private val p = Paint(Paint.ANTI_ALIAS_FLAG).apply { strokeCap = Paint.Cap.ROUND }
    private val spokes = intArrayOf(0, 4, 6, 8, 10, 8, 6, 4)

    override fun onDraw(cv: Canvas) {
        val cx = width / 2f
        val cy = height / 2f
        val r = min(width, height) / 2f * 0.92f
        when (mode) {
            Mode.PAUSE -> {
                p.style = Paint.Style.FILL; p.color = Pal.yellow
                val s = r * 0.55f
                cv.drawRect(cx - s, cy - s, cx + s, cy + s, p)
            }
            Mode.IDLE -> {
                p.style = Paint.Style.STROKE; p.color = Pal.faint; p.strokeWidth = r * 0.16f
                cv.drawCircle(cx, cy, r * 0.55f, p)
            }
            else -> {
                p.color = Pal.claude
                val n = if (mode == Mode.LOGO) 8 else spokes[frame % spokes.size]
                if (n == 0) {
                    p.style = Paint.Style.FILL
                    cv.drawCircle(cx, cy, r * 0.2f, p)
                    return
                }
                p.style = Paint.Style.STROKE
                p.strokeWidth = r * (if (n >= 10) 0.16f else 0.2f)
                val rot = if (mode == Mode.LOGO) 0.0 else frame * 0.12
                for (k in 0 until n) {
                    val a = rot + 2 * PI * k / n - PI / 2
                    val c = cos(a).toFloat()
                    val s = sin(a).toFloat()
                    cv.drawLine(cx + c * r * 0.1f, cy + s * r * 0.1f, cx + c * r * 0.88f, cy + s * r * 0.88f, p)
                }
            }
        }
    }
}

/**
 * Segmented bar like the desktop seek bar: gradient (or solid) blocks with gaps.
 * Touch and drag to set; [onSeek] fires on release, or continuously if [live].
 */
class SegBar(ctx: Context, private val count: Int = 0, private val solid: Int? = null) : View(ctx) {
    var fraction = 0f
        private set
    var dragging = false
        private set
    var live = false
    var onSeek: ((Float) -> Unit)? = null
    var barHeight = 0f

    private val d = ctx.resources.displayMetrics.density
    private val seg = 5f * d
    private val gap = 2f * d
    private val p = Paint()

    fun set(f: Float) {
        if (dragging) return
        val nf = f.coerceIn(0f, 1f)
        if (lit(nf) != lit(fraction)) { fraction = nf; invalidate() } else fraction = nf
    }

    private fun n(): Int = if (count > 0) count else max(1, ((width + gap) / (seg + gap)).toInt())
    private fun lit(f: Float) = (n() * f).roundToInt()

    override fun onDraw(cv: Canvas) {
        val n = n()
        val step = if (count > 0) (width + gap) / n else seg + gap
        val sw = step - gap
        val bh = if (barHeight > 0) barHeight else height.toFloat()
        val top = (height - bh) / 2f
        val lit = lit(fraction)
        for (i in 0 until n) {
            p.color = if (i < lit) (solid ?: Pal.gradient(i / max(1f, n - 1f))) else Pal.barBg
            val x = i * step
            cv.drawRect(x, top, x + sw, top + bh, p)
        }
    }

    @SuppressLint("ClickableViewAccessibility")
    override fun onTouchEvent(e: MotionEvent): Boolean {
        if (!isEnabled) return false
        val f = (e.x / max(1, width)).coerceIn(0f, 1f)
        when (e.actionMasked) {
            MotionEvent.ACTION_DOWN -> {
                parent?.requestDisallowInterceptTouchEvent(true)
                dragging = true; fraction = f; invalidate()
                if (live) onSeek?.invoke(f)
            }
            MotionEvent.ACTION_MOVE -> {
                fraction = f; invalidate()
                if (live) onSeek?.invoke(f)
            }
            MotionEvent.ACTION_UP -> {
                dragging = false; fraction = f; invalidate()
                onSeek?.invoke(f)
            }
            MotionEvent.ACTION_CANCEL -> dragging = false
        }
        return true
    }
}

/** Big touch transport buttons, drawn as shapes: previous, play/pause, next. */
class CtlButton(ctx: Context, private val kind: Int) : View(ctx) {
    companion object {
        const val PREV = 0
        const val PLAY = 1
        const val NEXT = 2
    }

    var playing = false
        set(v) {
            if (field != v) { field = v; invalidate() }
        }

    private val p = Paint(Paint.ANTI_ALIAS_FLAG)
    private val path = Path()

    init {
        isClickable = true
        isFocusable = true
    }

    override fun drawableStateChanged() {
        super.drawableStateChanged()
        invalidate()
    }

    private fun tri(x0: Float, x1: Float, cy: Float, h: Float) {
        // triangle with its flat side at x0 pointing towards x1
        path.moveTo(x0, cy - h); path.lineTo(x0, cy + h); path.lineTo(x1, cy); path.close()
    }

    override fun onDraw(cv: Canvas) {
        val cx = width / 2f
        val cy = height / 2f
        val m = min(width, height).toFloat()
        if (isPressed) {
            p.color = Pal.curBg
            cv.drawCircle(cx, cy, m * 0.46f, p)
        }
        val s = m * (if (kind == PLAY) 0.22f else 0.17f)
        p.color = if (kind == PLAY) Pal.claude else Pal.fg
        path.reset()
        when (kind) {
            PLAY -> if (playing) {
                val bw = s * 0.62f
                cv.drawRect(cx - s * 0.85f, cy - s, cx - s * 0.85f + bw, cy + s, p)
                cv.drawRect(cx + s * 0.85f - bw, cy - s, cx + s * 0.85f, cy + s, p)
            } else {
                tri(cx - s * 0.75f, cx + s * 1.05f, cy, s)
            }
            NEXT -> {
                tri(cx - s * 1.2f, cx - s * 0.05f, cy, s * 0.8f)
                tri(cx - s * 0.05f, cx + s * 1.1f, cy, s * 0.8f)
                cv.drawRect(cx + s * 1.1f, cy - s * 0.8f, cx + s * 1.35f, cy + s * 0.8f, p)
            }
            PREV -> {
                tri(cx + s * 1.2f, cx + s * 0.05f, cy, s * 0.8f)
                tri(cx + s * 0.05f, cx - s * 1.1f, cy, s * 0.8f)
                cv.drawRect(cx - s * 1.35f, cy - s * 0.8f, cx - s * 1.1f, cy + s * 0.8f, p)
            }
        }
        if (!path.isEmpty) cv.drawPath(path, p)
    }
}

/** The microphone of the command bar (voice search), drawn as shapes. */
class MicButton(ctx: Context) : View(ctx) {
    private val p = Paint(Paint.ANTI_ALIAS_FLAG)
    var listening = false
        set(v) { if (field != v) { field = v; invalidate() } }

    init {
        isClickable = true
        isFocusable = true
        contentDescription = "Voice search"
    }

    override fun drawableStateChanged() {
        super.drawableStateChanged()
        invalidate()
    }

    override fun onDraw(cv: Canvas) {
        val cx = width / 2f
        val cy = height / 2f
        val m = min(width, height).toFloat()
        if (isPressed || listening) {
            p.style = Paint.Style.FILL
            p.color = if (listening) Pal.claude else Pal.curBg
            cv.drawCircle(cx, cy, m * 0.44f, p)
        }
        val col = if (listening) Pal.bg else Pal.claude
        val w = m * 0.16f
        val top = cy - m * 0.26f
        val bot = cy + m * 0.04f
        p.color = col
        p.style = Paint.Style.FILL
        cv.drawRoundRect(cx - w, top, cx + w, bot, w, w, p)              // capsule
        p.style = Paint.Style.STROKE
        p.strokeWidth = m * 0.055f
        p.strokeCap = Paint.Cap.ROUND
        val r = m * 0.22f
        cv.drawArc(cx - r, cy - r - m * 0.06f, cx + r, cy + r - m * 0.06f, 20f, 140f, false, p)   // holder
        cv.drawLine(cx, cy + r - m * 0.06f, cx, cy + m * 0.26f, p)       // stem
        cv.drawLine(cx - m * 0.12f, cy + m * 0.26f, cx + m * 0.12f, cy + m * 0.26f, p)            // base
    }
}
