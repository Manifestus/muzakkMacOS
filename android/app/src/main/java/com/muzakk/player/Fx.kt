package com.muzakk.player

import android.content.Context
import androidx.media3.common.C
import androidx.media3.common.PlaybackParameters
import androidx.media3.common.Player
import androidx.media3.common.audio.AudioProcessor
import androidx.media3.common.audio.BaseAudioProcessor
import org.json.JSONObject
import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.math.PI
import kotlin.math.cos
import kotlin.math.pow
import kotlin.math.roundToInt
import kotlin.math.sin
import kotlin.math.sqrt

/**
 * The song's effects (1.5), the same controls as the desktop player except echo:
 * speed (vinyl style, pitch follows), reverb, pitch (semitones, same tempo), bass and
 * treble (dB). They belong to the song: every song starts at the defaults unless a
 * preset was saved for it ("Adjust preferences" > Save).
 */
data class FxValues(
    val speed: Float = 1f,
    val reverb: Float = 0f,
    val pitch: Float = 0f,
    val bass: Float = 0f,
    val treble: Float = 0f,
) {
    val isDefault: Boolean get() = this == FxValues()

    fun toJson(): JSONObject = JSONObject().put("speed", speed.toDouble()).put("reverb", reverb.toDouble())
        .put("pitch", pitch.toDouble()).put("bass", bass.toDouble()).put("treble", treble.toDouble())

    fun summary(): String =
        "spd ${(speed * 100).roundToInt()}  rvb ${(reverb * 100).roundToInt()}  pch ${sg(pitch)}  bas ${sg(bass)}  tre ${sg(treble)}"

    companion object {
        fun sg(v: Float) = if (v == 0f) "0" else "%+d".format(v.roundToInt())

        fun fromJson(o: JSONObject?): FxValues? = o?.let {
            FxValues(
                it.optDouble("speed", 1.0).toFloat().coerceIn(0.3f, 2f),
                it.optDouble("reverb", 0.0).toFloat().coerceIn(0f, 2f),
                it.optDouble("pitch", 0.0).toFloat().coerceIn(-12f, 12f),
                it.optDouble("bass", 0.0).toFloat().coerceIn(-12f, 12f),
                it.optDouble("treble", 0.0).toFloat().coerceIn(-12f, 12f),
            )
        }
    }
}

/**
 * Shared between the service (which owns the player) and the activity (same process).
 * Presets are keyed by the media id: a MediaStore id for songs on the phone,
 * "yt:<video id>" for YouTube songs.
 */
object Fx {
    @Volatile var processor: FxProcessor? = null
    var player: Player? = null               // the service's player (main thread only)
    var current = FxValues()
        private set
    var currentId: String? = null
        private set
    private var presets: JSONObject? = null

    private fun store(ctx: Context): JSONObject {
        presets?.let { return it }
        val s = ctx.getSharedPreferences("muzakk", Context.MODE_PRIVATE).getString("presets", "{}")
        val o = try { JSONObject(s ?: "{}") } catch (e: Exception) { JSONObject() }
        presets = o
        return o
    }

    fun preset(ctx: Context, id: String): FxValues? = FxValues.fromJson(store(ctx).optJSONObject(id))

    fun hasPreset(ctx: Context, id: String) = store(ctx).has(id)

    fun save(ctx: Context, id: String, v: FxValues) {
        val o = store(ctx)
        if (v.isDefault) o.remove(id) else o.put(id, v.toJson())
        ctx.getSharedPreferences("muzakk", Context.MODE_PRIVATE).edit().putString("presets", o.toString()).apply()
    }

    fun forget(ctx: Context, id: String) = save(ctx, id, FxValues())

    /** A song became current: its preset, else the defaults. */
    fun songChanged(ctx: Context, id: String?) {
        currentId = id
        apply(id?.let { preset(ctx, it) } ?: FxValues())
    }

