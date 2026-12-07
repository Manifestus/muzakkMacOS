package com.muzakk.player

import android.Manifest
import android.content.ComponentName
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Color
import android.graphics.drawable.ColorDrawable
import android.graphics.drawable.StateListDrawable
import android.media.AudioManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.provider.Settings
import android.text.TextUtils
import android.util.DisplayMetrics
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.AbsListView
import android.widget.BaseAdapter
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.ListView
import android.widget.SectionIndexer
import android.widget.TextView
import androidx.activity.ComponentActivity
import androidx.activity.OnBackPressedCallback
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

class Row(
    val title: String,
    val color: Int,
    val sub: CharSequence? = null,
    val right: String? = null,
    val rightColor: Int = Pal.faint,
    val chevron: Boolean = false,
    val num: String? = null,
    val trackId: Long = -1,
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
    private val prefs by lazy { getSharedPreferences("muzakk", MODE_PRIVATE) }
    private val audio by lazy { getSystemService(AUDIO_SERVICE) as AudioManager }

    private var future: ListenableFuture<MediaController>? = null
    private var ctl: MediaController? = null

    private var lib = Lib(emptyMap())
    private var libLoaded = false
    private var scanning = false

    private var shuffle = false
    private var order: List<Long> = emptyList()   // un-shuffled play context
    private var queued = 0                         // user-queued items right after current
    private var lastIndex = -1
    private var verb = VERBS.random()
    private var frame = 0
    private var flashUntil = 0L
    private var started = false

    private val stack = ArrayList<Screen>()
    private var rows: List<Row> = emptyList()

    // views
    private lateinit var root: LinearLayout
    private lateinit var headStar: StarView
    private lateinit var headText: TextView
    private lateinit var list: ListView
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
    private lateinit var volBar: SegBar
    private lateinit var volPct: TextView
    private lateinit var nowUpNext: TextView
    private lateinit var mini: LinearLayout
    private lateinit var miniStar: StarView
    private lateinit var miniText: TextView
    private lateinit var miniBtn: CtlButton
    private lateinit var miniBar: SegBar
    private lateinit var spacer: View

    private val audioPerm =
        if (Build.VERSION.SDK_INT >= 33) Manifest.permission.READ_MEDIA_AUDIO
        else Manifest.permission.READ_EXTERNAL_STORAGE

    private val permLauncher =
        registerForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) {
            if (hasAudio()) scan()
            rebuildRows()
        }

    private val back = object : OnBackPressedCallback(false) {
        override fun handleOnBackPressed() = pop()
    }

    // ======================================================================= //
    // Lifecycle
    // ======================================================================= //
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        WindowCompat.setDecorFitsSystemWindows(window, false)
        @Suppress("DEPRECATION")
        run {
            window.statusBarColor = Color.TRANSPARENT
            window.navigationBarColor = Color.TRANSPARENT
        }
        if (Build.VERSION.SDK_INT >= 29) window.isNavigationBarContrastEnforced = false
        WindowInsetsControllerCompat(window, window.decorView).apply {
            isAppearanceLightStatusBars = false
            isAppearanceLightNavigationBars = false
        }

        shuffle = prefs.getBoolean("shuffle", false)
        order = ids(prefs.getString("order", ""))
        queued = prefs.getInt("queued", 0)

        build()
        setContentView(root)
        onBackPressedDispatcher.addCallback(this, back)
        stack += RootS()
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
    }

    override fun onStop() {
        save()
        started = false
        ui.removeCallbacks(tick)
        future?.let { MediaController.releaseFuture(it) }
        future = null
        ctl = null
        super.onStop()
    }

    override fun onDestroy() {
        io.shutdown()
        super.onDestroy()
    }

    private fun granted(p: String) =
        ContextCompat.checkSelfPermission(this, p) == PackageManager.PERMISSION_GRANTED

    private fun hasAudio() = granted(audioPerm)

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
        val saved = ids(prefs.getString("queue", "")).filter { it in lib.tracks }
        if (saved.isEmpty()) return
        val idx = saved.indexOf(prefs.getLong("curId", -1))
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
            e.putString("queue", timeline().joinToString(","))
                .putLong("curId", curId())
                .putLong("pos", c.currentPosition)
                .putInt("repeat", c.repeatMode)
        }
        e.apply()
    }

    private fun ids(s: String?): List<Long> =
        s?.split(',')?.mapNotNull { it.toLongOrNull() } ?: emptyList()

    private fun timeline(): List<Long> {
        val c = ctl ?: return emptyList()
        return (0 until c.mediaItemCount).mapNotNull { c.getMediaItemAt(it).mediaId.toLongOrNull() }
    }

    private fun curId(): Long = ctl?.currentMediaItem?.mediaId?.toLongOrNull() ?: -1

    private fun curTrack(): Track? {
        val c = ctl ?: return null
        val item = c.currentMediaItem ?: return null
        item.mediaId.toLongOrNull()?.let { id -> lib.tracks[id]?.let { return it } }
        val m = item.mediaMetadata
        return Track(
            -1, m.title?.toString() ?: "", m.albumArtist?.toString() ?: m.artist?.toString() ?: "",
            m.artist?.toString() ?: "", m.albumTitle?.toString() ?: "", 0, 0, max(0L, c.duration),
        )
    }

    private fun trackAt(i: Int): Track? {
        val c = ctl ?: return null
        if (i < 0 || i >= c.mediaItemCount) return null
        return c.getMediaItemAt(i).mediaId.toLongOrNull()?.let { lib.tracks[it] }
    }

    private fun item(id: Long): MediaItem {
        val t = lib.tracks[id]
        val meta = MediaMetadata.Builder()
        if (t != null) {
            meta.setTitle(t.title).setArtist(t.shownArtist).setAlbumTitle(t.album)
                .setAlbumArtist(t.artist).setTrackNumber(t.track)
        }
        return MediaItem.Builder().setMediaId(id.toString()).setUri(trackUri(id))
            .setMediaMetadata(meta.build()).build()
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
    private fun playIds(ids: List<Long>, start: Int, shuffleOn: Boolean? = null) {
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
        while (stack.last() is ActionsS) stack.removeAt(stack.lastIndex)
        if (stack.last() !is NowS) stack += NowS()
        render()
        save()
    }

    /** "Play Next" inserts right after the current song; "Add to Up Next" after the queue. */
    private fun enqueue(ids: List<Long>, next: Boolean) {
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
                if (lib.all.isNotEmpty()) playIds(lib.all.map { it.id }, -1, true)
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
            val base = order.filter { it in lib.tracks }.ifEmpty { ids }
            val bi = base.indexOf(curId)
            val before: List<Long>
            val after: List<Long>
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
        if (stack.last() is NowS) {
            refreshNow(); updateHeader(); return
        }
        saveScroll()
        render()
    }

    private fun refreshList() {
        val s = stack.last()
        if (s is RootS || s is UpNextS) rebuildRows()
        else (list.adapter as? BaseAdapter)?.notifyDataSetChanged()
    }

    private fun render() {
        val s = stack.last()
        back.isEnabled = stack.size > 1
        updateHeader()
        if (s is NowS) {
            list.visibility = View.GONE
            nowBox.visibility = View.VISIBLE
        } else {
            nowBox.visibility = View.GONE
            list.visibility = View.VISIBLE
            rows = buildRows(s)
            list.isFastScrollEnabled = false
            list.adapter = RowAdapter(rows)
            list.isFastScrollEnabled = rows.size > 60
            list.setSelectionFromTop(min(s.pos, max(0, rows.size - 1)), s.top)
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
                onLong = { collectionActions(rich { add(a, Pal.cyan) }, songs.map { it.id }) },
            ) { push(ArtistS(a)) }
        }
        is ArtistS -> {
            val songs = lib.byArtist[s.artist].orEmpty()
            val out = ArrayList<Row>()
            out += Row(
                "All Songs", Pal.claude, right = "${songs.size}", chevron = true,
                onLong = { collectionActions(rich { add(s.artist, Pal.cyan) }, songs.map { it.id }) },
            ) { push(ArtistSongsS(s.artist)) }
            for (key in lib.albumsOf[s.artist].orEmpty()) {
                val tr = lib.byAlbum[key].orEmpty()
                out += Row(
                    key.second, Pal.purple, chevron = true,
                    sub = rich { add("${plural(tr.size, "song")}  ${Glyph.dot}  ${fmtTime(tr.sumOf { it.lengthMs })}", Pal.faint) },
                    onLong = { collectionActions(rich { add(key.second, Pal.purple) }, tr.map { it.id }) },
                ) { push(AlbumS(key.first, key.second)) }
            }
            out
        }
        is AlbumsS -> lib.albums.map { key ->
            val tr = lib.byAlbum[key].orEmpty()
            Row(
                key.second, Pal.purple, chevron = true, section = sec(key.second),
                sub = rich { add(key.first, Pal.cyan) },
                onLong = { collectionActions(rich { add(key.second, Pal.purple) }, tr.map { it.id }) },
            ) { push(AlbumS(key.first, key.second)) }
        }
        is AlbumS -> trackRows(lib.byAlbum[s.artist to s.album].orEmpty(), MODE_ALBUM)
        is ArtistSongsS -> trackRows(lib.byArtist[s.artist].orEmpty(), MODE_ALBUM)
        is SongsS -> trackRows(lib.byTitle, MODE_SONGS)
        is UpNextS -> upNextRows()
        is SettingsS -> settingsRows()
        is ActionsS -> s.build()
        else -> emptyList()
    }

    private fun rootRows(): List<Row> {
        val out = ArrayList<Row>()
        if (!hasAudio()) {
            out += Row(
                "Allow access to music", Pal.yellow,
                sub = rich { add("needed to find your MP3 and FLAC files", Pal.faint) },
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
            if (lib.all.isNotEmpty()) playIds(lib.all.map { it.id }, -1, true)
        }
        val c = ctl
        val upcoming = if (c != null && c.mediaItemCount > 0) c.mediaItemCount - c.currentMediaItemIndex - 1 else 0
        out += Row(
            "Up Next", Pal.pink, chevron = true,
            right = if (queued > 0) "$queued queued" else if (upcoming > 0) "$upcoming" else null,
            rightColor = if (queued > 0) Pal.pink else Pal.faint,
        ) { push(UpNextS()) }
        out += Row("Settings", Pal.dim, chevron = true) { push(SettingsS()) }
        if (libLoaded && lib.all.isEmpty() && hasAudio()) {
            out += Row(
                "No MP3 or FLAC files found.", Pal.dim, enabled = false,
                sub = rich { add("Copy music onto the phone (e.g. the Music folder), then Settings › Rescan.", Pal.faint) },
            )
        }
        return out
    }

    private fun trackRows(tracks: List<Track>, mode: Int): List<Row> {
        val ids = tracks.map { it.id }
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
                trackId = t.id,
                section = if (mode == MODE_SONGS) sec(t.title) else null,
                onLong = { trackActions(t, ids, i) },
            ) { playIds(ids, i) }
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
            val id = c.getMediaItemAt(i).mediaId.toLongOrNull() ?: continue
            val t = lib.tracks[id] ?: continue
            val isQueued = i <= cur + queued
            out += Row(
                t.title, Pal.fg, right = fmtTime(t.lengthMs), rightColor = Pal.yellow,
                sub = rich {
                    if (isQueued) add("queued  ", Pal.pink)
                    add(t.shownArtist, Pal.cyan); add("  ${Glyph.dot}  ", Pal.faint); add(t.album, Pal.purple)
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
        Row(
            "Rescan library", Pal.yellow,
            sub = rich { add("pick up new or removed songs", Pal.faint) },
        ) { scan(announce = true) },
        Row(
            "${plural(lib.all.size, "song")}  ${Glyph.dot}  ${plural(lib.artists.size, "artist")}  ${Glyph.dot}  ${plural(lib.albums.size, "album")}",
            Pal.dim, enabled = false,
        ),
        Row(
            "Muzakk Player ${BuildConfig.VERSION_NAME}", Pal.faint, enabled = false,
            sub = rich { add("gapless MP3 + FLAC", Pal.faint) },
        ),
    )

    // ---- long-press menus ----------------------------------------------------- //
    private fun collectionActions(label: CharSequence, ids: List<Long>) {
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

    private fun trackActions(t: Track, ids: List<Long>, i: Int) {
        push(ActionsS(rich { add(t.title, Pal.fg) }) {
            listOf(
                Row("Play", Pal.green) { playIds(ids, i) },
                Row("Play Next", Pal.pink) {
                    enqueue(listOf(t.id), true); pop(); flash("Playing next: ${t.title}", Pal.pink)
                },
                Row("Add to Up Next", Pal.pink) {
                    enqueue(listOf(t.id), false); pop(); flash("Queued: ${t.title}", Pal.pink)
                },
                Row("Go to Album", Pal.purple, sub = rich { add(t.album, Pal.faint) }, chevron = true) {
                    replaceTop(AlbumS(t.artist, t.album))
                },
                Row("Go to Artist", Pal.cyan, sub = rich { add(t.artist, Pal.faint) }, chevron = true) {
                    replaceTop(ArtistS(t.artist))
                },
            )
        })
    }

    private fun upNextActions(i: Int, id: Long, t: Track) {
        push(ActionsS(rich { add(t.title, Pal.fg) }) {
            listOf(
                Row("Play Now", Pal.green) {
                    pop()
                    ctl?.let { c -> c.seekTo(i, 0); c.play() }
                },
                Row("Remove from Up Next", Pal.red) {
                    val c = ctl
                    if (c != null && i < c.mediaItemCount && c.getMediaItemAt(i).mediaId == id.toString()) {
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
        } else rich {
            add("‹ ", Pal.claude, bold = true, scale = 1.25f)
            raw(crumb(s))
        }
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
            setIf(nowArtist, "Pick a song from the menu."); nowArtist.setTextColor(Pal.faint)
            setIf(nowAlbum, "")
            setIf(nowCount, "")
            setIf(nowLen, "0:00")
        } else {
            setIf(nowTitle, t.title); nowTitle.setTextColor(Pal.white)
            setIf(nowArtist, t.shownArtist); nowArtist.setTextColor(Pal.cyan)
            setIf(nowAlbum, t.album)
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
        val show = t != null && stack.last() !is NowS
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

    private fun build() {
        val MATCH = ViewGroup.LayoutParams.MATCH_PARENT
        val WRAP = ViewGroup.LayoutParams.WRAP_CONTENT
        root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(Pal.bg)
        }

        // header: ✻ + title / breadcrumb; tapping it goes back
        val head = LinearLayout(this).apply {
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
        root.addView(rule())

        // content: menu list or now-playing
        val content = FrameLayout(this)
        list = ListView(this).apply {
            divider = null
            selector = ColorDrawable(Color.TRANSPARENT)
            isVerticalScrollBarEnabled = false
            cacheColorHint = Pal.bg
            setOnItemClickListener { _, _, p, _ -> rows.getOrNull(p)?.onTap?.invoke() }
            setOnItemLongClickListener { _, _, p, _ ->
                val f = rows.getOrNull(p)?.onLong
                if (f != null) { f(); true } else false
            }
        }
        content.addView(list, FrameLayout.LayoutParams(MATCH, MATCH))
        nowBox = buildNow()
        content.addView(nowBox, FrameLayout.LayoutParams(MATCH, MATCH))
        root.addView(content, LinearLayout.LayoutParams(MATCH, 0, 1f))

        // mini player (shown on menu screens while something is loaded)
        mini = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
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
        root.addView(rule())
        spacer = View(this)
        root.addView(spacer, LinearLayout.LayoutParams(MATCH, screenHeight() / 8))

        ViewCompat.setOnApplyWindowInsetsListener(root) { v, ins ->
            val bars = ins.getInsets(WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout())
            v.setPadding(bars.left, bars.top, bars.right, 0)
            spacer.layoutParams.height = max(screenHeight() / 8, bars.bottom)
            spacer.requestLayout()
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
        v.addView(verbRow, LinearLayout.LayoutParams(MATCH, WRAP).apply { topMargin = dp(18) })

        nowTitle = text(24f, Pal.white, bold = true).apply { maxLines = 3; ellipsize = TextUtils.TruncateAt.END }
        v.addView(nowTitle, LinearLayout.LayoutParams(MATCH, WRAP).apply { topMargin = dp(22) })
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
        for (b in listOf(prev, btnPlay, next)) ctls.addView(b, LinearLayout.LayoutParams(0, dp(96), 1f))
        v.addView(ctls, LinearLayout.LayoutParams(MATCH, WRAP).apply { topMargin = dp(6) })

        val status = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        nowShuffle = text(15f, Pal.faint).apply {
            setPadding(dp(4), dp(12), dp(4), dp(12))
            background = pressable()
            setOnClickListener { setShuffle(!shuffle) }
        }
        status.addView(nowShuffle, LinearLayout.LayoutParams(WRAP, WRAP))
        status.addView(View(this), LinearLayout.LayoutParams(0, 1, 1f))
        nowRepeat = text(15f, Pal.faint).apply {
            setPadding(dp(4), dp(12), dp(4), dp(12))
            background = pressable()
            setOnClickListener { cycleRepeat() }
        }
        status.addView(nowRepeat, LinearLayout.LayoutParams(WRAP, WRAP))
        v.addView(status, LinearLayout.LayoutParams(MATCH, WRAP))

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
        v.addView(nowUpNext, LinearLayout.LayoutParams(MATCH, WRAP).apply { topMargin = dp(8) })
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
            val playing = r.trackId >= 0 && r.trackId == curId()
            h.mark.text = if (playing) Glyph.note else ""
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
}
