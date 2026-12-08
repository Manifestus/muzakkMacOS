package com.muzakk.player

import android.annotation.SuppressLint
import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Path
import android.graphics.Typeface
import android.view.MotionEvent
import android.view.View
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.cos
import kotlin.math.log10
import kotlin.math.max
import kotlin.math.min
import kotlin.math.pow
import kotlin.math.sin
import kotlin.math.sqrt
import kotlin.random.Random

/**
 * The visualizers (1.5), the same ten as the desktop player, in the spirit of the
 * XP-era media players. They draw from VisTap (what the speaker is playing):
 * a 64-band spectrum, levels and a beat pulse, recomputed every frame.
 */
class VisData {
    val bands = 64
    val wave = FloatArray(1024)
    val spec = FloatArray(bands)
    var bass = 0f; var mid = 0f; var treble = 0f; var level = 0f
    var beat = false
    var pulse = 0f
    var t = 0f
    var frame = 0
    private var avg = 0f
    private var lastBeat = 0f
    private val buf = FloatArray(2048)
    private val re = FloatArray(2048)
    private val im = FloatArray(2048)
    private val win = FloatArray(2048) { (0.5 - 0.5 * cos(2 * PI * it / 2047)).toFloat() }
    private var edgesFor = 0
    private var edges = IntArray(0)

    fun update(dt: Float) {
        t += dt; frame++
        VisTap.read(buf)
        System.arraycopy(buf, 1024, wave, 0, 1024)
        for (i in 0 until 2048) { re[i] = buf[i] * win[i]; im[i] = 0f }
        fft(re, im)
        val sr = VisTap.sampleRate
        if (edgesFor != sr) {
            edgesFor = sr
            val hi = min(16000.0, sr / 2.0 - 1)
            edges = IntArray(bands + 1) { k ->
                val f = 35.0 * (hi / 35.0).pow(k.toDouble() / bands)
                (f / sr * 2048).toInt().coerceIn(1, 1023)
            }
            for (k in 1..bands) if (edges[k] <= edges[k - 1]) edges[k] = min(1023, edges[k - 1] + 1)
        }
        var e = 0f
        val q = bands / 8
        for (b in 0 until bands) {
            var m = 0f
            for (i in edges[b] until max(edges[b] + 1, edges[b + 1])) {
                val v = sqrt(re[i] * re[i] + im[i] * im[i]); if (v > m) m = v
            }
            if (b < q) e += m * m
            val v = ((20 * log10(m + 1e-6f) + 10f) / 55f).coerceIn(0f, 1f)
            spec[b] = if (v > spec[b]) spec[b] * 0.35f + v * 0.65f else spec[b] * 0.82f + v * 0.18f
        }
        bass = spec.take(q).average().toFloat()
        mid = spec.slice(q until 5 * q).average().toFloat()
        treble = spec.drop(5 * q).average().toFloat()
        var rms = 0f
        for (i in 1024 until 2048) rms += buf[i] * buf[i]
        level = min(1f, sqrt(rms / 1024) * 3f)
        beat = e > avg * 1.6f && e > 1e-3f && t - lastBeat > 0.18f
        avg = avg * 0.92f + e * 0.08f
        if (beat) { lastBeat = t; pulse = 1f } else pulse *= 0.86f
    }

    private fun fft(x: FloatArray, y: FloatArray) {
        val n = x.size
        var j = 0
        for (i in 1 until n) {
            var bit = n shr 1
            while (j and bit != 0) { j = j xor bit; bit = bit shr 1 }
            j = j xor bit
            if (i < j) {
                var tmp = x[i]; x[i] = x[j]; x[j] = tmp
                tmp = y[i]; y[i] = y[j]; y[j] = tmp
            }
        }
        var len = 2
        while (len <= n) {
            val ang = -2 * PI / len
            val wr = cos(ang).toFloat(); val wi = sin(ang).toFloat()
            var i = 0
            while (i < n) {
                var cr = 1f; var ci = 0f
                for (k in 0 until len / 2) {
                    val a = i + k; val b = a + len / 2
                    val tr = x[b] * cr - y[b] * ci
                    val ti = x[b] * ci + y[b] * cr
                    x[b] = x[a] - tr; y[b] = y[a] - ti
                    x[a] += tr; y[a] += ti
                    val ncr = cr * wr - ci * wi
                    ci = cr * wi + ci * wr; cr = ncr
                }
                i += len
            }
            len = len shl 1
        }
    }

    fun specAt(f: Float): Float = spec[(f * (bands - 1)).toInt().coerceIn(0, bands - 1)]
}

