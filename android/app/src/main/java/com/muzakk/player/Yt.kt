package com.muzakk.player

import android.content.ContentValues
import android.content.Context
import android.net.Uri
import android.os.Build
import android.os.Environment
import android.provider.MediaStore
import okhttp3.OkHttpClient
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONArray
import org.json.JSONObject
import org.schabi.newpipe.extractor.MediaFormat
import org.schabi.newpipe.extractor.NewPipe
import org.schabi.newpipe.extractor.ServiceList
import org.schabi.newpipe.extractor.downloader.Downloader
import org.schabi.newpipe.extractor.downloader.Request
import org.schabi.newpipe.extractor.downloader.Response
import org.schabi.newpipe.extractor.exceptions.ReCaptchaException
import org.schabi.newpipe.extractor.services.youtube.linkHandler.YoutubeSearchQueryHandlerFactory
import org.schabi.newpipe.extractor.stream.AudioStream
import org.schabi.newpipe.extractor.stream.DeliveryMethod
import org.schabi.newpipe.extractor.stream.StreamInfo
import org.schabi.newpipe.extractor.stream.StreamInfoItem
import java.io.File
import java.io.FileOutputStream
import java.util.concurrent.TimeUnit

/** A YouTube song: what the lists need, saved with the YouTube history. */
data class YtSong(val id: String, val title: String, val artist: String, val lengthMs: Long) {
    val key get() = "yt:$id"
    val url get() = "https://www.youtube.com/watch?v=$id"

    fun toJson(): JSONObject = JSONObject().put("id", id).put("title", title).put("artist", artist)
        .put("len", lengthMs)

    companion object {
        fun fromJson(o: JSONObject): YtSong? {
            val id = o.optString("id"); if (id.isEmpty()) return null
            return YtSong(id, o.optString("title", id), o.optString("artist", ""), o.optLong("len", 0))
        }
    }
}

/**
 * YouTube through NewPipeExtractor (1.5): search, the audio stream of a song (resolved
 * lazily by the player through the "ytm://<id>" scheme) and downloads into the app's own
 * folder, Music/Muzakk Downloads, where the library scan picks them up.
 */
