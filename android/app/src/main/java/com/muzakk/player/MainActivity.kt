package com.muzakk.player

import android.Manifest
import android.content.ActivityNotFoundException
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Color
import android.graphics.drawable.ColorDrawable
import android.graphics.drawable.GradientDrawable
import android.graphics.drawable.StateListDrawable
import android.media.AudioManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.provider.Settings
import android.speech.RecognizerIntent
import android.text.InputType
import android.text.TextUtils
import android.util.DisplayMetrics
import android.view.Gravity
import android.view.KeyEvent
import android.view.View
import android.view.ViewGroup
import android.view.inputmethod.EditorInfo
import android.view.inputmethod.InputMethodManager
import android.widget.AbsListView
import android.widget.BaseAdapter
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.ListView
import android.widget.ScrollView
import android.widget.SectionIndexer
import android.widget.TextView
import androidx.activity.ComponentActivity
import androidx.activity.OnBackPressedCallback
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.core.content.ContextCompat
import androidx.core.view.ViewCompat
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import androidx.media3.common.C
import androidx.media3.common.MediaItem
import androidx.media3.common.MediaMetadata
import androidx.media3.common.PlaybackException
import androidx.media3.common.Player
import androidx.media3.session.MediaController
import androidx.media3.session.SessionToken
import com.google.common.util.concurrent.ListenableFuture
import org.json.JSONArray
import java.io.File
import java.io.FileOutputStream
import java.util.Locale
import java.util.concurrent.Executors
import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToInt

// --------------------------------------------------------------------------- //
// Menu model (iPod style: a stack of screens, back pops one level)
// --------------------------------------------------------------------------- //
abstract class Screen {
    var pos = 0
    var top = 0
}

class RootS : Screen()
class ArtistsS : Screen()
class ArtistS(val artist: String) : Screen()
class AlbumsS : Screen()
class AlbumS(val artist: String, val album: String) : Screen()
class ArtistSongsS(val artist: String) : Screen()
class SongsS : Screen()
class UpNextS : Screen()
class SettingsS : Screen()
class NowS : Screen()
class ActionsS(val label: CharSequence, val build: () -> List<Row>) : Screen()

// 1.5
class SearchS(val query: String, val req: Int) : Screen() {
    var local: List<Track> = emptyList()
    var yt: List<YtSong>? = null
    var error: String? = null
}
class YtHistoryS : Screen()
class ThemesS : Screen()
class AdjustS(val key: String, val label: String) : Screen()
class BackgroundS : Screen()
class ExtrasS : Screen()
class VisS : Screen()

class Row(
    val title: String,
    val color: Int,
    val sub: CharSequence? = null,
    val right: String? = null,
    val rightColor: Int = Pal.faint,
    val chevron: Boolean = false,
    val num: String? = null,
    val key: String? = null,          // media id of a song row ("123" or "yt:<id>")
    val section: String? = null,
    val enabled: Boolean = true,
    val onLong: (() -> Unit)? = null,
    val onTap: (() -> Unit)? = null,
)

private const val MODE_ALBUM = 0
private const val MODE_SONGS = 1

class MainActivity : ComponentActivity() {
    companion object {
        const val EXTRA_NOW = "now"
    }

    private val ui = Handler(Looper.getMainLooper())
    private val io = Executors.newSingleThreadExecutor()
    private val net = Executors.newFixedThreadPool(2)
    private val prefs by lazy { getSharedPreferences("muzakk", MODE_PRIVATE) }
    private val audio by lazy { getSystemService(AUDIO_SERVICE) as AudioManager }

    private var future: ListenableFuture<MediaController>? = null
    private var ctl: MediaController? = null

    private var lib = Lib(emptyMap())
    private var libLoaded = false
    private var scanning = false

    private var shuffle = false
    private var order: List<String> = emptyList()   // un-shuffled play context (media ids)
    private var queued = 0                           // user-queued items right after current
    private var lastIndex = -1
    private var verb = VERBS.random()
    private var frame = 0
    private var flashUntil = 0L
    private var started = false
    private var searchReq = 0
    private var downloading = HashMap<String, Float>()   // yt key -> progress
    private val yts = HashMap<String, YtSong>()          // every YouTube song we know of
    private val ytTracks = HashMap<String, Track>()

    private val stack = ArrayList<Screen>()
    private var rows: List<Row> = emptyList()

    // views
    private lateinit var frameRoot: FrameLayout
    private lateinit var bgImage: ImageView
    private lateinit var root: LinearLayout
    private lateinit var head: LinearLayout
    private lateinit var headStar: StarView
    private lateinit var headText: TextView
    private lateinit var cmdBar: LinearLayout
    private lateinit var cmdEdit: EditText
    private lateinit var mic: MicButton
    private lateinit var list: ListView
    private lateinit var panel: ScrollView
    private lateinit var visBox: LinearLayout
    private lateinit var visView: VisualizerView
    private lateinit var visName: TextView
    private lateinit var nowBox: LinearLayout
    private lateinit var nowCount: TextView
    private lateinit var nowStar: StarView
    private lateinit var nowVerb: TextView
    private lateinit var nowTitle: TextView
    private lateinit var nowArtist: TextView
    private lateinit var nowAlbum: TextView
    private lateinit var nowSeek: SegBar
    private lateinit var nowPos: TextView
    private lateinit var nowLen: TextView
    private lateinit var btnPlay: CtlButton
    private lateinit var nowShuffle: TextView
    private lateinit var nowRepeat: TextView
    private lateinit var nowFx: TextView
    private lateinit var volBar: SegBar
    private lateinit var volPct: TextView
    private lateinit var nowUpNext: TextView
    private lateinit var mini: LinearLayout
    private lateinit var miniStar: StarView
    private lateinit var miniText: TextView
    private lateinit var miniBtn: CtlButton
    private lateinit var miniBar: SegBar
    private lateinit var spacer: View
    private val chrome = ArrayList<View>()      // hidden while the visualizer is full screen
    private var fullScreen = false

    private val audioPerm =
        if (Build.VERSION.SDK_INT >= 33) Manifest.permission.READ_MEDIA_AUDIO
        else Manifest.permission.READ_EXTERNAL_STORAGE