fun hsv(h: Float, s: Float = 1f, v: Float = 1f, a: Int = 255): Int =
    Color.HSVToColor(a, floatArrayOf(((h % 1f + 1f) % 1f) * 360f, s.coerceIn(0f, 1f), v.coerceIn(0f, 1f)))

abstract class Vis(val name: String) {
    protected val p = Paint(Paint.ANTI_ALIAS_FLAG)
    protected val rng = Random(7)
    var w = 0f; var h = 0f
    open fun size(w: Float, h: Float) { this.w = w; this.h = h }
    abstract fun draw(cv: Canvas, d: VisData)
}

class VisBars : Vis("Spectrum Bars") {
    private val n = 48
    private val peak = FloatArray(n)
    override fun draw(cv: Canvas, d: VisData) {
        val base = h * 0.78f; val bw = w / n
        p.style = Paint.Style.FILL
        for (i in 0 until n) {
            val v = d.specAt(i / (n - 1f))
            peak[i] = max(peak[i] - 0.012f, v)
            val x0 = i * bw + bw * 0.12f; val x1 = (i + 1) * bw - bw * 0.12f
            val col = hsv(0.33f - 0.33f * v, 0.9f, 0.55f + 0.45f * v)
            p.color = col
            cv.drawRect(x0, base - v * h * 0.7f, x1, base, p)
            p.color = Color.WHITE
            val pk = base - peak[i] * h * 0.7f
            cv.drawRect(x0, pk - 4, x1, pk, p)
            p.color = col; p.alpha = 70
            cv.drawRect(x0, base + 3, x1, base + 3 + v * h * 0.16f, p)
            p.alpha = 255
        }
    }
}

class VisScope : Vis("Oscilloscope") {
    private val path = Path()
    override fun draw(cv: Canvas, d: VisData) {
        p.style = Paint.Style.STROKE; p.strokeJoin = Paint.Join.ROUND
        val hue = d.t * 0.05f + d.treble * 0.3f
        for (k in 2 downTo 0) {
            path.reset()
            val n = 512
            for (i in 0 until n) {
                val x = w * i / (n - 1)
                val y = h / 2 - d.wave[1024 - n + i] * h * 0.42f * (1 + d.pulse * 0.5f) * (1 - k * 0.08f)
                if (i == 0) path.moveTo(x, y) else path.lineTo(x, y)
            }
            p.strokeWidth = (6 - k * 2).toFloat().coerceAtLeast(2f)
            p.color = hsv(hue + k * 0.05f, 0.8f, 1f - k * 0.33f)
            cv.drawPath(path, p)
        }
    }
}

class VisAmbience : Vis("Ambience Swirl") {
    private var ang = 0f
    override fun draw(cv: Canvas, d: VisData) {
        val cx = w / 2; val cy = h / 2; val m = min(w, h)
        ang += 0.02f + d.bass * 0.08f + d.pulse * 0.05f
        p.style = Paint.Style.FILL
        val n = 28
        for (layer in 2 downTo 0) {
            val a0 = ang - layer * 0.18f
            for (i in 0 until n) {
                val v = d.specAt(i / (n - 1f))
                val a = a0 + i * (2 * PI.toFloat() / n) * (if (layer == 1) 2 else 1)
                val rad = m * 0.08f + m * (0.12f + 0.3f * v + 0.05f * sin(d.t * 2 + i))
                val x = cx + cos(a) * rad; val y = cy + sin(a * (1f + 0.2f * layer)) * rad * 0.8f
                val s = 3 + v * 22 * (1 - layer * 0.3f) + d.pulse * 8
                p.color = hsv(d.t * 0.03f + i.toFloat() / n * 0.5f + layer * 0.1f, 0.75f, (1 - layer * 0.3f) * (0.4f + 0.6f * v))
                cv.drawCircle(x, y, s * m / 700f + 2, p)
            }
        }
    }
}

class VisTunnel : Vis("Warp Tunnel") {
    private var z = 0f
    private val path = Path()
    override fun draw(cv: Canvas, d: VisData) {
        z = (z + 0.01f + d.bass * 0.05f + d.pulse * 0.03f) % 1f
        val cx = w / 2 + sin(d.t * 0.7f) * w * 0.08f * d.mid
        val cy = h / 2 + cos(d.t * 0.5f) * h * 0.08f * d.mid
        p.style = Paint.Style.STROKE
        val n = 18
        for (i in 0 until n) {
            val zz = ((i.toFloat() / n) + z) % 1f
            val r = zz.pow(2.2f) * max(w, h) * 0.9f + 4
            val rot = d.t * 0.4f + zz * 2f
            path.reset()
            for (k in 0..6) {
                val a = rot + k * 2 * PI.toFloat() / 6
                val x = cx + cos(a) * r; val y = cy + sin(a) * r
                if (k == 0) path.moveTo(x, y) else path.lineTo(x, y)
            }
            val v = d.specAt(zz)
            p.color = hsv(0.55f + zz * 0.4f + d.t * 0.02f, 0.8f, 0.2f + 0.8f * zz * (0.5f + 0.5f * v))
            p.strokeWidth = 1 + zz * 4 + d.pulse * 3
            cv.drawPath(path, p)
        }
    }
}