    /** Change what is heard right now (main thread). */
    fun apply(v: FxValues) {
        current = v
        processor?.set(v.bass, v.treble, v.reverb)
        val pitchFactor = v.speed * 2f.pow(v.pitch / 12f)       // vinyl: pitch follows speed
        player?.playbackParameters = PlaybackParameters(v.speed, pitchFactor)
    }
}

/** The last 4096 mono samples sent to the speaker, for the visualizers. */
object VisTap {
    const val SIZE = 4096
    private val ring = FloatArray(SIZE)
    private var at = 0
    @Volatile var sampleRate = 44100
    @Volatile var stamp = 0L                  // last write time (silence when stale)

    fun put(x: Float) {
        ring[at] = x
        at = (at + 1) and (SIZE - 1)
    }

    fun read(out: FloatArray) {
        if (System.nanoTime() - stamp > 250_000_000L) {
            out.fill(0f); return
        }
        val n = out.size
        var p = (at - n + SIZE) and (SIZE - 1)
        for (i in 0 until n) {
            out[i] = ring[p]; p = (p + 1) and (SIZE - 1)
        }
    }
}

/**
 * Bass / treble (RBJ low shelf at 120 Hz, high shelf at 6 kHz) and a Freeverb-style
 * reverb, on 16-bit PCM inside ExoPlayer's audio sink. Also feeds VisTap.
 */
class FxProcessor : BaseAudioProcessor() {
    private class Biquad {
        var b0 = 1.0; var b1 = 0.0; var b2 = 0.0; var a1 = 0.0; var a2 = 0.0
        private val z1 = DoubleArray(8); private val z2 = DoubleArray(8)

        fun shelf(low: Boolean, f0: Double, db: Double, sr: Int) {
            val a = 10.0.pow(db / 40)
            val w = 2 * PI * f0 / sr
            val cw = cos(w); val sw = sin(w)
            val alpha = sw / 2 * sqrt(2.0)                    // shelf slope 1
            val s = 2 * sqrt(a) * alpha
            val n0: Double; val n1: Double; val n2: Double; val d0: Double; val d1: Double; val d2: Double
            if (low) {
                n0 = a * ((a + 1) - (a - 1) * cw + s); n1 = 2 * a * ((a - 1) - (a + 1) * cw)
                n2 = a * ((a + 1) - (a - 1) * cw - s); d0 = (a + 1) + (a - 1) * cw + s
                d1 = -2 * ((a - 1) + (a + 1) * cw); d2 = (a + 1) + (a - 1) * cw - s
            } else {
                n0 = a * ((a + 1) + (a - 1) * cw + s); n1 = -2 * a * ((a - 1) + (a + 1) * cw)
                n2 = a * ((a + 1) + (a - 1) * cw - s); d0 = (a + 1) - (a - 1) * cw + s
                d1 = 2 * ((a - 1) - (a + 1) * cw); d2 = (a + 1) - (a - 1) * cw - s
            }
            b0 = n0 / d0; b1 = n1 / d0; b2 = n2 / d0; a1 = d1 / d0; a2 = d2 / d0
        }

        fun run(x: Double, ch: Int): Double {
            val y = b0 * x + z1[ch]
            z1[ch] = b1 * x - a1 * y + z2[ch]
            z2[ch] = b2 * x - a2 * y
            return y
        }

        fun reset() { z1.fill(0.0); z2.fill(0.0) }
    }

    private class Comb(size: Int) {
        val buf = FloatArray(size); var i = 0; var store = 0f
        fun run(x: Float, fb: Float, damp: Float): Float {
            val y = buf[i]
            store = y * (1 - damp) + store * damp
            buf[i] = x + store * fb
            if (++i >= buf.size) i = 0
            return y
        }
    }

    private class Allpass(size: Int) {
        val buf = FloatArray(size); var i = 0
        fun run(x: Float): Float {
            val b = buf[i]
            buf[i] = x + b * 0.5f
            if (++i >= buf.size) i = 0
            return b - x
        }
    }