object Yt {
    const val UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:140.0) Gecko/20100101 Firefox/140.0"
    const val SCHEME = "ytm"
    const val FOLDER = "Muzakk Downloads"
    private const val TTL = 4L * 3600 * 1000            // stream URLs live ~6 h

    val http: OkHttpClient by lazy {
        OkHttpClient.Builder().readTimeout(30, TimeUnit.SECONDS).connectTimeout(20, TimeUnit.SECONDS).build()
    }
    @Volatile private var ready = false
    private val cache = HashMap<String, Pair<String, Long>>()

    private fun init() {
        if (ready) return
        synchronized(this) {
            if (ready) return
            NewPipe.init(object : Downloader() {
                override fun execute(request: Request): Response {
                    val body = request.dataToSend()?.toRequestBody()
                    val rb = okhttp3.Request.Builder().url(request.url())
                        .method(request.httpMethod(), body).header("User-Agent", UA)
                    for ((k, list) in request.headers()) {
                        rb.removeHeader(k)
                        for (v in list) rb.addHeader(k, v)
                    }
                    http.newCall(rb.build()).execute().use { r ->
                        if (r.code == 429) throw ReCaptchaException("reCaptcha challenge requested", request.url())
                        return Response(r.code, r.message, r.headers.toMultimap(), r.body?.string(),
                            r.request.url.toString())
                    }
                }
            })
            ready = true
        }
    }

    /** Video id from a link or an id; null for plain search text. */
    fun idFromLink(text: String): String? {
        val t = text.trim()
        Regex("""(?:v=|youtu\.be/|shorts/|embed/)([A-Za-z0-9_-]{11})""").find(t)?.let { return it.groupValues[1] }
        return null
    }

    /** Blocking: up to [max] songs for a search (videos only). */
    fun search(query: String, max: Int = 20): List<YtSong> {
        init()
        idFromLink(query)?.let { id ->
            val info = StreamInfo.getInfo(ServiceList.YouTube, "https://www.youtube.com/watch?v=$id")
            return listOf(song(id, info.name, info.uploaderName, info.duration))
        }
        val ex = ServiceList.YouTube.getSearchExtractor(query, listOf(YoutubeSearchQueryHandlerFactory.VIDEOS), "")
        ex.fetchPage()
        return ex.initialPage.items.filterIsInstance<StreamInfoItem>().mapNotNull { s ->
            val id = idFromLink(s.url) ?: return@mapNotNull null
            if (s.duration <= 0) return@mapNotNull null        // live streams
            song(id, s.name, s.uploaderName ?: "", s.duration)
        }.take(max)
    }

    private fun song(id: String, title: String, uploader: String, secs: Long): YtSong {
        val artist = cleanArtist(uploader)
        return YtSong(id, cleanTitle(title, artist), artist, secs * 1000)
    }

    private fun bestAudio(info: StreamInfo, forDownload: Boolean): AudioStream? {
        val prog = info.audioStreams.filter { it.deliveryMethod == DeliveryMethod.PROGRESSIVE_HTTP && it.isUrl }
        // downloads are M4A (AAC): every phone plays and tags it; playback takes the best
        val pool = if (forDownload) prog.filter { it.format == MediaFormat.M4A }.ifEmpty { prog } else prog
        return pool.maxByOrNull { it.averageBitrate }
    }

    /** Blocking: a playable URL for a video id (cached for a few hours). */
    fun streamUrl(id: String): String {
        synchronized(cache) {
            cache[id]?.let { (u, t) -> if (System.currentTimeMillis() - t < TTL) return u }
        }
        init()
        val info = StreamInfo.getInfo(ServiceList.YouTube, "https://www.youtube.com/watch?v=$id")
        val a = bestAudio(info, false) ?: throw IllegalStateException("no audio stream")
        synchronized(cache) { cache[id] = a.content to System.currentTimeMillis() }
        return a.content
    }

    fun forget(id: String) = synchronized(cache) { cache.remove(id) }

    // ---- downloads ------------------------------------------------------------- //
    private fun prefs(ctx: Context) = ctx.getSharedPreferences("muzakk", Context.MODE_PRIVATE)

    /** "yt:<id>" -> MediaStore id of the downloaded file. */
    fun downloads(ctx: Context): Map<String, Long> {
        val o = try { JSONObject(prefs(ctx).getString("downloads", "{}") ?: "{}") } catch (e: Exception) { JSONObject() }
        return o.keys().asSequence().associateWith { o.optLong(it) }
    }

    /** Titles of downloaded files (by file name), used by the library scan. */
    fun downloadMeta(ctx: Context): Map<String, Pair<String, String>> {
        val o = try { JSONObject(prefs(ctx).getString("dlmeta", "{}") ?: "{}") } catch (e: Exception) { JSONObject() }
        return o.keys().asSequence().associateWith {
            val m = o.optJSONObject(it)
            (m?.optString("title") ?: "") to (m?.optString("artist") ?: "")
        }
    }

    /**
     * Blocking: download [s] into Music/Muzakk Downloads as M4A; returns its MediaStore id.
     * progress(0..1) is called from this thread.
     */
    fun download(ctx: Context, s: YtSong, progress: (Float) -> Unit): Long {
        init()
        val info = StreamInfo.getInfo(ServiceList.YouTube, s.url)
        val a = bestAudio(info, true) ?: throw IllegalStateException("no audio stream")
        val ext = if (a.format == MediaFormat.M4A) "m4a" else (a.format?.suffix ?: "m4a")
        val name = safeName(if (s.artist.isNotEmpty()) "${s.artist} - ${s.title}" else s.title) + "." + ext
        val mime = if (ext == "m4a") "audio/mp4" else "audio/webm"
        val cr = ctx.contentResolver
        val uri: Uri
        var file: File? = null
        if (Build.VERSION.SDK_INT >= 29) {
            val cv = ContentValues().apply {
                put(MediaStore.Audio.Media.DISPLAY_NAME, name)
                put(MediaStore.Audio.Media.MIME_TYPE, mime)
                put(MediaStore.Audio.Media.RELATIVE_PATH, Environment.DIRECTORY_MUSIC + "/" + FOLDER)
                put(MediaStore.Audio.Media.TITLE, s.title)
                put(MediaStore.Audio.Media.ARTIST, s.artist)
                put(MediaStore.Audio.Media.IS_MUSIC, 1)
                put(MediaStore.Audio.Media.IS_PENDING, 1)
            }
            uri = cr.insert(MediaStore.Audio.Media.getContentUri(MediaStore.VOLUME_EXTERNAL_PRIMARY), cv)
                ?: throw IllegalStateException("could not create the file")
        } else {
            @Suppress("DEPRECATION")
            val dir = File(Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_MUSIC), FOLDER)
            dir.mkdirs()
            var f = File(dir, name); var k = 2
            while (f.exists()) { f = File(dir, name.substringBeforeLast('.') + " ($k)." + ext); k++ }
            file = f
            uri = Uri.fromFile(f)
        }
        try {
            // YouTube slows one long download to about playback speed; 1 MB ranges each come
            // at full speed (what yt-dlp does), so the file is fetched in chunks.
            val out = if (file != null) FileOutputStream(file) else cr.openOutputStream(uri)
                ?: throw IllegalStateException("could not write the file")
            out.use { o ->
                val chunk = 1L shl 20
                val buf = ByteArray(64 * 1024)
                var got = 0L
                var total = -1L
                var last = 0f
                while (total < 0 || got < total) {
                    val end = got + chunk - 1
                    var tries = 0
                    while (true) {
                        try {
                            val req = okhttp3.Request.Builder().url(a.content).header("User-Agent", UA)
                                .header("Range", "bytes=$got-$end").build()
                            val start = got
                            http.newCall(req).execute().use { r ->
                                if (r.code == 416 && total < 0) { total = got; return@use }
                                if (!r.isSuccessful) throw IllegalStateException("HTTP ${r.code}")
                                val body = r.body ?: throw IllegalStateException("empty response")
                                if (r.code == 206) {
                                    val cr2 = r.header("Content-Range")
                                    cr2?.substringAfter('/')?.toLongOrNull()?.let { total = it }
                                } else {
                                    total = body.contentLength()   // server ignored the range: whole file
                                }
                                body.byteStream().use { inp ->
                                    while (true) {
                                        val n = inp.read(buf); if (n < 0) break
                                        o.write(buf, 0, n); got += n
                                        if (total > 0 && got.toFloat() / total - last >= 0.02f) {
                                            last = got.toFloat() / total; progress(last)
                                        }
                                    }
                                }
                                if (r.code != 206 && total <= 0) total = got
                                if (got == start) throw IllegalStateException("no data")
                            }
                            break
                        } catch (e: java.io.IOException) {
                            if (++tries >= 4) throw e
                            Thread.sleep(500L * tries)
                        }
                    }
                }
            }
        } catch (e: Exception) {
            if (file != null) file.delete() else cr.delete(uri, null, null)
            throw e
        }
        val msId: Long
        if (Build.VERSION.SDK_INT >= 29) {
            cr.update(uri, ContentValues().apply { put(MediaStore.Audio.Media.IS_PENDING, 0) }, null, null)
            msId = uri.lastPathSegment?.toLongOrNull() ?: -1
        } else {
            msId = scanLegacy(ctx, file!!)
        }
        val p = prefs(ctx)
        val dl = try { JSONObject(p.getString("downloads", "{}") ?: "{}") } catch (e: Exception) { JSONObject() }
        dl.put(s.key, msId)
        val meta = try { JSONObject(p.getString("dlmeta", "{}") ?: "{}") } catch (e: Exception) { JSONObject() }
        meta.put(name, JSONObject().put("title", s.title).put("artist", s.artist).put("yt", s.id))
        p.edit().putString("downloads", dl.toString()).putString("dlmeta", meta.toString()).apply()
        progress(1f)
        return msId
    }

    private fun scanLegacy(ctx: Context, f: File): Long {
        val lock = Object()
        var id = -1L
        android.media.MediaScannerConnection.scanFile(ctx, arrayOf(f.absolutePath), null) { _, u ->
            id = u?.lastPathSegment?.toLongOrNull() ?: -1
            synchronized(lock) { lock.notifyAll() }
        }
        synchronized(lock) { lock.wait(10_000) }
        return id
    }

    // ---- YouTube history (newest first) ---------------------------------------- //
    fun history(ctx: Context): List<YtSong> {
        val a = try { JSONArray(prefs(ctx).getString("ythistory", "[]") ?: "[]") } catch (e: Exception) { JSONArray() }
        return (0 until a.length()).mapNotNull { a.optJSONObject(it)?.let(YtSong::fromJson) }
    }

    fun remember(ctx: Context, s: YtSong) {
        val list = listOf(s) + history(ctx).filter { it.id != s.id }
        val a = JSONArray()
        list.take(300).forEach { a.put(it.toJson()) }
        prefs(ctx).edit().putString("ythistory", a.toString()).apply()
    }

    // ---- names (same rules as the desktop's clean_artist / clean_title) --------- //
    private val junk = Regex(
        """\s*[(\[][^)\]]*\b(official|video|audio|lyrics?|visuali[sz]er|hd|hq|4k|mv)\b[^)\]]*[)\]]""",
        RegexOption.IGNORE_CASE,
    )

    fun cleanArtist(a: String): String = a.replace(Regex("""\s*-\s*Topic$"""), "")
        .replace(Regex("""(?i)VEVO$"""), "").trim()

    fun cleanTitle(t: String, artist: String): String {
        var s = junk.replace(t, "").trim()
        if (artist.isNotEmpty() && s.lowercase().startsWith(artist.lowercase() + " - "))
            s = s.substring(artist.length + 3).trim()
        return s.ifEmpty { t }
    }

    private fun safeName(s: String) = s.replace(Regex("""[<>:"/\\|?*\u0000-\u001f]"""), "_").trim().take(120)
}