class VisStars : Vis("Starfield") {
    private val n = 220
    private val s = Array(n) { floatArrayOf(rng.nextFloat() * 2 - 1, rng.nextFloat() * 2 - 1, 0.05f + rng.nextFloat() * 0.95f) }
    override fun draw(cv: Canvas, d: VisData) {
        if (d.pulse > 0.1f) cv.drawColor(hsv(0.62f, 0.7f, 0.35f * d.pulse))
        val cx = w / 2; val cy = h / 2
        val sp = 0.006f + d.bass * 0.04f + d.pulse * 0.03f
        p.strokeCap = Paint.Cap.ROUND
        for (st in s) {
            var oz = st[2]
            st[2] -= sp
            if (st[2] <= 0.02f) { st[0] = rng.nextFloat() * 2 - 1; st[1] = rng.nextFloat() * 2 - 1; st[2] = 1f; oz = 1f }
            val b = 1 - st[2]
            p.strokeWidth = 1 + b * 4
            p.color = hsv(0.6f - d.treble * 0.5f, 0.3f + d.pulse * 0.4f, 0.3f + 0.7f * b)
            cv.drawLine(cx + st[0] / oz * cx * 0.5f, cy + st[1] / oz * cy * 0.5f,
                cx + st[0] / st[2] * cx * 0.5f, cy + st[1] / st[2] * cy * 0.5f, p)
        }
    }
}

class VisRadial : Vis("Radial Spectrum") {
    override fun draw(cv: Canvas, d: VisData) {
        val cx = w / 2; val cy = h / 2; val m = min(w, h)
        val r0 = m * (0.13f + 0.06f * d.bass + 0.03f * d.pulse)
        p.style = Paint.Style.STROKE; p.strokeWidth = 4f
        p.color = hsv(d.t * 0.05f, 0.6f, 0.6f + 0.4f * d.pulse)
        cv.drawCircle(cx, cy, r0, p)
        val n = 96; val half = n / 2
        p.strokeCap = Paint.Cap.ROUND
        p.strokeWidth = max(3f, m / n * 1.6f)
        for (i in 0 until n) {
            val k = if (i < half) i else n - 1 - i
            val v = d.specAt(k.toFloat() / half)
            val a = d.t * 0.15f + i * 2 * PI.toFloat() / n
            val r1 = r0 + 6 + v * m * 0.32f
            p.color = hsv(d.t * 0.05f + k.toFloat() / half * 0.6f, 0.85f, 0.4f + 0.6f * v)
            cv.drawLine(cx + cos(a) * (r0 + 6), cy + sin(a) * (r0 + 6), cx + cos(a) * r1, cy + sin(a) * r1, p)
        }
    }
}

class VisFire : Vis("Fire Waves") {
    private val cols = intArrayOf(0xff7a0d05.toInt(), 0xffd83a0a.toInt(), 0xffff9a1f.toInt(), 0xfffff070.toInt())
    private val path = Path()
    override fun draw(cv: Canvas, d: VisData) {
        p.style = Paint.Style.FILL
        val n = 40
        for (k in cols.indices) {
            val sc = (1f - k * 0.22f) * (1 + d.pulse * 0.25f)
            path.reset(); path.moveTo(0f, h)
            for (i in 0 until 2 * n) {
                val j = if (i < n) n - 1 - i else i - n
                val v = d.specAt(j / (n - 1f))
                val x = w * i / (2 * n - 1)
                val wob = sin(x / w * 12 + d.t * (3 + k)) * h * 0.015f * (k + 1)
                path.lineTo(x, h - (v * h * 0.75f * sc + h * 0.04f) + wob)
            }
            path.lineTo(w, h); path.close()
            p.color = cols[k]
            cv.drawPath(path, p)
        }
    }
}