    @Volatile private var bass = 0f
    @Volatile private var treble = 0f
    @Volatile private var reverb = 0f
    private var built = Triple(Float.NaN, Float.NaN, 0)
    private val lo = Biquad()
    private val hi = Biquad()
    private var combs: Array<Array<Comb>> = emptyArray()
    private var alls: Array<Array<Allpass>> = emptyArray()
    private var sr = 44100
    private var chans = 2
    private var rvActive = false

    fun set(b: Float, t: Float, r: Float) {
        bass = b; treble = t; reverb = r
    }

    override fun onConfigure(inputAudioFormat: AudioProcessor.AudioFormat): AudioProcessor.AudioFormat {
        if (inputAudioFormat.encoding != C.ENCODING_PCM_16BIT || inputAudioFormat.channelCount > 8)
            return AudioProcessor.AudioFormat.NOT_SET
        sr = inputAudioFormat.sampleRate
        chans = inputAudioFormat.channelCount
        val k = sr / 44100.0
        val combLens = intArrayOf(1116, 1188, 1277, 1356, 1422, 1491, 1557, 1617)
        val apLens = intArrayOf(556, 441, 341, 225)
        combs = Array(chans) { ch -> Array(combLens.size) { Comb(((combLens[it] + ch * 23) * k).toInt()) } }
        alls = Array(chans) { ch -> Array(apLens.size) { Allpass(((apLens[it] + ch * 23) * k).toInt()) } }
        built = Triple(Float.NaN, Float.NaN, 0)
        VisTap.sampleRate = sr
        return inputAudioFormat
    }

    override fun queueInput(inputBuffer: ByteBuffer) {
        val n = inputBuffer.remaining()
        if (n == 0) return
        val out = replaceOutputBuffer(n)
        val b = bass; val t = treble; val r = reverb
        if (built.first != b || built.second != t || built.third != sr) {
            lo.shelf(true, 120.0, b.toDouble(), sr)
            hi.shelf(false, 6000.0, t.toDouble(), sr)
            built = Triple(b, t, sr)
        }
        val eq = b != 0f || t != 0f
        if (r > 0f) rvActive = true
        val mixWet = 0.45f * r
        val norm = 1f / (1f + 0.3f * r)
        val src = inputBuffer.order(ByteOrder.LITTLE_ENDIAN)
        val frames = n / (2 * chans)
        val xs = FloatArray(chans)
        for (f in 0 until frames) {
            var mono = 0f
            var rvIn = 0f
            for (ch in 0 until chans) xs[ch] = src.short / 32768f
            if (rvActive) {
                for (ch in 0 until chans) rvIn += xs[ch]
                rvIn *= 0.015f / chans
            }
            for (ch in 0 until chans) {
                var x = xs[ch].toDouble()
                if (eq) x = hi.run(lo.run(x, ch), ch)
                var y = x.toFloat()
                if (rvActive) {
                    var wet = 0f
                    for (c in combs[ch]) wet += c.run(rvIn, 0.84f, 0.2f)
                    for (a in alls[ch]) wet = a.run(wet)
                    y = (y + wet * 3f * mixWet) * norm
                }
                if (y > 1f) y = 1f else if (y < -1f) y = -1f
                mono += y
                out.putShort((y * 32767f).toInt().toShort())
            }
            VisTap.put(mono / chans)
        }
        if (r == 0f && rvActive) {             // reverb switched off: let the tail go
            rvActive = false
            for (row in combs) for (c in row) { c.buf.fill(0f); c.store = 0f }
            for (row in alls) for (a in row) a.buf.fill(0f)
        }
        VisTap.stamp = System.nanoTime()
        out.flip()
    }

    override fun onFlush() {
        lo.reset(); hi.reset()
    }

    override fun onReset() {
        lo.reset(); hi.reset()
    }
}
