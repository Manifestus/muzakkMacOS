package com.muzakk.player

import android.content.ContentUris
import android.content.Context
import android.net.Uri
import android.provider.MediaStore
import java.util.Locale

data class Track(
    val id: Long,
    val title: String,
    val artist: String,        // album artist (falls back to track artist) - used for grouping
    val trackArtist: String,   // the song's own artist tag
    val album: String,
    val track: Int,
    val disc: Int,
    val lengthMs: Long,
) {
    val shownArtist: String get() = trackArtist.ifEmpty { artist }
    val uri: Uri get() = trackUri(id)
    val kArtist = artist.lowercase(Locale.ROOT)
    val kAlbum = album.lowercase(Locale.ROOT)
    val kTitle = title.lowercase(Locale.ROOT)
}

fun trackUri(id: Long): Uri = ContentUris.withAppendedId(MediaStore.Audio.Media.EXTERNAL_CONTENT_URI, id)

/** The scanned library plus the iPod-style groupings used by the menus. */
class Lib(val tracks: Map<Long, Track>) {
    /** artist, album, disc, track, title - same order as the desktop player */
    val all: List<Track> = tracks.values.sortedWith(
        compareBy<Track>({ it.kArtist }, { it.kAlbum }, { it.disc }, { it.track }, { it.kTitle })
    )
    val byArtist: Map<String, List<Track>> = all.groupBy { it.artist }
    val artists: List<String> = byArtist.keys.sortedBy { it.lowercase(Locale.ROOT) }
    val byAlbum: Map<Pair<String, String>, List<Track>> = all.groupBy { it.artist to it.album }
    val albums: List<Pair<String, String>> = byAlbum.keys.sortedWith(
        compareBy({ it.second.lowercase(Locale.ROOT) }, { it.first.lowercase(Locale.ROOT) })
    )
    val albumsOf: Map<String, List<Pair<String, String>>> = albums.groupBy { it.first }
    val byTitle: List<Track> by lazy { all.sortedBy { it.kTitle } }
}

object Library {
    // 1.5: m4a for the songs downloaded from YouTube (and any other AAC/Opus/WAV files)
    private val EXT = setOf("mp3", "flac", "m4a", "opus", "ogg", "wav")

    /** Reads music entries from Android's media index (fast; no file parsing). */
    fun scan(ctx: Context): Lib {
        val dlMeta = Yt.downloadMeta(ctx)
        val uri = MediaStore.Audio.Media.EXTERNAL_CONTENT_URI
        val base = arrayOf(
            MediaStore.Audio.Media._ID, MediaStore.Audio.Media.TITLE, MediaStore.Audio.Media.ARTIST,
            MediaStore.Audio.Media.ALBUM, MediaStore.Audio.Media.TRACK,
            MediaStore.Audio.Media.DURATION, MediaStore.Audio.Media.DISPLAY_NAME,
        )
        // No IS_MUSIC filter: it can be NULL for files the scanner hasn't fully processed.
        // The .mp3/.flac extension check below is what decides.
        val sel: String? = null
        val cr = ctx.contentResolver
        val cursor = (try {
            cr.query(uri, base + "album_artist", sel, null, null)
        } catch (e: Exception) {
            null
        }) ?: cr.query(uri, base, sel, null, null) ?: return Lib(emptyMap())
        val out = HashMap<Long, Track>()
        cursor.use { c ->
            val iId = c.getColumnIndexOrThrow(MediaStore.Audio.Media._ID)
            val iTitle = c.getColumnIndexOrThrow(MediaStore.Audio.Media.TITLE)
            val iArtist = c.getColumnIndexOrThrow(MediaStore.Audio.Media.ARTIST)
            val iAlbum = c.getColumnIndexOrThrow(MediaStore.Audio.Media.ALBUM)
            val iTrack = c.getColumnIndexOrThrow(MediaStore.Audio.Media.TRACK)
            val iDur = c.getColumnIndexOrThrow(MediaStore.Audio.Media.DURATION)
            val iName = c.getColumnIndexOrThrow(MediaStore.Audio.Media.DISPLAY_NAME)
            val iAA = c.getColumnIndex("album_artist")
            while (c.moveToNext()) {
                val name = c.getString(iName) ?: continue
                if (name.substringAfterLast('.', "").lowercase(Locale.ROOT) !in EXT) continue
                val id = c.getLong(iId)
                val artist = clean(c.getString(iArtist))
                val albumArtist = if (iAA >= 0) clean(c.getString(iAA)) else ""
                val tn = if (c.isNull(iTrack)) 0 else c.getInt(iTrack)   // disc * 1000 + track
                val dl = dlMeta[name]
                if (dl != null) {        // a YouTube download: the names it had on YouTube
                    out[id] = Track(id, dl.first.ifEmpty { name.substringBeforeLast('.') },
                        dl.second.ifEmpty { "Unknown Artist" }, dl.second, Yt.FOLDER, 0, 0, c.getLong(iDur))
                    continue
                }
                out[id] = Track(
                    id = id,
                    title = clean(c.getString(iTitle)).ifEmpty { name.substringBeforeLast('.') },
                    artist = albumArtist.ifEmpty { artist.ifEmpty { "Unknown Artist" } },
                    trackArtist = artist,
                    album = clean(c.getString(iAlbum)).ifEmpty { "Unknown Album" },
                    track = tn % 1000,
                    disc = tn / 1000,
                    lengthMs = c.getLong(iDur),
                )
            }
        }
        return Lib(out)
    }

    private fun clean(s: String?): String {
        val t = s?.trim() ?: return ""
        return if (t.equals("<unknown>", ignoreCase = true)) "" else t
    }
}