    private val permLauncher =
        registerForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) {
            if (hasAudio()) scan()
            rebuildRows()
            pendingDownload?.let { s -> pendingDownload = null; if (canWrite()) download(s) }
        }

    private val voice = registerForActivityResult(ActivityResultContracts.StartActivityForResult()) { r ->
        mic.listening = false
        val text = r.data?.getStringArrayListExtra(RecognizerIntent.EXTRA_RESULTS)?.firstOrNull()
        if (r.resultCode == RESULT_OK && !text.isNullOrBlank()) {
            cmdEdit.setText(text)
            runQuery(text)
        }
    }

    private val pickPicture = registerForActivityResult(ActivityResultContracts.PickVisualMedia()) { uri ->
        if (uri != null) setPicture(uri)
    }

    private var pendingDownload: YtSong? = null

    private val back = object : OnBackPressedCallback(false) {
        override fun handleOnBackPressed() {
            if (fullScreen) setFull(false) else pop()
        }
    }

    // ======================================================================= //
    // Lifecycle
    // ======================================================================= //
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        Pal.apply(prefs.getString("theme", Pal.DEFAULT_THEME) ?: Pal.DEFAULT_THEME)
        val picture = loadPicture()
        if (picture != null) Pal.pictured()

        WindowCompat.setDecorFitsSystemWindows(window, false)
        @Suppress("DEPRECATION")
        run {
            window.statusBarColor = Color.TRANSPARENT
            window.navigationBarColor = Color.TRANSPARENT
        }
        if (Build.VERSION.SDK_INT >= 29) window.isNavigationBarContrastEnforced = false
        WindowInsetsControllerCompat(window, window.decorView).apply {
            isAppearanceLightStatusBars = Pal.light()
            isAppearanceLightNavigationBars = Pal.light()
        }
        window.setBackgroundDrawable(ColorDrawable(Pal.bg))

        shuffle = prefs.getBoolean("shuffle", false)
        order = keys(prefs.getString("order", ""))
        queued = prefs.getInt("queued", 0)
        loadYtKnown()

        build(picture)
        setContentView(frameRoot)
        onBackPressedDispatcher.addCallback(this, back)
        stack += RootS()
        when (prefs.getString("reopen", null)) {          // after a theme / picture change
            "themes" -> { stack += SettingsS(); stack += ThemesS() }
            "background" -> { stack += SettingsS(); stack += BackgroundS() }
        }
        prefs.edit().remove("reopen").apply()
        if (intent?.getBooleanExtra(EXTRA_NOW, false) == true) stack += NowS()
        render()

        val want = ArrayList<String>()
        if (!hasAudio()) want += audioPerm
        if (Build.VERSION.SDK_INT >= 33 && !granted(Manifest.permission.POST_NOTIFICATIONS) &&
            !prefs.getBoolean("askedNotif", false)
        ) {
            want += Manifest.permission.POST_NOTIFICATIONS
            prefs.edit().putBoolean("askedNotif", true).apply()
        }
        if (want.isNotEmpty()) {
            prefs.edit().putBoolean("askedAudio", true).apply()
            permLauncher.launch(want.toTypedArray())
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        if (intent.getBooleanExtra(EXTRA_NOW, false) && stack.last() !is NowS) {
            if (fullScreen) setFull(false)
            while (stack.last() is ActionsS) stack.removeAt(stack.lastIndex)
            push(NowS())
        }
    }

    override fun onStart() {
        super.onStart()
        started = true
        connect()
        if (hasAudio()) scan()
        ui.post(tick)
        if (stack.last() is VisS) visView.start()
    }

    override fun onStop() {
        save()
        started = false
        ui.removeCallbacks(tick)
        visView.stop()
        future?.let { MediaController.releaseFuture(it) }
        future = null
        ctl = null
        super.onStop()
    }

    override fun onDestroy() {
        io.shutdown()
        net.shutdown()
        super.onDestroy()
    }

    private fun granted(p: String) =
        ContextCompat.checkSelfPermission(this, p) == PackageManager.PERMISSION_GRANTED

    private fun hasAudio() = granted(audioPerm)

    private fun canWrite() = Build.VERSION.SDK_INT >= 29 || granted(Manifest.permission.WRITE_EXTERNAL_STORAGE)

    private fun requestAudio() {
        if (prefs.getBoolean("askedAudio", false) && !shouldShowRequestPermissionRationale(audioPerm)) {
            // permanently denied: only the system settings page can grant it now
            startActivity(
                Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.fromParts("package", packageName, null))
            )
        } else {
            prefs.edit().putBoolean("askedAudio", true).apply()
            permLauncher.launch(arrayOf(audioPerm))
        }
    }

    // ======================================================================= //
    // Player connection & persistence
    // ======================================================================= //
    private fun connect() {
        val token = SessionToken(this, ComponentName(this, PlaybackService::class.java))
        val f = MediaController.Builder(this, token).buildAsync()
        future = f
        f.addListener({
            val c = try {
                f.get()
            } catch (e: Exception) {
                return@addListener
            }
            if (future !== f) {
                c.release(); return@addListener
            }
            ctl = c
            c.addListener(listener)
            lastIndex = c.currentMediaItemIndex
            tryRestore()
            rebuildRows()
        }, ContextCompat.getMainExecutor(this))
    }

    /** Fresh player (app was closed): reload the last queue, paused at the old position. */
    private fun tryRestore() {
        val c = ctl ?: return
        if (!libLoaded || c.mediaItemCount > 0) return
        c.repeatMode = prefs.getInt("repeat", Player.REPEAT_MODE_OFF)
        val saved = keys(prefs.getString("queue", "")).filter { known(it) }
        if (saved.isEmpty()) return
        val cur = prefs.getString("curKey", null) ?: prefs.getLong("curId", -1).toString()
        val idx = saved.indexOf(cur)
        c.setMediaItems(saved.map(::item), max(0, idx), if (idx >= 0) prefs.getLong("pos", 0) else 0L)
        c.prepare()
        lastIndex = c.currentMediaItemIndex
        if (idx < 0) queued = 0
    }

    private fun save() {
        val e = prefs.edit()
            .putBoolean("shuffle", shuffle)
            .putString("order", order.joinToString(","))
            .putInt("queued", queued)
        ctl?.let { c ->
            val tl = timeline()
            e.putString("queue", tl.joinToString(","))
                .putString("curKey", curKey())
                .putLong("pos", c.currentPosition)
                .putInt("repeat", c.repeatMode)
            val known = JSONArray()
            (tl + order).filter { it.startsWith("yt:") }.distinct().mapNotNull { yts[it] }.forEach { known.put(it.toJson()) }
            e.putString("ytknown", known.toString())
        }
        e.apply()
    }

    private fun loadYtKnown() {
        val a = try { JSONArray(prefs.getString("ytknown", "[]") ?: "[]") } catch (e: Exception) { JSONArray() }
        for (i in 0 until a.length()) a.optJSONObject(i)?.let(YtSong::fromJson)?.let(::addYt)
        Yt.history(this).forEach(::addYt)
    }

    private fun addYt(s: YtSong) {
        yts[s.key] = s
        ytTracks[s.key] = Track(-1, s.title, s.artist.ifEmpty { "YouTube" }, s.artist, "YouTube", 0, 0, s.lengthMs)
    }

    /** Media ids, comma separated ("123" = a song on the phone, "yt:<id>" = YouTube). */
    private fun keys(s: String?): List<String> =
        s?.split(',')?.map { it.trim() }?.filter { it.isNotEmpty() } ?: emptyList()

    private fun known(k: String) = track(k) != null

    private fun track(k: String): Track? =
        if (k.startsWith("yt:")) ytTracks[k] else k.toLongOrNull()?.let { lib.tracks[it] }

    private fun keyOf(t: Track) = t.id.toString()

    private fun timeline(): List<String> {
        val c = ctl ?: return emptyList()
        return (0 until c.mediaItemCount).map { c.getMediaItemAt(it).mediaId }
    }

    private fun curKey(): String? = ctl?.currentMediaItem?.mediaId

    private fun curTrack(): Track? {
        val c = ctl ?: return null
        val item = c.currentMediaItem ?: return null
        track(item.mediaId)?.let { return it }
        val m = item.mediaMetadata
        return Track(
            -1, m.title?.toString() ?: "", m.albumArtist?.toString() ?: m.artist?.toString() ?: "",
            m.artist?.toString() ?: "", m.albumTitle?.toString() ?: "", 0, 0, max(0L, c.duration),
        )
    }

    private fun trackAt(i: Int): Track? {
        val c = ctl ?: return null
        if (i < 0 || i >= c.mediaItemCount) return null
        return track(c.getMediaItemAt(i).mediaId)
    }

    private fun item(k: String): MediaItem {
        val t = track(k)
        val meta = MediaMetadata.Builder()
        if (t != null) {
            meta.setTitle(t.title).setArtist(t.shownArtist).setAlbumTitle(t.album)
                .setAlbumArtist(t.artist).setTrackNumber(t.track)
        }
        val uri = if (k.startsWith("yt:")) Uri.parse("${Yt.SCHEME}://${k.removePrefix("yt:")}")
        else trackUri(k.toLong())
        return MediaItem.Builder().setMediaId(k).setUri(uri).setMediaMetadata(meta.build()).build()
    }

    private val listener = object : Player.Listener {
        override fun onMediaItemTransition(mediaItem: MediaItem?, reason: Int) {
            val c = ctl ?: return
            val i = c.currentMediaItemIndex
            if (reason != Player.MEDIA_ITEM_TRANSITION_REASON_PLAYLIST_CHANGED &&
                reason != Player.MEDIA_ITEM_TRANSITION_REASON_REPEAT
            ) {
                queued = if (lastIndex in 0 until i) max(0, lastIndex + queued - i) else 0
            }
            lastIndex = i
            verb = VERBS.random()
            mediaItem?.mediaId?.let { k -> yts[k]?.let { Yt.remember(this@MainActivity, it) } }
            refreshList()
        }

        override fun onEvents(player: Player, events: Player.Events) {
            lastIndex = ctl?.currentMediaItemIndex ?: -1
            if (events.contains(Player.EVENT_TIMELINE_CHANGED)) {
                val s = stack.last()
                if (s is UpNextS || s is RootS) rebuildRows()
            }
            refreshNow()
            refreshMini()
            updateHeader()
        }

        override fun onPlayerError(error: PlaybackException) {
            val c = ctl ?: return
            val name = curTrack()?.title ?: "track"
            flash("Cannot play $name", Pal.red)
            if (c.hasNextMediaItem()) {
                c.seekToNextMediaItem(); c.prepare(); c.play()
            }
        }
    }

    // ======================================================================= //
    // Playback actions
    // ======================================================================= //
    /** Play [ids] starting at [start] (-1 = random). The list becomes the play context. */
    private fun playIds(ids: List<String>, start: Int, shuffleOn: Boolean? = null) {
        val c = ctl ?: run { flash("Player is starting, try again", Pal.yellow); return }
        if (ids.isEmpty()) return
        if (shuffleOn != null) shuffle = shuffleOn
        order = ids
        val first = if (start in ids.indices) ids[start] else ids.random()
        val list = if (shuffle) listOf(first) + ids.filter { it != first }.shuffled() else ids
        val idx = if (shuffle) 0 else ids.indexOf(first)
        queued = 0
        verb = VERBS.random()
        c.setMediaItems(list.map(::item), idx, 0L)
        c.prepare()
        c.play()
        saveScroll()
        while (stack.last() is ActionsS || stack.last() is AdjustS) stack.removeAt(stack.lastIndex)
        if (stack.last() !is NowS) stack += NowS()
        render()
        save()
    }

    /** "Play Next" inserts right after the current song; "Add to Up Next" after the queue. */
    private fun enqueue(ids: List<String>, next: Boolean) {
        val c = ctl ?: return
        if (ids.isEmpty()) return
        if (c.mediaItemCount == 0) {
            playIds(ids, 0); return
        }
        val cur = c.currentMediaItemIndex
        val at = min(c.mediaItemCount, if (next) cur + 1 else cur + 1 + queued)
        c.addMediaItems(at, ids.map(::item))
        queued += ids.size
        save()
    }

    private fun togglePlay() {
        val c = ctl ?: return
        when {
            c.mediaItemCount == 0 ->
                if (lib.all.isNotEmpty()) playIds(lib.all.map(::keyOf), -1, true)
            c.playbackState == Player.STATE_ENDED -> {
                c.seekToDefaultPosition(0); c.play()
            }
            c.playbackState == Player.STATE_IDLE -> {
                c.prepare(); c.play()
            }
            c.playWhenReady -> c.pause()
            else -> c.play()
        }
    }

    private fun setShuffle(on: Boolean) {
        shuffle = on
        val c = ctl
        if (c != null && c.mediaItemCount > 1) {
            val ids = timeline()
            val cur = c.currentMediaItemIndex
            val curId = ids[cur]
            val q = ids.subList(min(ids.size, cur + 1), min(ids.size, cur + 1 + queued)).toSet()
            val base = order.filter { known(it) }.ifEmpty { ids }
            val bi = base.indexOf(curId)
            val before: List<String>
            val after: List<String>
            if (on) {
                before = emptyList()
                after = base.filter { it != curId && it !in q }.shuffled()
            } else if (bi >= 0) {
                before = base.subList(0, bi).filter { it !in q }
                after = base.subList(bi + 1, base.size).filter { it !in q }
            } else {
                before = emptyList()
                after = base.filter { it != curId && it !in q }
            }
            // keep the current song (and the user's queue) playing untouched
            c.removeMediaItems(cur + 1 + q.size, c.mediaItemCount)
            if (cur > 0) c.removeMediaItems(0, cur)
            if (after.isNotEmpty()) c.addMediaItems(after.map(::item))
            if (before.isNotEmpty()) c.addMediaItems(0, before.map(::item))
        }
        save()
        refreshNow()
    }

    private fun cycleRepeat() {
        val c = ctl ?: return
        c.repeatMode = when (c.repeatMode) {
            Player.REPEAT_MODE_OFF -> Player.REPEAT_MODE_ALL
            Player.REPEAT_MODE_ALL -> Player.REPEAT_MODE_ONE
            else -> Player.REPEAT_MODE_OFF
        }
        save()
    }

    private fun repeatName(): String = when (ctl?.repeatMode) {
        Player.REPEAT_MODE_ALL -> "all"
        Player.REPEAT_MODE_ONE -> "one"
        else -> "off"
    }

    /** 0 = idle, 1 = playing, 2 = paused */
    private fun playState(): Int {
        val c = ctl ?: return 0
        if (c.mediaItemCount == 0 || c.playbackState == Player.STATE_ENDED) return 0
        return if (c.playWhenReady && c.playbackState != Player.STATE_IDLE) 1 else 2
    }

    // ======================================================================= //
    // Search (the command bar works like the desktop's /play)
    // ======================================================================= //
    private fun hideKeyboard() {
        (getSystemService(INPUT_METHOD_SERVICE) as InputMethodManager).hideSoftInputFromWindow(cmdEdit.windowToken, 0)
        cmdEdit.clearFocus()
    }

    private fun startVoice() {
        val i = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH)
            .putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
            .putExtra(RecognizerIntent.EXTRA_PROMPT, "Say a song, an artist or an album")
        try {
            mic.listening = true
            voice.launch(i)
        } catch (e: ActivityNotFoundException) {
            mic.listening = false
            flash("No voice recognition on this phone", Pal.red)
        }
    }

    private fun norm(s: String) = s.lowercase(Locale.ROOT)

    /** Library first (every word must match title, artist or album), else YouTube. */
    private fun runQuery(text: String) {
        val q = text.trim().removePrefix("/play").trim()
        if (q.isEmpty()) return
        hideKeyboard()
        val words = norm(q).split(Regex("\\s+")).filter { it.isNotEmpty() }
        val local = if (Yt.idFromLink(q) != null) emptyList() else lib.all.filter { t ->
            val hay = "${t.kTitle} ${norm(t.shownArtist)} ${t.kArtist} ${t.kAlbum}"
            words.all { it in hay }
        }
        val req = ++searchReq
        val s = SearchS(q, req)
        s.local = local
        if (fullScreen) setFull(false)
        while (stack.size > 1 && (stack.last() is SearchS || stack.last() is ActionsS)) stack.removeAt(stack.lastIndex)
        push(s)
        if (local.isNotEmpty()) playIds(local.map(::keyOf), 0, false)
        net.execute {
            val res = try { Yt.search(q) } catch (e: Exception) { null }
            val err = if (res == null) "YouTube search failed - check the connection" else null
            ui.post {
                if (isDestroyed) return@post
                res?.forEach(::addYt)
                s.yt = res ?: emptyList(); s.error = err
                if (local.isEmpty() && req == searchReq) {
                    if (!res.isNullOrEmpty()) playIds(res.map { it.key }, 0, false)
                    else flash(err ?: "Nothing found for \"$q\"", Pal.red)
                }
                if (stack.last() === s) rebuildRows()
            }
        }
    }

    private fun download(s: YtSong) {
        if (s.key in downloading) return
        if (!canWrite()) {
            pendingDownload = s
            permLauncher.launch(arrayOf(Manifest.permission.WRITE_EXTERNAL_STORAGE)); return
        }
        downloading[s.key] = 0f
        flash("Downloading ${s.title}", Pal.green)
        val app = applicationContext
        net.execute {
            val err = try {
                Yt.download(app, s) { f -> ui.post { downloading[s.key] = f; updateHeader() } }
                null
            } catch (e: Exception) {
                e.message ?: e.javaClass.simpleName
            }
            ui.post {
                downloading.remove(s.key)
                if (err == null) {
                    flash("Saved to Music/${Yt.FOLDER}: ${s.title}", Pal.green)
                    scan()
                } else flash("Download failed: $err", Pal.red)
                refreshList()
            }
        }
    }

    private fun isDownloaded(k: String) = k in Yt.downloads(this)

    // ======================================================================= //
    // Library
    // ======================================================================= //
    private fun scan(announce: Boolean = false) {
        if (scanning || !hasAudio()) return
        scanning = true
        updateHeader()
        val app = applicationContext
        io.execute {
            val l = try {
                Library.scan(app)
            } catch (e: Exception) {
                null
            }
            ui.post {
                scanning = false
                if (isDestroyed) return@post
                val changed = l != null && (!libLoaded || l.tracks != lib.tracks)
                if (l != null) libLoaded = true
                if (changed) {
                    lib = l!!
                    tryRestore()
                    rebuildRows()
                }
                if (announce) flash("Library: ${plural(lib.all.size, "song")}", Pal.green)
                else updateHeader()
            }
        }
    }

    // ======================================================================= //
    // Navigation
    // ======================================================================= //
    private fun push(s: Screen) {
        saveScroll()
        stack += s
        render()
    }

    private fun pop() {
        if (stack.size > 1) {
            stack.removeAt(stack.lastIndex)
            render()
        }
    }

    private fun replaceTop(s: Screen) {
        while (stack.size > 1 && stack.last() is ActionsS) stack.removeAt(stack.lastIndex)
        push(s)
    }

    private fun saveScroll() {
        val s = stack.lastOrNull() ?: return
        if (s is NowS || list.visibility != View.VISIBLE) return
        s.pos = list.firstVisiblePosition
        s.top = list.getChildAt(0)?.top ?: 0
    }

    /** Rebuild the current screen's rows, keeping the scroll position. */
    private fun rebuildRows() {
        val s = stack.last()
        if (s is NowS) {
            refreshNow(); updateHeader(); return
        }
        if (s is VisS) return
        if (s is AdjustS || s is BackgroundS || s is ExtrasS) {
            render(); return
        }
        saveScroll()
        render()
    }

    private fun refreshList() {
        val s = stack.last()
        if (s is RootS || s is UpNextS || s is SearchS || s is YtHistoryS) rebuildRows()
        else (list.adapter as? BaseAdapter)?.notifyDataSetChanged()
    }

    private fun render() {
        val s = stack.last()
        back.isEnabled = stack.size > 1 || fullScreen
        updateHeader()
        list.visibility = View.GONE
        nowBox.visibility = View.GONE
        panel.visibility = View.GONE
        visBox.visibility = View.GONE
        if (s !is VisS) {
            visView.stop()
            window.clearFlags(android.view.WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        }
        when (s) {
            is NowS -> nowBox.visibility = View.VISIBLE
            is VisS -> {
                visBox.visibility = View.VISIBLE
                window.addFlags(android.view.WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
                visName.text = visView.name
                visView.start()
            }
            is AdjustS, is BackgroundS, is ExtrasS -> {
                panel.removeAllViews()
                panel.addView(
                    when (s) {
                        is AdjustS -> adjustPanel(s)
                        is BackgroundS -> backgroundPanel()
                        else -> extrasPanel()
                    }
                )
                panel.scrollTo(0, 0)
                panel.visibility = View.VISIBLE
            }
            else -> {
                list.visibility = View.VISIBLE
                rows = buildRows(s)
                list.isFastScrollEnabled = false
                list.adapter = RowAdapter(rows)
                list.isFastScrollEnabled = rows.size > 60
                list.setSelectionFromTop(min(s.pos, max(0, rows.size - 1)), s.top)
            }
        }
        refreshNow()
        refreshMini()
    }

    // ---- rows for every screen ---------------------------------------------- //
    private fun sec(s: String): String {
        val ch = s.firstOrNull { !it.isWhitespace() } ?: return "#"
        return if (ch.isLetter()) ch.uppercaseChar().toString() else "#"
    }

    private fun buildRows(s: Screen): List<Row> = when (s) {
        is RootS -> rootRows()
        is ArtistsS -> lib.artists.map { a ->
            val albums = lib.albumsOf[a].orEmpty().size
            val songs = lib.byArtist[a].orEmpty()
            Row(
                a, Pal.cyan, chevron = true, section = sec(a),
                sub = rich { add("${plural(albums, "album")}  ${Glyph.dot}  ${plural(songs.size, "song")}", Pal.faint) },
                onLong = { collectionActions(rich { add(a, Pal.cyan) }, songs.map(::keyOf)) },
            ) { push(ArtistS(a)) }
        }
        is ArtistS -> {
            val songs = lib.byArtist[s.artist].orEmpty()
            val out = ArrayList<Row>()
            out += Row(
                "All Songs", Pal.claude, right = "${songs.size}", chevron = true,
                onLong = { collectionActions(rich { add(s.artist, Pal.cyan) }, songs.map(::keyOf)) },
            ) { push(ArtistSongsS(s.artist)) }
            for (key in lib.albumsOf[s.artist].orEmpty()) {
                val tr = lib.byAlbum[key].orEmpty()
                out += Row(
                    key.second, Pal.purple, chevron = true,
                    sub = rich { add("${plural(tr.size, "song")}  ${Glyph.dot}  ${fmtTime(tr.sumOf { it.lengthMs })}", Pal.faint) },
                    onLong = { collectionActions(rich { add(key.second, Pal.purple) }, tr.map(::keyOf)) },
                ) { push(AlbumS(key.first, key.second)) }
            }
            out
        }
        is AlbumsS -> lib.albums.map { key ->
            val tr = lib.byAlbum[key].orEmpty()
            Row(
                key.second, Pal.purple, chevron = true, section = sec(key.second),
                sub = rich { add(key.first, Pal.cyan) },
                onLong = { collectionActions(rich { add(key.second, Pal.purple) }, tr.map(::keyOf)) },
            ) { push(AlbumS(key.first, key.second)) }
        }
        is AlbumS -> trackRows(lib.byAlbum[s.artist to s.album].orEmpty(), MODE_ALBUM)
        is ArtistSongsS -> trackRows(lib.byArtist[s.artist].orEmpty(), MODE_ALBUM)
        is SongsS -> trackRows(lib.byTitle, MODE_SONGS)
        is UpNextS -> upNextRows()
        is SettingsS -> settingsRows()
        is SearchS -> searchRows(s)
        is YtHistoryS -> ytRows(Yt.history(this), "No YouTube songs yet. Search for one in the bar above.")
        is ThemesS -> themeRows()
        is ActionsS -> s.build()
        else -> emptyList()
    }

    private fun rootRows(): List<Row> {
        val out = ArrayList<Row>()
        if (!hasAudio()) {
            out += Row(
                "Allow access to music", Pal.yellow,
                sub = rich { add("needed to find your music files", Pal.faint) },
            ) { requestAudio() }
        }
        curTrack()?.let { t ->
            out += Row(
                "Now Playing", Pal.claude, chevron = true,
                sub = rich { add(t.title, Pal.fg); add("  ${t.shownArtist}", Pal.cyan) },
            ) { push(NowS()) }
        }
        out += Row("Artists", Pal.cyan, right = "${lib.artists.size}", chevron = true) { push(ArtistsS()) }
        out += Row("Albums", Pal.purple, right = "${lib.albums.size}", chevron = true) { push(AlbumsS()) }
        out += Row("Songs", Pal.fg, right = "${lib.all.size}", chevron = true) { push(SongsS()) }
        out += Row("Shuffle Songs", Pal.green) {
            if (lib.all.isNotEmpty()) playIds(lib.all.map(::keyOf), -1, true)
        }
        val hist = Yt.history(this).size
        out += Row("YouTube History", Pal.red, right = if (hist > 0) "$hist" else null, chevron = true) { push(YtHistoryS()) }
        val c = ctl
        val upcoming = if (c != null && c.mediaItemCount > 0) c.mediaItemCount - c.currentMediaItemIndex - 1 else 0
        out += Row(
            "Up Next", Pal.pink, chevron = true,
            right = if (queued > 0) "$queued queued" else if (upcoming > 0) "$upcoming" else null,
            rightColor = if (queued > 0) Pal.pink else Pal.faint,
        ) { push(UpNextS()) }
        out += Row("Start Visualizer", Pal.blue, chevron = true,
            sub = rich { add("10 visualizers  ${Glyph.dot}  tap for full screen", Pal.faint) }) { push(VisS()) }
        out += Row("Settings", Pal.dim, chevron = true) { push(SettingsS()) }
        if (libLoaded && lib.all.isEmpty() && hasAudio()) {
            out += Row(
                "No music files found.", Pal.dim, enabled = false,
                sub = rich { add("Copy music onto the phone (e.g. the Music folder), or search YouTube above.", Pal.faint) },
            )
        }
        return out
    }

    private fun trackRows(tracks: List<Track>, mode: Int): List<Row> {
        val ids = tracks.map(::keyOf)
        val out = ArrayList<Row>(tracks.size + 1)
        if (tracks.size > 1) {
            out += Row(
                "Shuffle", Pal.green,
                sub = rich { add("${plural(tracks.size, "song")}  ${Glyph.dot}  ${fmtTime(tracks.sumOf { it.lengthMs })}", Pal.faint) },
            ) { playIds(ids, -1, true) }
        }
        tracks.forEachIndexed { i, t ->
            out += Row(
                t.title, Pal.fg,
                sub = if (mode == MODE_SONGS) rich {
                    add(t.shownArtist, Pal.cyan); add("  ${Glyph.dot}  ", Pal.faint); add(t.album, Pal.purple)
                } else if (t.trackArtist.isNotEmpty() && t.trackArtist != t.artist) rich {
                    add(t.trackArtist, Pal.cyan)
                } else null,
                right = fmtTime(t.lengthMs), rightColor = Pal.yellow,
                num = if (mode == MODE_ALBUM && t.track > 0) "${t.track}" else null,
                key = keyOf(t),
                section = if (mode == MODE_SONGS) sec(t.title) else null,
                onLong = { trackActions(t, ids, i) },
            ) { playIds(ids, i) }
        }
        return out
    }

    private fun ytRow(s: YtSong, ids: List<String>, i: Int): Row {
        val dl = downloading[s.key]
        return Row(
            s.title, Pal.fg,
            sub = rich {
                add("${Glyph.yt} ", Pal.red); add(s.artist.ifEmpty { "YouTube" }, Pal.pink)
                when {
                    dl != null -> add("  downloading ${(dl * 100).roundToInt()}%", Pal.green)
                    isDownloaded(s.key) -> add("  downloaded", Pal.green)
                }
            },
            right = fmtTime(s.lengthMs), rightColor = Pal.yellow, key = s.key,
            onLong = { ytActions(s, ids, i) },
        ) { playIds(ids, i) }
    }

    private fun ytRows(songs: List<YtSong>, empty: String): List<Row> {
        if (songs.isEmpty()) return listOf(Row(empty, Pal.dim, enabled = false))
        val ids = songs.map { it.key }
        return songs.mapIndexed { i, s -> ytRow(s, ids, i) }
    }

    private fun searchRows(s: SearchS): List<Row> {
        val out = ArrayList<Row>()
        if (s.local.isNotEmpty()) {
            out += Row("In your library", Pal.claude, enabled = false, right = "${s.local.size}")
            out += trackRows(s.local, MODE_SONGS).filter { it.key != null }
        }
        out += Row("On YouTube", Pal.red, enabled = false, right = s.yt?.size?.toString())
        val yt = s.yt
        when {
            yt == null -> out += Row("searching YouTube${Glyph.ell}", Pal.yellow, enabled = false)
            s.error != null -> out += Row(s.error!!, Pal.red, enabled = false)
            yt.isEmpty() -> out += Row("Nothing found", Pal.dim, enabled = false)
            else -> {
                val ids = yt.map { it.key }
                yt.forEachIndexed { i, song -> out += ytRow(song, ids, i) }
            }
        }
        return out
    }

    private fun upNextRows(): List<Row> {
        val c = ctl
        if (c == null || c.mediaItemCount == 0) return listOf(Row("Nothing playing", Pal.dim, enabled = false))
        val cur = c.currentMediaItemIndex
        val n = c.mediaItemCount
        val out = ArrayList<Row>()
        if (queued > 0) {
            out += Row("Clear queue", Pal.red, sub = rich { add(plural(queued, "queued song"), Pal.faint) }) {
                val cc = ctl ?: return@Row
                val cu = cc.currentMediaItemIndex
                cc.removeMediaItems(cu + 1, cu + 1 + queued)
                queued = 0
                save()
                rebuildRows()
            }
        }
        if (cur + 1 >= n) out += Row("End of the list", Pal.dim, enabled = false)
        for (i in cur + 1 until min(n, cur + 1 + 500)) {
            val id = c.getMediaItemAt(i).mediaId
            val t = track(id) ?: continue
            val isQueued = i <= cur + queued
            out += Row(
                t.title, Pal.fg, right = fmtTime(t.lengthMs), rightColor = Pal.yellow, key = id,
                sub = rich {
                    if (isQueued) add("queued  ", Pal.pink)
                    add(t.shownArtist, Pal.cyan); add("  ${Glyph.dot}  ", Pal.faint); add(t.album, if (id.startsWith("yt:")) Pal.red else Pal.purple)
                },
                onLong = { upNextActions(i, id, t) },
            ) {
                ctl?.let { cc -> cc.seekTo(i, 0); cc.play() }
            }
        }
        return out
    }

    private fun settingsRows(): List<Row> = listOf(
        Row(
            "Shuffle", Pal.fg, right = if (shuffle) "on" else "off",
            rightColor = if (shuffle) Pal.green else Pal.faint,
        ) { setShuffle(!shuffle); rebuildRows() },
        Row(
            "Repeat", Pal.fg, right = repeatName(),
            rightColor = if (repeatName() != "off") Pal.blue else Pal.faint,
        ) { cycleRepeat(); rebuildRows() },
        Row("Theme", Pal.claude, right = Pal.name, rightColor = Pal.claudeHi, chevron = true) { push(ThemesS()) },
        Row(
            "Background", Pal.purple, chevron = true,
            right = when { bgSetting() == null -> if (Pal.THEME_BACKGROUNDS[Pal.name] != null) "built-in" else "none"
                bgSetting() == "" -> "none"; else -> "yours" },
            sub = rich { add("picture and opacity", Pal.faint) },
        ) { push(BackgroundS()) },
        Row(
            "Rescan library", Pal.yellow,
            sub = rich { add("pick up new or removed songs", Pal.faint) },
        ) { scan(announce = true) },
        Row(
            "Downloads", Pal.green, enabled = false,
            sub = rich { add("YouTube songs are saved in Music/${Yt.FOLDER}", Pal.faint) },
        ),
        Row(
            "${plural(lib.all.size, "song")}  ${Glyph.dot}  ${plural(lib.artists.size, "artist")}  ${Glyph.dot}  ${plural(lib.albums.size, "album")}",
            Pal.dim, enabled = false,
        ),
        Row("Extras", Pal.pink, chevron = true, sub = rich { add("credits", Pal.faint) }) { push(ExtrasS()) },
        Row(
            "Muzakk Player ${BuildConfig.VERSION_NAME.removeSuffix(".0")}", Pal.faint, enabled = false,
            sub = rich { add("gapless playback  ${Glyph.dot}  YouTube  ${Glyph.dot}  visualizers", Pal.faint) },
        ),
    )

    private fun themeRows(): List<Row> = Pal.THEMES.map { name ->
        val on = name == Pal.name
        val sw = Pal.swatches(name)
        Row(
            (if (on) "${Glyph.on} " else "${Glyph.off} ") + name, if (on) Pal.claudeHi else Pal.fg,
            sub = rich {
                for (c in sw) add("██", c)
                if (Pal.THEME_BACKGROUNDS[name] != null) add("  with picture", Pal.faint)
            },
        ) {
            if (!on) {
                prefs.edit().putString("theme", name).putString("reopen", "themes").apply()
                recreate()
            }
        }
    }

    // ---- long-press menus ----------------------------------------------------- //
    private fun collectionActions(label: CharSequence, ids: List<String>) {
        push(ActionsS(label) {
            val out = ArrayList<Row>()
            out += Row("Play", Pal.green) { playIds(ids, if (shuffle) -1 else 0) }
            if (ids.size > 1) out += Row("Shuffle", Pal.green) { playIds(ids, -1, true) }
            out += Row("Play Next", Pal.pink) {
                enqueue(ids, true); pop(); flash("Playing next: ${plural(ids.size, "song")}", Pal.pink)
            }
            out += Row("Add to Up Next", Pal.pink) {
                enqueue(ids, false); pop(); flash("Queued ${plural(ids.size, "song")}", Pal.pink)
            }
            out
        })
    }

    private fun adjustRow(key: String, title: String) = Row(
        "Adjust preferences", Pal.blue, chevron = true,
        sub = rich {
            val p = Fx.preset(this@MainActivity, key)
            if (p != null) { add("${Glyph.on} ", Pal.yellow); add(p.summary(), Pal.faint) }
            else add("speed, reverb, pitch, bass, treble", Pal.faint)
        },
    ) { push(AdjustS(key, title)) }

    private fun trackActions(t: Track, ids: List<String>, i: Int) {
        val k = keyOf(t)
        push(ActionsS(rich { add(t.title, Pal.fg) }) {
            listOf(
                Row("Play", Pal.green) { playIds(ids, i) },
                Row("Play Next", Pal.pink) {
                    enqueue(listOf(k), true); pop(); flash("Playing next: ${t.title}", Pal.pink)
                },
                Row("Add to Up Next", Pal.pink) {
                    enqueue(listOf(k), false); pop(); flash("Queued: ${t.title}", Pal.pink)
                },
                adjustRow(k, t.title),
                Row("Go to Album", Pal.purple, sub = rich { add(t.album, Pal.faint) }, chevron = true) {
                    replaceTop(AlbumS(t.artist, t.album))
                },
                Row("Go to Artist", Pal.cyan, sub = rich { add(t.artist, Pal.faint) }, chevron = true) {
                    replaceTop(ArtistS(t.artist))
                },
            )
        })
    }

    private fun ytActions(s: YtSong, ids: List<String>, i: Int) {
        push(ActionsS(rich { add(s.title, Pal.fg) }) {
            val out = arrayListOf(
                Row("Play", Pal.green) { playIds(ids, i) },
                Row("Play Next", Pal.pink) {
                    enqueue(listOf(s.key), true); pop(); flash("Playing next: ${s.title}", Pal.pink)
                },
                Row("Add to Up Next", Pal.pink) {
                    enqueue(listOf(s.key), false); pop(); flash("Queued: ${s.title}", Pal.pink)
                },
                adjustRow(s.key, s.title),
            )
            when {
                s.key in downloading -> out += Row("Downloading${Glyph.ell}", Pal.green, enabled = false)
                isDownloaded(s.key) -> out += Row("Downloaded", Pal.green, enabled = false,
                    sub = rich { add("in Music/${Yt.FOLDER}", Pal.faint) })
                else -> out += Row("Download", Pal.green, sub = rich { add("to Music/${Yt.FOLDER}", Pal.faint) }) {
                    pop(); download(s)
                }
            }
            out
        })
    }

    private fun upNextActions(i: Int, id: String, t: Track) {
        push(ActionsS(rich { add(t.title, Pal.fg) }) {
            listOf(
                Row("Play Now", Pal.green) {
                    pop()
                    ctl?.let { c -> c.seekTo(i, 0); c.play() }
                },
                adjustRow(id, t.title),
                Row("Remove from Up Next", Pal.red) {
                    val c = ctl
                    if (c != null && i < c.mediaItemCount && c.getMediaItemAt(i).mediaId == id) {
                        if (i <= c.currentMediaItemIndex + queued) queued = max(0, queued - 1)
                        c.removeMediaItem(i)
                        save()
                    }
                    pop()
                },
            )
        })
    }

    // ======================================================================= //
    // Panels: adjust preferences, background, extras
    // ======================================================================= //
    private fun panelColumn() = LinearLayout(this).apply {
        orientation = LinearLayout.VERTICAL
        setPadding(dp(20), dp(14), dp(20), dp(20))
    }

    private fun textButton(label: String, color: Int, enabled: Boolean = true, onTap: () -> Unit) =
        text(15f, if (enabled) color else Pal.faint, bold = true).apply {
            this.text = label
            gravity = Gravity.CENTER
            setPadding(dp(16), dp(12), dp(16), dp(12))
            background = StateListDrawable().apply {
                addState(intArrayOf(android.R.attr.state_pressed), round(Pal.curBg, if (enabled) color else Pal.line))
                addState(intArrayOf(), round(Pal.btn, if (enabled) color else Pal.line))
            }
            isEnabled = enabled
            setOnClickListener { onTap() }
        }

    private fun round(fill: Int, stroke: Int) = GradientDrawable().apply {
        setColor(fill); cornerRadius = dp(6).toFloat(); setStroke(max(1, dp(1)), stroke)
    }

    private class FxDef(val name: String, val lo: Float, val hi: Float, val step: Float, val color: () -> Int)

    private val fxDefs = listOf(
        FxDef("speed", 0.3f, 2f, 0.05f) { Pal.cyan },
        FxDef("reverb", 0f, 2f, 0.1f) { Pal.purple },
        FxDef("pitch", -12f, 12f, 1f) { Pal.green },
        FxDef("bass", -12f, 12f, 1f) { Pal.yellow },
        FxDef("treble", -12f, 12f, 1f) { Pal.blue },
    )

    private fun FxValues.get(i: Int) = when (i) { 0 -> speed; 1 -> reverb; 2 -> pitch; 3 -> bass; else -> treble }
    private fun FxValues.with(i: Int, v: Float) = when (i) {
        0 -> copy(speed = v); 1 -> copy(reverb = v); 2 -> copy(pitch = v); 3 -> copy(bass = v); else -> copy(treble = v)
    }

    private fun fxText(i: Int, v: Float) = when (i) {
        0 -> "%.2fx".format(v)
        1 -> if (v == 0f) "off" else "${(v * 100).roundToInt()}%"
        2 -> if (v == 0f) "0" else "%+d".format(v.roundToInt())
        else -> if (v == 0f) "0 dB" else "%+d dB".format(v.roundToInt())
    }

    private val drafts = HashMap<String, FxValues>()

    /** "Adjust preferences": the song's speed, reverb, pitch, bass and treble. */
    private fun adjustPanel(s: AdjustS): View {
        val playing = curKey() == s.key
        val saved = Fx.preset(this, s.key)
        var v = drafts[s.key] ?: if (playing) Fx.current else (saved ?: FxValues())
        val col = panelColumn()
        col.addView(text(20f, Pal.white, bold = true).apply { text = s.label; maxLines = 2; ellipsize = TextUtils.TruncateAt.END })
        val note = text(13f, Pal.dim).apply {
            text = if (playing) "Playing now: changes are heard right away. Save keeps them for this song."
            else "Save keeps these for this song; it starts with them every time it plays."
        }
        col.addView(note, LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(6); bottomMargin = dp(10) })
        val state = text(14f, Pal.dim)
        val btns = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }

        fun refreshButtons() {
            val has = Fx.hasPreset(this, s.key)
            val savedNow = Fx.preset(this, s.key) ?: FxValues()
            state.text = when {
                has && v == savedNow -> rich { add("${Glyph.on} saved  ", Pal.yellow); add(v.summary(), Pal.faint) }
                !has && v.isDefault -> rich { add("${Glyph.off} defaults", Pal.faint) }
                else -> rich { add("${Glyph.off} not saved", Pal.claudeHi) }
            }
            btns.removeAllViews()
            val canSave = v != savedNow || (!has && !v.isDefault)
            btns.addView(textButton("Save", Pal.claude, canSave) {
                Fx.save(this, s.key, v)
                drafts.remove(s.key)
                flash(if (v.isDefault) "Preset removed" else "Preset saved: ${s.label}", Pal.yellow)
                refreshButtons()
            }, LinearLayout.LayoutParams(0, -2, 1f).apply { rightMargin = dp(8) })
            val canReset = has || !v.isDefault          // grayed out when already reset
            btns.addView(textButton("Reset", Pal.red, canReset) {
                Fx.forget(this, s.key)
                drafts.remove(s.key)
                v = FxValues()
                if (curKey() == s.key) Fx.apply(v)
                flash("Reset: ${s.label}", Pal.dim)
                render()
            }, LinearLayout.LayoutParams(0, -2, 1f).apply { leftMargin = dp(8) })
        }

        for ((i, d) in fxDefs.withIndex()) {
            val steps = ((d.hi - d.lo) / d.step).roundToInt()
            val label = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
            label.addView(text(15f, Pal.fg).apply { text = d.name }, LinearLayout.LayoutParams(0, -2, 1f))
            val value = text(15f, d.color(), bold = true).apply { text = fxText(i, v.get(i)) }
            label.addView(value)
            col.addView(label, LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(12) })
            val bar = SegBar(this, count = min(steps, 24), solid = d.color()).apply {
                barHeight = dp(16).toFloat()
                live = true
                set((v.get(i) - d.lo) / (d.hi - d.lo))
                onSeek = { f ->
                    val raw = d.lo + f * (d.hi - d.lo)
                    val nv = ((raw / d.step).roundToInt() * d.step).coerceIn(d.lo, d.hi)
                    if (nv != v.get(i)) {
                        v = v.with(i, (nv * 100).roundToInt() / 100f)
                        drafts[s.key] = v
                        value.text = fxText(i, v.get(i))
                        if (curKey() == s.key) Fx.apply(v)
                        refreshButtons()
                    }
                }
            }
            col.addView(bar, LinearLayout.LayoutParams(-1, dp(40)))
            bar.setOnLongClickListener { true }
        }
        col.addView(state, LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(16) })
        col.addView(btns, LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(12) })
        refreshButtons()
        return col
    }

    // ---- background picture ---------------------------------------------------- //
    /** null = the theme's built-in picture, "" = none, else our copy of the user's picture. */
    private fun bgSetting(): String? =
        if (prefs.contains("bg_${Pal.name}")) prefs.getString("bg_${Pal.name}", "") else null

    private fun bgDim(): Float = prefs.getFloat("bgdim_${Pal.name}", Pal.THEME_BG_DIM[Pal.name] ?: Pal.BG_DIM)

    private fun loadPicture(): Bitmap? = try {
        val set = bgSetting()
        val dm = resources.displayMetrics
        val o = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        fun open() = if (set == null) Pal.THEME_BACKGROUNDS[Pal.name]?.let { assets.open("backgrounds/$it") }
        else if (set.isEmpty()) null else File(set).takeIf { it.exists() }?.inputStream()
        open()?.use { BitmapFactory.decodeStream(it, null, o) }
        if (o.outWidth <= 0) null else {
            var sample = 1
            while (o.outWidth / (sample * 2) >= dm.widthPixels && o.outHeight / (sample * 2) >= dm.heightPixels) sample *= 2
            open()?.use { BitmapFactory.decodeStream(it, null, BitmapFactory.Options().apply { inSampleSize = sample }) }
        }
    } catch (e: Exception) {
        null
    }

    private fun setPicture(uri: Uri) {
        val app = applicationContext
        val theme = Pal.name
        io.execute {
            val path = try {
                val dm = resources.displayMetrics
                val o = BitmapFactory.Options().apply { inJustDecodeBounds = true }
                app.contentResolver.openInputStream(uri)?.use { BitmapFactory.decodeStream(it, null, o) }
                var sample = 1
                while (o.outWidth / (sample * 2) >= dm.widthPixels && o.outHeight / (sample * 2) >= dm.heightPixels) sample *= 2
                val bmp = app.contentResolver.openInputStream(uri)?.use {
                    BitmapFactory.decodeStream(it, null, BitmapFactory.Options().apply { inSampleSize = sample })
                } ?: throw IllegalStateException("unreadable picture")
                val f = File(app.filesDir, "bg_" + theme.replace(Regex("[^A-Za-z0-9]"), "_") + ".jpg")
                FileOutputStream(f).use { bmp.compress(Bitmap.CompressFormat.JPEG, 90, it) }
                f.absolutePath
            } catch (e: Exception) {
                null
            }
            ui.post {
                if (path == null) { flash("Could not use that picture", Pal.red); return@post }
                prefs.edit().putString("bg_$theme", path).putString("reopen", "background").apply()
                recreate()
            }
        }
    }

    private fun backgroundPanel(): View {
        val col = panelColumn()
        val set = bgSetting()
        val builtIn = Pal.THEME_BACKGROUNDS[Pal.name]
        val now = when { set == null && builtIn != null -> "the theme's built-in picture"; set == null || set == "" -> "no picture"; else -> "your picture" }
        col.addView(text(20f, Pal.white, bold = true).apply { text = "Background" })
        col.addView(text(13f, Pal.dim).apply { text = "For the ${Pal.name} theme: $now. Each theme keeps its own picture." },
            LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(6) })
        fun change(v: String?) {
            val e = prefs.edit()
            if (v == null) e.remove("bg_${Pal.name}") else e.putString("bg_${Pal.name}", v)
            e.putString("reopen", "background").apply()
            recreate()
        }
        col.addView(textButton("Choose picture${Glyph.ell}", Pal.claude) {
            pickPicture.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly))
        }, LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(18) })
        if (builtIn != null && set != null) col.addView(textButton("Built-in picture", Pal.blue) { change(null) },
            LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(10) })
        if (bgImage.drawable != null) col.addView(textButton("No picture", Pal.red) { change("") },
            LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(10) })
        if (bgImage.drawable != null) {
            val label = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
            label.addView(text(15f, Pal.fg).apply { text = "picture opacity" }, LinearLayout.LayoutParams(0, -2, 1f))
            val pct = text(15f, Pal.pink, bold = true).apply { text = "${((1 - bgDim()) * 100).roundToInt()}%" }
            label.addView(pct)
            col.addView(label, LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(24) })
            col.addView(text(12f, Pal.dim).apply { text = "over the theme's background colour" })
            val bar = SegBar(this, count = 20, solid = Pal.pink).apply {
                barHeight = dp(16).toFloat(); live = true
                set(1 - bgDim())
                onSeek = { f ->
                    val o = (f * 20).roundToInt() / 20f
                    bgImage.alpha = o
                    pct.text = "${(o * 100).roundToInt()}%"
                    prefs.edit().putFloat("bgdim_${Pal.name}", 1 - o).apply()
                }
            }
            col.addView(bar, LinearLayout.LayoutParams(-1, dp(44)).apply { topMargin = dp(6) })
        }
        return col
    }

    private fun extrasPanel(): View {
        val col = panelColumn()
        col.addView(text(20f, Pal.white, bold = true).apply { text = "Extras" })
        col.addView(text(17f, Pal.claudeHi, bold = true).apply { text = "Thank you, NewPipe team" },
            LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(20) })
        col.addView(text(14f, Pal.fg).apply {
            text = "Muzakk's YouTube search, streaming and downloads are built on NewPipeExtractor, " +
                "made by the NewPipe team and its contributors.\n\n" +
                "Thank you for your valuable work: years of keeping free, open-source access to " +
                "YouTube alive, and for sharing it so that apps like this one can exist."
            setLineSpacing(0f, 1.15f)
        }, LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(10) })
        col.addView(text(13f, Pal.cyan).apply { text = "newpipe.net  ${Glyph.dot}  github.com/TeamNewPipe" },
            LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(14) })
        col.addView(text(12f, Pal.dim).apply { text = "NewPipeExtractor is free software under the GNU GPL v3." },
            LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(6) })
        return col
    }

    // ======================================================================= //
    // Visualizer
    // ======================================================================= //
    private fun setFull(on: Boolean) {
        fullScreen = on
        for (v in chrome) v.visibility = if (on) View.GONE else View.VISIBLE
        visName.parent?.let { (it as View).visibility = if (on) View.GONE else View.VISIBLE }
        val wc = WindowInsetsControllerCompat(window, window.decorView)
        if (on) {
            wc.systemBarsBehavior = WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
            wc.hide(WindowInsetsCompat.Type.systemBars())
            root.setPadding(0, 0, 0, 0)
        } else {
            wc.show(WindowInsetsCompat.Type.systemBars())
            ViewCompat.requestApplyInsets(root)
        }
        mini.visibility = View.GONE
        if (!on) refreshMini()
        back.isEnabled = stack.size > 1 || on
    }

    // ======================================================================= //
    // Header / now playing / mini player
    // ======================================================================= //
    private fun crumb(s: Screen): CharSequence = when (s) {
        is ArtistsS -> rich { add("Artists", Pal.cyan) }
        is ArtistS -> rich { add(s.artist, Pal.cyan) }
        is AlbumsS -> rich { add("Albums", Pal.purple) }
        is AlbumS -> rich { add(s.artist, Pal.cyan); add(" › ", Pal.faint); add(s.album, Pal.purple) }
        is ArtistSongsS -> rich { add(s.artist, Pal.cyan); add(" › ", Pal.faint); add("All Songs", Pal.claude) }
        is SongsS -> rich { add("Songs", Pal.fg) }
        is UpNextS -> rich { add("Up Next", Pal.pink) }
        is SettingsS -> rich { add("Settings", Pal.dim) }
        is NowS -> rich { add("Now Playing", Pal.claude) }
        is SearchS -> rich { add("play ", Pal.purple); add(s.query, Pal.fg) }
        is YtHistoryS -> rich { add("YouTube History", Pal.red) }
        is ThemesS -> rich { add("Settings", Pal.dim); add(" › ", Pal.faint); add("Theme", Pal.claude) }
        is BackgroundS -> rich { add("Settings", Pal.dim); add(" › ", Pal.faint); add("Background", Pal.purple) }
        is ExtrasS -> rich { add("Settings", Pal.dim); add(" › ", Pal.faint); add("Extras", Pal.pink) }
        is AdjustS -> rich { add("Adjust preferences", Pal.blue) }
        is VisS -> rich { add("Visualizer", Pal.blue) }
        is ActionsS -> s.label
        else -> ""
    }

    private fun updateHeader() {
        if (System.currentTimeMillis() < flashUntil) return
        val s = stack.lastOrNull() ?: return
        headText.text = if (s is RootS) rich {
            add("Muzakk Player", Pal.claude, bold = true)
            add("  ${Glyph.sep}  ", Pal.faint)
            add(plural(lib.all.size, "song"), Pal.dim)
            if (scanning) add("  scanning${Glyph.ell}", Pal.yellow)
            dlLabel()?.let { add("  $it", Pal.green) }
        } else rich {
            add("‹ ", Pal.claude, bold = true, scale = 1.25f)
            raw(crumb(s))
            if (s !is AdjustS) dlLabel()?.let { add("  $it", Pal.green) }
        }
    }

    private fun dlLabel(): String? {
        if (downloading.isEmpty()) return null
        val f = downloading.values.average()
        return "${Glyph.on} dl ${(f * 100).roundToInt()}%"
    }

    private fun flash(msg: String, color: Int) {
        headText.text = rich { add("${Glyph.on} ", color); add(msg, Pal.fg) }
        flashUntil = System.currentTimeMillis() + 2200
        ui.postDelayed({ if (System.currentTimeMillis() >= flashUntil) updateHeader() }, 2300)
    }

    private fun refreshNow() {
        if (!::nowBox.isInitialized || nowBox.visibility != View.VISIBLE) return
        val c = ctl
        val t = curTrack()
        val st = playState()
        nowStar.mode = when (st) {
            1 -> StarView.Mode.PLAY
            2 -> StarView.Mode.PAUSE
            else -> StarView.Mode.IDLE
        }
        when (st) {
            1 -> setIf(nowVerb, rich { add("$verb${Glyph.ell}", Pal.claude) })
            2 -> setIf(nowVerb, rich { add("paused", Pal.yellow) })
            else -> setIf(nowVerb, rich { add("not playing", Pal.dim) })
        }
        if (t == null || c == null) {
            setIf(nowTitle, "Nothing playing"); nowTitle.setTextColor(Pal.dim)
            setIf(nowArtist, "Pick a song from the menu or search above."); nowArtist.setTextColor(Pal.faint)
            setIf(nowAlbum, "")
            setIf(nowCount, "")
            setIf(nowLen, "0:00")
        } else {
            val yt = curKey()?.startsWith("yt:") == true
            setIf(nowTitle, t.title); nowTitle.setTextColor(Pal.white)
            setIf(nowArtist, t.shownArtist); nowArtist.setTextColor(if (yt) Pal.pink else Pal.cyan)
            setIf(nowAlbum, if (yt) "${Glyph.yt} YouTube" else t.album); nowAlbum.setTextColor(if (yt) Pal.red else Pal.purple)
            setIf(nowCount, rich {
                add("${c.currentMediaItemIndex + 1} of ${c.mediaItemCount}", Pal.faint)
                if (queued > 0) add("   ${Glyph.sep}  $queued queued", Pal.pink)
            })
            setIf(nowLen, fmtTime(if (t.lengthMs > 0) t.lengthMs else max(0L, c.duration)))
        }
        btnPlay.playing = st == 1
        setIf(nowShuffle, rich {
            val col = if (shuffle) Pal.green else Pal.faint
            add(if (shuffle) Glyph.on else Glyph.off, col); add(" shuffle", col)
        })
        setIf(nowRepeat, rich {
            val r = repeatName()
            add("repeat ", if (r != "off") Pal.dim else Pal.faint)
            add(r, if (r != "off") Pal.blue else Pal.faint, bold = r != "off")
        })
        setIf(nowFx, rich {
            val k = curKey()
            val v = Fx.current
            if (k != null && Fx.hasPreset(this@MainActivity, k)) add("${Glyph.on} ", Pal.yellow)
            add(if (v.isDefault) "adjust preferences" else v.summary(), if (v.isDefault) Pal.blue else Pal.dim)
        })
        val next = c?.nextMediaItemIndex ?: C.INDEX_UNSET
        val nt = if (next != C.INDEX_UNSET && st != 0) trackAt(next) else null
        setIf(nowUpNext, if (nt == null) "" else rich {
            add("up next  ", Pal.dim)
            add(nt.title, Pal.fg)
            add("  ${nt.shownArtist}", Pal.cyan)
            if (queued > 0 && next == c!!.currentMediaItemIndex + 1) add("  [queue $queued]", Pal.yellow)
        })
        updateProgress()
    }

    private fun refreshMini() {
        if (!::mini.isInitialized) return
        val t = curTrack()
        val s = stack.last()
        val show = t != null && s !is NowS && s !is VisS && !fullScreen
        mini.visibility = if (show) View.VISIBLE else View.GONE
        if (!show || t == null) return
        setIf(miniText, rich {
            add(t.title, Pal.white, bold = true)
            add("  ${t.shownArtist}", Pal.cyan)
        })
        val st = playState()
        miniBtn.playing = st == 1
        miniStar.mode = when (st) {
            1 -> StarView.Mode.PLAY
            2 -> StarView.Mode.PAUSE
            else -> StarView.Mode.IDLE
        }
    }

    /** Set text only when it changed (avoids a relayout every spinner tick). */
    private fun setIf(v: TextView, s: CharSequence) {
        if (v.text.toString() != s.toString() || (s is android.text.Spanned && !sameSpans(v.text, s))) v.text = s
    }

    private fun sameSpans(a: CharSequence, b: CharSequence): Boolean {
        if (a !is android.text.Spanned || b !is android.text.Spanned) return false
        val sa = a.getSpans(0, a.length, android.text.style.ForegroundColorSpan::class.java)
        val sb = b.getSpans(0, b.length, android.text.style.ForegroundColorSpan::class.java)
        if (sa.size != sb.size) return false
        for (i in sa.indices) {
            if (sa[i].foregroundColor != sb[i].foregroundColor ||
                a.getSpanStart(sa[i]) != b.getSpanStart(sb[i])
            ) return false
        }
        return true
    }

    private fun updateProgress() {
        val c = ctl
        val t = curTrack()
        val dur = if (t != null && t.lengthMs > 0) t.lengthMs else max(1L, c?.duration ?: 1L)
        val pos = if (c != null && t != null) c.currentPosition else 0L
        val frac = (pos.toFloat() / max(1L, dur)).coerceIn(0f, 1f)
        if (nowBox.visibility == View.VISIBLE) {
            if (nowSeek.dragging) setIf(nowPos, fmtTime((nowSeek.fraction * dur).toLong()))
            else {
                nowSeek.set(frac)
                setIf(nowPos, fmtTime(pos))
            }
            val mx = audio.getStreamMaxVolume(AudioManager.STREAM_MUSIC)
            val v = audio.getStreamVolume(AudioManager.STREAM_MUSIC)
            volBar.set(v.toFloat() / max(1, mx))
            setIf(volPct, " ${(100f * v / max(1, mx)).roundToInt()}%")
        }
        if (mini.visibility == View.VISIBLE) miniBar.set(frac)
    }

    private val tick = object : Runnable {
        override fun run() {
            if (!started) return
            frame++
            if (playState() == 1) {
                if (nowBox.visibility == View.VISIBLE) nowStar.frame = frame
                if (mini.visibility == View.VISIBLE) miniStar.frame = frame
            }
            updateProgress()
            ui.postDelayed(this, 120)
        }
    }

    // ======================================================================= //
    // Views
    // ======================================================================= //
    private fun dp(v: Float): Int = (v * resources.displayMetrics.density + 0.5f).toInt()
    private fun dp(v: Int): Int = dp(v.toFloat())

    private fun text(sp: Float, color: Int, bold: Boolean = false) = TextView(this).apply {
        textSize = sp
        setTextColor(color)
        typeface = if (bold) MONO_BOLD else MONO
    }

    private fun TextView.oneLine() = apply {
        isSingleLine = true
        ellipsize = TextUtils.TruncateAt.END
    }

    private fun rule() = View(this).apply {
        setBackgroundColor(Pal.line)
        layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, max(1, dp(0.75f)))
    }

    private fun pressable(base: Int = Color.TRANSPARENT) = StateListDrawable().apply {
        addState(intArrayOf(android.R.attr.state_pressed), ColorDrawable(Pal.curBg))
        addState(intArrayOf(), ColorDrawable(base))
    }

    private fun screenHeight(): Int = if (Build.VERSION.SDK_INT >= 30) {
        windowManager.currentWindowMetrics.bounds.height()
    } else {
        val m = DisplayMetrics()
        @Suppress("DEPRECATION") windowManager.defaultDisplay.getRealMetrics(m)
        m.heightPixels
    }

    private fun build(picture: Bitmap?) {
        val MATCH = ViewGroup.LayoutParams.MATCH_PARENT
        val WRAP = ViewGroup.LayoutParams.WRAP_CONTENT
        // the theme colour, the picture over it (opacity), the player on top
        frameRoot = FrameLayout(this).apply { setBackgroundColor(Pal.bg) }
        bgImage = ImageView(this).apply {
            scaleType = ImageView.ScaleType.CENTER_CROP
            if (picture != null) setImageBitmap(picture)
            alpha = 1 - bgDim()
        }
        frameRoot.addView(bgImage, FrameLayout.LayoutParams(MATCH, MATCH))
        root = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        frameRoot.addView(root, FrameLayout.LayoutParams(MATCH, MATCH))

        // header: ✻ + title / breadcrumb; tapping it goes back
        head = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            minimumHeight = dp(54)
            setPadding(dp(14), dp(6), dp(14), dp(6))
            background = pressable()
            setOnClickListener { pop() }
        }
        headStar = StarView(this)
        head.addView(headStar, LinearLayout.LayoutParams(dp(22), dp(22)))
        headText = text(16f, Pal.fg).oneLine()
        head.addView(headText, LinearLayout.LayoutParams(0, WRAP, 1f).apply { leftMargin = dp(10) })
        root.addView(head, LinearLayout.LayoutParams(MATCH, WRAP))
        val r1 = rule(); root.addView(r1)

        // 1.5: the command bar (always /play: library first, else YouTube) + voice search
        cmdBar = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(dp(10), dp(6), dp(6), dp(6))
        }
        val box = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            background = round(Pal.panel, Pal.claude)
            setPadding(dp(10), 0, dp(4), 0)
        }
        box.addView(text(16f, Pal.claude, bold = true).apply { text = "❯" })
        cmdEdit = EditText(this).apply {
            textSize = 15f
            typeface = MONO
            setTextColor(Pal.fg)
            setHintTextColor(Pal.faint)
            hint = "play a song, artist or album${Glyph.ell}"
            background = null
            isSingleLine = true
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_AUTO_CORRECT
            imeOptions = EditorInfo.IME_ACTION_SEARCH
            setPadding(dp(10), dp(10), dp(6), dp(10))
            setOnEditorActionListener { _, id, ev ->
                if (id == EditorInfo.IME_ACTION_SEARCH || id == EditorInfo.IME_ACTION_DONE ||
                    (ev != null && ev.keyCode == KeyEvent.KEYCODE_ENTER && ev.action == KeyEvent.ACTION_DOWN)
                ) {
                    runQuery(text.toString()); true
                } else false
            }
        }
        box.addView(cmdEdit, LinearLayout.LayoutParams(0, WRAP, 1f))
        cmdBar.addView(box, LinearLayout.LayoutParams(0, WRAP, 1f))
        mic = MicButton(this).apply { setOnClickListener { startVoice() } }
        cmdBar.addView(mic, LinearLayout.LayoutParams(dp(48), dp(48)).apply { leftMargin = dp(4) })
        root.addView(cmdBar, LinearLayout.LayoutParams(MATCH, WRAP))
        val r2 = rule(); root.addView(r2)

        // content: menu list, now playing, a panel, or the visualizer
        val content = FrameLayout(this)
        list = ListView(this).apply {
            divider = null
            selector = ColorDrawable(Color.TRANSPARENT)
            isVerticalScrollBarEnabled = false
            cacheColorHint = Color.TRANSPARENT
            setOnItemClickListener { _, _, p, _ -> rows.getOrNull(p)?.onTap?.invoke() }
            setOnItemLongClickListener { _, _, p, _ ->
                val f = rows.getOrNull(p)?.onLong
                if (f != null) { f(); true } else false
            }
        }
        content.addView(list, FrameLayout.LayoutParams(MATCH, MATCH))
        nowBox = buildNow()
        content.addView(nowBox, FrameLayout.LayoutParams(MATCH, MATCH))
        panel = ScrollView(this).apply { visibility = View.GONE; isFillViewport = true }
        content.addView(panel, FrameLayout.LayoutParams(MATCH, MATCH))
        visBox = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; visibility = View.GONE }
        visView = VisualizerView(this).apply {
            select(prefs.getInt("visualizer", 0))
            song = { curTrack()?.let { "${it.title}  ${Glyph.dot}  ${it.shownArtist}" } ?: "Nothing playing" }
            onTap = { setFull(!fullScreen) }
            onChange = { i -> prefs.edit().putInt("visualizer", i).apply(); if (::visName.isInitialized) visName.text = name }
        }
        visBox.addView(visView, LinearLayout.LayoutParams(MATCH, 0, 1f))
        val vbar = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setBackgroundColor(Pal.bg)
            setPadding(dp(8), dp(4), dp(8), dp(4))
        }
        fun arrow(t: String, d: Int) = text(22f, Pal.claude, bold = true).apply {
            text = t; gravity = Gravity.CENTER; setPadding(dp(14), dp(8), dp(14), dp(8))
            background = pressable(); setOnClickListener { visView.select(visView.index + d) }
        }
        vbar.addView(arrow("‹", -1))
        visName = text(15f, Pal.white, bold = true).apply { gravity = Gravity.CENTER }.oneLine()
        vbar.addView(visName, LinearLayout.LayoutParams(0, WRAP, 1f))
        vbar.addView(arrow("›", 1))
        vbar.addView(text(14f, Pal.green, bold = true).apply {
            text = "full screen"; setPadding(dp(12), dp(10), dp(8), dp(10))
            background = pressable(); setOnClickListener { setFull(true) }
        })
        visBox.addView(vbar, LinearLayout.LayoutParams(MATCH, WRAP))
        content.addView(visBox, FrameLayout.LayoutParams(MATCH, MATCH))
        root.addView(content, LinearLayout.LayoutParams(MATCH, 0, 1f))

        // mini player (shown on menu screens while something is loaded)
        mini = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setBackgroundColor(Pal.bg) }
        mini.addView(rule())
        val mrow = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(dp(14), dp(2), dp(4), dp(2))
            background = pressable()
            setOnClickListener {
                saveScroll()
                while (stack.last() is ActionsS) stack.removeAt(stack.lastIndex)
                push(NowS())
            }
        }
        miniStar = StarView(this)
        mrow.addView(miniStar, LinearLayout.LayoutParams(dp(20), dp(20)))
        miniText = text(15f, Pal.fg).oneLine()
        mrow.addView(miniText, LinearLayout.LayoutParams(0, WRAP, 1f).apply { leftMargin = dp(10) })
        miniBtn = CtlButton(this, CtlButton.PLAY).apply { setOnClickListener { togglePlay() } }
        mrow.addView(miniBtn, LinearLayout.LayoutParams(dp(56), dp(56)))
        mini.addView(mrow, LinearLayout.LayoutParams(MATCH, WRAP))
        miniBar = SegBar(this).apply { isEnabled = false }
        mini.addView(miniBar, LinearLayout.LayoutParams(MATCH, dp(4)).apply {
            leftMargin = dp(14); rightMargin = dp(14); bottomMargin = dp(8)
        })
        root.addView(mini, LinearLayout.LayoutParams(MATCH, WRAP))

        // the bottom eighth of the screen stays empty for the system's 3-button bar
        val r3 = rule(); root.addView(r3)
        spacer = View(this)
        root.addView(spacer, LinearLayout.LayoutParams(MATCH, screenHeight() / 8))
        chrome.addAll(listOf(head, r1, cmdBar, r2, r3, spacer))

        ViewCompat.setOnApplyWindowInsetsListener(root) { v, ins ->
            if (fullScreen) {
                v.setPadding(0, 0, 0, 0)
            } else {
                val bars = ins.getInsets(WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout())
                v.setPadding(bars.left, bars.top, bars.right, 0)
                spacer.layoutParams.height = max(screenHeight() / 8, bars.bottom)
                spacer.requestLayout()
            }
            WindowInsetsCompat.CONSUMED
        }
    }

    private fun buildNow(): LinearLayout {
        val MATCH = ViewGroup.LayoutParams.MATCH_PARENT
        val WRAP = ViewGroup.LayoutParams.WRAP_CONTENT
        val v = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(20), dp(14), dp(20), dp(10))
            visibility = View.GONE
        }
        nowCount = text(13f, Pal.faint).oneLine()
        v.addView(nowCount)

        val verbRow = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        nowStar = StarView(this)
        verbRow.addView(nowStar, LinearLayout.LayoutParams(dp(30), dp(30)))
        nowVerb = text(17f, Pal.claude).oneLine()
        verbRow.addView(nowVerb, LinearLayout.LayoutParams(WRAP, WRAP).apply { leftMargin = dp(12) })
        v.addView(verbRow, LinearLayout.LayoutParams(MATCH, WRAP).apply { topMargin = dp(14) })

        nowTitle = text(24f, Pal.white, bold = true).apply { maxLines = 3; ellipsize = TextUtils.TruncateAt.END }
        v.addView(nowTitle, LinearLayout.LayoutParams(MATCH, WRAP).apply { topMargin = dp(18) })
        nowArtist = text(18f, Pal.cyan).apply { maxLines = 2; ellipsize = TextUtils.TruncateAt.END }
        v.addView(nowArtist, LinearLayout.LayoutParams(MATCH, WRAP).apply { topMargin = dp(10) })
        nowAlbum = text(16f, Pal.purple).apply { maxLines = 2; ellipsize = TextUtils.TruncateAt.END }
        v.addView(nowAlbum, LinearLayout.LayoutParams(MATCH, WRAP).apply { topMargin = dp(4) })

        v.addView(View(this), LinearLayout.LayoutParams(MATCH, 0, 1f))

        nowSeek = SegBar(this).apply {
            barHeight = dp(14).toFloat()
            onSeek = { f ->
                val c = ctl
                val t = curTrack()
                if (c != null && t != null) {
                    val dur = if (t.lengthMs > 0) t.lengthMs else c.duration
                    c.seekTo((f * dur).toLong().coerceAtLeast(0L))
                }
            }
        }
        v.addView(nowSeek, LinearLayout.LayoutParams(MATCH, dp(40)))
        val times = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        nowPos = text(13f, Pal.yellow)
        times.addView(nowPos, LinearLayout.LayoutParams(0, WRAP, 1f))
        nowLen = text(13f, Pal.dim).apply { gravity = Gravity.END }
        times.addView(nowLen, LinearLayout.LayoutParams(WRAP, WRAP))
        v.addView(times, LinearLayout.LayoutParams(MATCH, WRAP))

        val ctls = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        val prev = CtlButton(this, CtlButton.PREV).apply { setOnClickListener { ctl?.seekToPrevious() } }
        btnPlay = CtlButton(this, CtlButton.PLAY).apply { setOnClickListener { togglePlay() } }
        val next = CtlButton(this, CtlButton.NEXT).apply { setOnClickListener { ctl?.seekToNext() } }
        for (b in listOf(prev, btnPlay, next)) ctls.addView(b, LinearLayout.LayoutParams(0, dp(88), 1f))
        v.addView(ctls, LinearLayout.LayoutParams(MATCH, WRAP).apply { topMargin = dp(4) })

        val status = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        nowShuffle = text(15f, Pal.faint).apply {
            setPadding(dp(4), dp(10), dp(4), dp(10))
            background = pressable()
            setOnClickListener { setShuffle(!shuffle) }
        }
        status.addView(nowShuffle, LinearLayout.LayoutParams(WRAP, WRAP))
        status.addView(View(this), LinearLayout.LayoutParams(0, 1, 1f))
        nowRepeat = text(15f, Pal.faint).apply {
            setPadding(dp(4), dp(10), dp(4), dp(10))
            background = pressable()
            setOnClickListener { cycleRepeat() }
        }
        status.addView(nowRepeat, LinearLayout.LayoutParams(WRAP, WRAP))
        v.addView(status, LinearLayout.LayoutParams(MATCH, WRAP))

        // 1.5: the song's preferences (tap to adjust) and the visualizer
        val fxRow = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
        nowFx = text(13f, Pal.blue).oneLine().apply {
            setPadding(dp(4), dp(10), dp(4), dp(10))
            background = pressable()
            setOnClickListener {
                val k = curKey() ?: return@setOnClickListener
                push(AdjustS(k, curTrack()?.title ?: ""))
            }
        }
        fxRow.addView(nowFx, LinearLayout.LayoutParams(0, WRAP, 1f))
        fxRow.addView(text(13f, Pal.green, bold = true).apply {
            text = "visualizer"
            setPadding(dp(10), dp(10), dp(4), dp(10))
            background = pressable()
            setOnClickListener { push(VisS()) }
        })
        v.addView(fxRow, LinearLayout.LayoutParams(MATCH, WRAP))

        val vol = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        vol.addView(text(15f, Pal.dim).apply { text = "vol " ; setPadding(dp(4), 0, dp(6), 0) })
        volBar = SegBar(this, count = 10, solid = Pal.pink).apply {
            barHeight = dp(14).toFloat()
            live = true
            onSeek = { f ->
                val mx = audio.getStreamMaxVolume(AudioManager.STREAM_MUSIC)
                audio.setStreamVolume(AudioManager.STREAM_MUSIC, (f * mx).roundToInt(), 0)
                setIf(volPct, " ${(f * 100).roundToInt()}%")
            }
        }
        vol.addView(volBar, LinearLayout.LayoutParams(0, dp(40), 1f))
        volPct = text(15f, Pal.pink).apply { minWidth = dp(52); gravity = Gravity.END }
        vol.addView(volPct, LinearLayout.LayoutParams(WRAP, WRAP))
        v.addView(vol, LinearLayout.LayoutParams(MATCH, WRAP))

        nowUpNext = text(13f, Pal.dim).oneLine()
        v.addView(nowUpNext, LinearLayout.LayoutParams(MATCH, WRAP).apply { topMargin = dp(6) })
        return v
    }

    // ---- list rows -------------------------------------------------------------- //
    private class Holder(
        val mark: TextView, val num: TextView, val title: TextView, val sub: TextView,
        val right: TextView, val chev: TextView,
        val bgNormal: StateListDrawable, val bgPlaying: StateListDrawable,
    )

    private fun makeRow(): View {
        val WRAP = ViewGroup.LayoutParams.WRAP_CONTENT
        val r = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            minimumHeight = dp(60)
            setPadding(dp(8), dp(8), dp(14), dp(8))
            layoutParams = AbsListView.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, WRAP)
        }
        val mark = text(15f, Pal.claude).apply { gravity = Gravity.CENTER }
        r.addView(mark, LinearLayout.LayoutParams(dp(22), WRAP))
        val num = text(13f, Pal.faint).apply { gravity = Gravity.END; setPadding(0, 0, dp(10), 0) }
        r.addView(num, LinearLayout.LayoutParams(dp(36), WRAP))
        val col = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        val title = text(16f, Pal.fg).oneLine()
        val sub = text(13f, Pal.dim).oneLine()
        col.addView(title)
        col.addView(sub, LinearLayout.LayoutParams(WRAP, WRAP).apply { topMargin = dp(3) })
        r.addView(col, LinearLayout.LayoutParams(0, WRAP, 1f))
        val right = text(13f, Pal.yellow).apply { setPadding(dp(10), 0, 0, 0) }
        r.addView(right)
        val chev = text(20f, Pal.faint).apply { text = "›"; setPadding(dp(10), 0, 0, 0) }
        r.addView(chev)
        r.tag = Holder(mark, num, title, sub, right, chev, pressable(), pressable(Pal.playBg))
        return r
    }

    private inner class RowAdapter(private val items: List<Row>) : BaseAdapter(), SectionIndexer {
        private val secs: Array<Any>
        private val secStart: IntArray
        private val rowSec = IntArray(items.size)

        init {
            val s = ArrayList<Any>()
            val st = ArrayList<Int>()
            items.forEachIndexed { i, r ->
                val k = r.section
                if (k != null && (s.isEmpty() || s.last() != k)) {
                    s += k; st += i
                }
                rowSec[i] = max(0, s.size - 1)
            }
            secs = s.toTypedArray()
            secStart = st.toIntArray()
        }

        override fun getCount() = items.size
        override fun getItem(position: Int) = items[position]
        override fun getItemId(position: Int) = position.toLong()
        override fun isEnabled(position: Int) = items[position].enabled
        override fun areAllItemsEnabled() = false

        override fun getSections(): Array<Any> = secs
        override fun getPositionForSection(i: Int) =
            if (secStart.isEmpty()) 0 else secStart[i.coerceIn(0, secStart.size - 1)]
        override fun getSectionForPosition(p: Int) =
            if (rowSec.isEmpty()) 0 else rowSec[p.coerceIn(0, rowSec.size - 1)]

        override fun getView(position: Int, convertView: View?, parent: ViewGroup?): View {
            val v = convertView ?: makeRow()
            val h = v.tag as Holder
            val r = items[position]
            val playing = r.key != null && r.key == curKey()
            val preset = r.key != null && Fx.hasPreset(this@MainActivity, r.key)
            h.mark.text = if (playing) Glyph.note else if (preset) Glyph.on else ""
            h.mark.setTextColor(if (playing) Pal.claude else Pal.yellow)
            h.num.visibility = if (r.num != null) View.VISIBLE else View.GONE
            h.num.text = r.num ?: ""
            h.title.text = r.title
            h.title.setTextColor(if (playing) Pal.claudeHi else r.color)
            h.title.typeface = if (playing) MONO_BOLD else MONO
            h.sub.visibility = if (r.sub != null) View.VISIBLE else View.GONE
            h.sub.text = r.sub ?: ""
            h.right.visibility = if (r.right != null) View.VISIBLE else View.GONE
            h.right.text = r.right ?: ""
            h.right.setTextColor(r.rightColor)
            h.chev.visibility = if (r.chevron) View.VISIBLE else View.GONE
            v.background = if (playing) h.bgPlaying else h.bgNormal
            return v
        }
    }

    @Suppress("unused")
    private fun ctx(): Context = this
}