class VisParticles : Vis("Particle Fountain") {
    private class P(var x: Float, var y: Float, var vx: Float, var vy: Float, val hue: Float, var life: Float)
    private val ps = ArrayList<P>()
    override fun draw(cv: Canvas, d: VisData) {
        val emit = (2 + d.level * 10 + if (d.beat) 40 else 0).toInt()
        repeat(emit) {
            if (ps.size >= 400) return@repeat
            val a = -PI.toFloat() / 2 + (rng.nextFloat() * 1.2f - 0.6f) * (1 + d.treble)
            val sp = h * (0.012f + 0.02f * d.bass + rng.nextFloat() * 0.012f + if (d.beat) 0.012f else 0f)
            ps += P(w / 2 + (rng.nextFloat() - 0.5f) * w * 0.1f, h * 0.95f, cos(a) * sp, sin(a) * sp,
                (d.t * 0.05f + rng.nextFloat() * 0.25f) % 1f, 1f)
        }
        p.style = Paint.Style.FILL
        val g = h * 0.0009f
        val it = ps.iterator()
        while (it.hasNext()) {
            val q = it.next()
            q.x += q.vx; q.y += q.vy; q.vy += g; q.life -= 0.012f
            if (q.life <= 0 || q.y > h + 10) { it.remove(); continue }
            p.color = hsv(q.hue, 0.7f, q.life)
            cv.drawCircle(q.x, q.y, (2 + 5 * q.life) * min(w, h) / 600f + 1, p)
        }
    }
}

class VisLissajous : Vis("Stereo Lissajous") {
    private val path = Path()
    override fun draw(cv: Canvas, d: VisData) {
        // the tap is mono, so the "stereo" figure plots the wave against itself a few ms later
        val m = min(w, h) * 0.45f * (1 + d.pulse * 0.3f)
        val rot = d.t * 0.2f
        path.reset()
        val lag = 37
        for (i in 0 until 600) {
            val a = d.wave[1024 - 600 - lag + i]; val b = d.wave[1024 - 600 + i]
            val x0 = (a - b) * 2.2f; val y0 = (a + b) / 2
            val x = w / 2 + (x0 * cos(rot) - y0 * sin(rot)) * m
            val y = h / 2 - (x0 * sin(rot) + y0 * cos(rot)) * m
            if (i == 0) path.moveTo(x, y) else path.lineTo(x, y)
        }
        p.style = Paint.Style.STROKE
        for (k in 0..1) {
            p.strokeWidth = if (k == 0) 6f else 2.5f
            p.color = hsv(0.45f + d.treble * 0.4f + d.t * 0.02f, 0.9f - k * 0.5f, 0.5f + 0.5f * k)
            cv.drawPath(path, p)
        }
    }
}

/**
 * Glitch Art (1.5, made calm at the owner's request): green Japanese characters falling
 * in columns like digital rain. Characters stay where they land and fade out behind each
 * falling head; a few flicker. The music only nudges it: a little faster with the level,
 * brighter heads on the beat. Android falls back to its CJK font for the katakana.
 */
class VisGlitch : Vis("Glitch Art") {
    private val chars = "ｦｱｳｴｵｶｷｹｺｻｼｽｾｿﾀﾂﾃﾅﾆﾇﾈﾊﾋﾎﾏﾐﾑﾒﾓﾔﾕﾗﾘﾜ0123456789Z:.=*+-<>|"
    private val trail = 18
    private class Col(var head: Int, var period: Float, var t: Float, val cells: CharArray)
    private var cols = arrayOf<Col>()
    private var fs = 20f
    private var cw = 22f
    private var rows = 0
    private val shades = IntArray(trail)

    override fun size(w: Float, h: Float) {
        super.size(w, h)
        fs = max(16f, h / 48f)
        cw = fs * 1.1f
        rows = (h / fs).toInt() + 1
        val n = max(4, (w / cw).toInt())
        cols = Array(n) {
            Col(-rng.nextInt(rows + 1), 2.5f + rng.nextFloat() * 4f, rng.nextFloat() * 6f,
                CharArray(rows + trail) { chars[rng.nextInt(chars.length)] })
        }
        shades[0] = 0xffd6ffe0.toInt(); shades[1] = 0xff8dffa8.toInt()
        for (k in 2 until trail) {
            val f = (1f - k / (trail - 1f)).pow(1.4f)
            shades[k] = Color.rgb((0x00 + (0x22 - 0x00) * f).toInt(), (0x16 + (0xe0 - 0x16) * f).toInt(), (0x0a + (0x5a - 0x0a) * f).toInt())
        }
        p.typeface = MONO
    }

