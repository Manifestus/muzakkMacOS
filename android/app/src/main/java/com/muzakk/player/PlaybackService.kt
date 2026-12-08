package com.muzakk.player

import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.net.Uri
import androidx.media3.common.AudioAttributes
import androidx.media3.common.C
import androidx.media3.common.MediaItem
import androidx.media3.common.PlaybackException
import androidx.media3.common.Player
import androidx.media3.datasource.DataSpec
import androidx.media3.datasource.DefaultDataSource
import androidx.media3.datasource.DefaultHttpDataSource
import androidx.media3.datasource.ResolvingDataSource
import androidx.media3.exoplayer.DefaultRenderersFactory
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.exoplayer.audio.AudioSink
import androidx.media3.exoplayer.audio.DefaultAudioSink
import androidx.media3.exoplayer.source.DefaultMediaSourceFactory
import androidx.media3.session.DefaultMediaNotificationProvider
import androidx.media3.session.MediaSession
import androidx.media3.session.MediaSessionService
import com.google.common.util.concurrent.Futures
import com.google.common.util.concurrent.ListenableFuture
import java.io.IOException

/**
 * Background playback. ExoPlayer plays a playlist gaplessly: MP3 encoder delay/padding is
 * trimmed from the LAME/Xing header, FLAC is sample-exact. Notification and lock-screen
 * controls come from the media session.
 *
 * 1.5: the audio sink runs FxProcessor (bass, treble, reverb, the visualizer tap); speed
 * and pitch are playback parameters. YouTube songs are "ytm://<id>" items whose stream
 * URL is looked up only when the player opens them (a downloaded copy wins).
 */
class PlaybackService : MediaSessionService() {
    private var session: MediaSession? = null
    private val fx = FxProcessor()
    private var retried: String? = null

    override fun onCreate() {
        super.onCreate()
        Fx.processor = fx
        val renderers = object : DefaultRenderersFactory(this) {
            override fun buildAudioSink(
                context: Context, enableFloatOutput: Boolean, enableAudioTrackPlaybackParams: Boolean,
            ): AudioSink = DefaultAudioSink.Builder(context)
                .setAudioProcessors(arrayOf(fx))
                .setEnableFloatOutput(false)
                .build()
        }
        val app = applicationContext
        val http = DefaultHttpDataSource.Factory().setUserAgent(Yt.UA).setAllowCrossProtocolRedirects(true)
        val upstream = DefaultDataSource.Factory(this, http)
        val resolving = ResolvingDataSource.Factory(upstream) { spec: DataSpec ->
            if (spec.uri.scheme != Yt.SCHEME) return@Factory spec
            val id = spec.uri.host ?: throw IOException("bad YouTube id")
            val saved = Yt.downloads(app)["yt:$id"]
            if (saved != null && saved >= 0 && exists(app, trackUri(saved))) {
                spec.withUri(trackUri(saved))
            } else {
                spec.withUri(Uri.parse(Yt.streamUrl(id)))
            }
        }
        val player = ExoPlayer.Builder(this, renderers)
            .setMediaSourceFactory(DefaultMediaSourceFactory(resolving))
            .setAudioAttributes(
                AudioAttributes.Builder()
                    .setUsage(C.USAGE_MEDIA)
                    .setContentType(C.AUDIO_CONTENT_TYPE_MUSIC)
                    .build(),
                /* handleAudioFocus = */ true,
            )
            .setHandleAudioBecomingNoisy(true)       // pause when headphones are unplugged
            .setWakeMode(C.WAKE_MODE_NETWORK)        // network: YouTube streams keep loading
            .build()
        Fx.player = player
        player.addListener(object : Player.Listener {
            override fun onMediaItemTransition(mediaItem: MediaItem?, reason: Int) {
                // the song's own preset (or the defaults) - unless the same song restarts
                if (mediaItem?.mediaId != Fx.currentId || reason == Player.MEDIA_ITEM_TRANSITION_REASON_PLAYLIST_CHANGED)
                    Fx.songChanged(app, mediaItem?.mediaId)
            }

            override fun onPlayerError(error: PlaybackException) {
                // an expired YouTube link: look it up again once and carry on
                val item = player.currentMediaItem ?: return
                val id = item.mediaId
                if (id.startsWith("yt:") && retried != id) {
                    retried = id
                    Yt.forget(id.removePrefix("yt:"))
                    val pos = player.currentPosition
                    player.prepare()
                    player.seekTo(pos)
                    player.play()
                }
            }
        })
        Fx.songChanged(app, player.currentMediaItem?.mediaId)

        val open = PendingIntent.getActivity(
            this, 0,
            Intent(this, MainActivity::class.java)
                .putExtra(MainActivity.EXTRA_NOW, true)
                .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )

        session = MediaSession.Builder(this, player)
            .setSessionActivity(open)
            .setCallback(object : MediaSession.Callback {
                // Items arrive from the controller without their URI; rebuild it from the id.
                override fun onAddMediaItems(
                    mediaSession: MediaSession,
                    controller: MediaSession.ControllerInfo,
                    mediaItems: MutableList<MediaItem>,
                ): ListenableFuture<MutableList<MediaItem>> = Futures.immediateFuture(
                    mediaItems.map { item ->
                        if (item.localConfiguration != null) return@map item
                        val id = item.mediaId
                        val uri = when {
                            id.startsWith("yt:") -> Uri.parse("${Yt.SCHEME}://${id.removePrefix("yt:")}")
                            id.toLongOrNull() != null -> trackUri(id.toLong())
                            else -> null
                        }
                        if (uri != null) item.buildUpon().setUri(uri).build() else item
                    }.toMutableList()
                )
            })
            .build()

        setMediaNotificationProvider(
            DefaultMediaNotificationProvider.Builder(this).build().apply {
                setSmallIcon(R.drawable.ic_stat_muzakk)
            }
        )
    }

    private fun exists(ctx: Context, uri: Uri): Boolean = try {
        ctx.contentResolver.openFileDescriptor(uri, "r")?.use { true } ?: false
    } catch (e: Exception) {
        false
    }

    override fun onGetSession(controllerInfo: MediaSession.ControllerInfo): MediaSession? = session

    override fun onTaskRemoved(rootIntent: Intent?) {
        val p = session?.player
        if (p == null || !p.playWhenReady || p.mediaItemCount == 0) stopSelf()
    }

    override fun onDestroy() {
        Fx.player = null
        Fx.processor = null
        session?.run {
            player.release()
            release()
        }
        session = null
        super.onDestroy()
    }
}