    override fun draw(cv: Canvas, d: VisData) {
        val speed = (1f + 0.5f * d.level + 0.25f * d.pulse) * 30f / 60f    // tuned at 30 fps, drawn at ~60
        p.style = Paint.Style.FILL; p.textSize = fs; p.textAlign = Paint.Align.CENTER; p.typeface = MONO
        for ((i, c) in cols.withIndex()) {
            c.t += speed
            if (c.t >= c.period) {
                c.t -= c.period
                c.head++
                val hr = c.head
                if (hr in c.cells.indices) c.cells[hr] = chars[rng.nextInt(chars.length)]
                if (c.head - trail > rows) {
                    c.head = -rng.nextInt(rows / 2 + 1)
                    c.period = 2.5f + rng.nextFloat() * 4f
                }
            }
            val x = i * cw + cw / 2
            for (k in 0 until trail) {
                val row = c.head - k
                if (row < 0 || row > rows) continue
                p.color = if (k == 0) blend(shades[0], Color.WHITE, min(1f, d.pulse * 0.8f)) else shades[k]
                cv.drawText(c.cells[row].toString(), x, (row + 1) * fs, p)
            }
        }
        repeat(3) {                                   // a little flicker
            val c = cols[rng.nextInt(cols.size)]
            c.cells[rng.nextInt(c.cells.size)] = chars[rng.nextInt(chars.length)]
        }
    }

    private fun blend(a: Int, b: Int, t: Float): Int {
        fun ch(s: Int) = (((a shr s) and 255) + ((((b shr s) and 255) - ((a shr s) and 255)) * t)).toInt()
        return Color.rgb(ch(16), ch(8), ch(0))
    }
}

val VISUALIZERS: List<() -> Vis> = listOf(
    ::VisBars, ::VisScope, ::VisAmbience, ::VisTunnel, ::VisStars, ::VisRadial, ::VisFire,
    ::VisParticles, ::VisLissajous, ::VisGlitch,
)

/**
 * The stage: a black view running one visualizer at the display's frame rate, with its
 * name and the song fading in at the top. Swipe left/right to change visualizer,
 * tap to toggle full screen (onTap), long-press to leave (onLong).
 */
class VisualizerView(ctx: Context) : View(ctx) {
    private val data = VisData()
    var index = 0
        private set
    private var vis: Vis = VISUALIZERS[0]()
    private var last = 0L
    private var titleUntil = 0L
    var song: () -> String = { "" }
    var onTap: (() -> Unit)? = null
    var onChange: ((Int) -> Unit)? = null
    private var running = false
    private val tp = Paint(Paint.ANTI_ALIAS_FLAG).apply { typeface = MONO_BOLD }
    private var downX = 0f
    private var downY = 0f

    fun select(i: Int) {
        index = ((i % VISUALIZERS.size) + VISUALIZERS.size) % VISUALIZERS.size
        vis = VISUALIZERS[index]()
        if (width > 0) vis.size(width.toFloat(), height.toFloat())
        titleUntil = System.currentTimeMillis() + 3500
        onChange?.invoke(index)
        invalidate()
    }

    val name: String get() = vis.name

    fun start() { running = true; last = 0L; titleUntil = System.currentTimeMillis() + 3500; invalidate() }
    fun stop() { running = false }

    override fun onSizeChanged(w: Int, h: Int, ow: Int, oh: Int) {
        vis.size(w.toFloat(), h.toFloat())
    }

    override fun onDraw(cv: Canvas) {
        cv.drawColor(Color.BLACK)
        val now = System.nanoTime()
        val dt = if (last == 0L) 1 / 60f else min(0.1f, (now - last) / 1e9f)
        last = now
        data.update(dt)
        vis.draw(cv, data)
        val left = titleUntil - System.currentTimeMillis()
        if (left > 0) {
            val a = (min(1f, left / 1000f) * 255).toInt()
            val s = resources.displayMetrics.density
            tp.textSize = 18 * s; tp.color = Color.argb(a, 255, 255, 255); tp.typeface = MONO_BOLD
            cv.drawText(vis.name, 16 * s, 34 * s, tp)
            tp.textSize = 13 * s; tp.color = Color.argb(a, 184, 196, 216); tp.typeface = MONO
            cv.drawText(song(), 16 * s, 56 * s, tp)
        }
        if (running) postInvalidateOnAnimation()
    }

    @SuppressLint("ClickableViewAccessibility")
    override fun onTouchEvent(e: MotionEvent): Boolean {
        when (e.actionMasked) {
            MotionEvent.ACTION_DOWN -> { downX = e.x; downY = e.y }
            MotionEvent.ACTION_UP -> {
                val dx = e.x - downX
                if (abs(dx) > width * 0.15f && abs(dx) > abs(e.y - downY)) select(index + if (dx < 0) 1 else -1)
                else if (abs(dx) < 20 && abs(e.y - downY) < 20) onTap?.invoke()
            }
        }
        return true
    }
}
