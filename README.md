# Muzakk Player

A stylized music player. Plays your MP3, FLAC and WAV library, and streams anything it can't find there from YouTube (audio only, nothing is saved).

Playback is always gapless: the next track is decoded ahead and joined to the current one sample-for-sample in a single audio stream (MP3 encoder padding is trimmed using the LAME header). The only time a short gap can occur is when consecutive tracks have different sample rates, because the audio output has to be reopened.

## Run
    pip install -r requirements.txt
    python muzak.py          (or double-click Muzak.bat)

YouTube streaming also needs `ffmpeg` and `deno` on PATH (the Windows installer bundles both; the Arch package depends on them).

## YouTube
`/play` and `/queue` search your library first. If nothing matches (or you give a link), the top YouTube result is streamed instead. `/yt` skips the library. Playlist links queue the whole playlist. A single YouTube song played with `/play` stops when it ends, like a Discord bot; repeat `one` loops it.

- Expect 2-4 s before a searched song starts. The next queued YouTube song is looked up in advance, so hand-overs are near seamless.
- YouTube changes break yt-dlp now and then. The app checks for a new yt-dlp once a day and `/ytupdate` checks on demand; the download (`yt-dlp.pyz` in the data folder) overrides the bundled copy, from the next launch if yt-dlp was already in use.
- YouTube hands out stream links through several "player clients", and which of them work changes over time. Each stream is checked first; if YouTube refuses it, the next client is tried, and the one that worked is remembered (`yt_client` in settings.json).
- Troubleshooting a packaged build: run `"Muzakk Player.exe" --yt-selftest`, then read `yt-selftest.txt` in the data folder.
- Streaming from YouTube outside its own player is against YouTube's terms; this is meant for personal use only.

The very first time Muzakk starts it asks **where your local music is stored** and scans that folder (test builds also ask **where to store your downloads**; a "Muzakk Files" folder is created there). This happens only once. Add more folders any time with `/add` or by right-clicking *All Artists*.

## Side panel
- **YouTube History** (red, top): the last 300 YouTube songs played, newest first; the oldest drops off past 300. A playlist link adds all of its songs to the history straight away. Songs found by a new search or link move to the top when they play; playing one from this list keeps the order as it is. Del removes a song from the history.
- **Playlists**: right-click *Playlists* to create one, then drag songs (local or YouTube) from the track list onto it, or drop a song on *Playlists* itself to start a new playlist with it. Right-click a playlist to play, rename or delete it; Del removes the highlighted song from it.
- **All Artists**: right-click for *Rescan folders*, *Add folder*, *Add files*, *Change folder* (and *Downloads folder* in test builds) (swaps a library folder for another; your files are never touched).
- The track list has a **Source** column (`local` / `youtube`); YouTube songs use a red/pink colour scheme.
- Right-click a song for Play, Add to queue, Add to playlist, and *Edit metadata* (local files: title, artist, album artist, album, track/disc number, year, genre, written into the file) or *Copy YouTube link*.

## Selecting several songs
Works like Windows Explorer (on Linux too): click selects one song, **Ctrl+click** adds or removes a song, **Shift+click** selects everything from the last clicked song, **Ctrl+Shift+click** adds such a range. On the keyboard: **Shift+↑/↓/PgUp/PgDn/Home/End** extend, **Ctrl+↑/↓** move without changing the selection, **Ctrl+Space** toggles the highlighted song, **Ctrl+A** selects all, **Esc** goes back to one song.

Everything acts on the whole selection: drag it onto a playlist, right-click it (play, queue, add to playlist, remove, copy YouTube links), **e** queues it, **Del** removes it from the list shown, and **Enter** plays just the selected songs.

## Muzakk Editor
A multi-track timeline editor (in the spirit of Premiere / Audacity). Open it by right-clicking songs (**Open in Muzakk Editor**), right-clicking the Muzakk Player title bar (**Open Muzakk Editor**), or `/editor`. It opens inside the Muzakk Player window in place of the player (the window grows if it needs more room) and pauses the music; the big **← Go Back to Muzakk Player** button at the top returns to the player and keeps the timeline for next time. Add songs with **Open file…** or by choosing **Open in Muzakk Editor** on more songs.

- **Tracks** A1, A2, … are layers: everything on them plays mixed together. **M** mutes a track; right-click a track header to delete it; **Track** adds one.
- **Select tool (S)** (the default): drag across one or more tracks to select a time range (Shift+click extends it). Fade in/out, Amplify and Normalize then work on exactly that range (one smooth fade even across several segments); Delete removes the range (Shift+Del closes the gap) and Play plays just the range. A plain click places the playhead and picks the segment under it.
- **Split tool (C)**: the mouse becomes a razor over a segment; click to split it there (snaps to the playhead). The split shows as a line between two segments.
- **Move tool (V)**: click a segment to select it (Shift/Ctrl+click for more), drag it along the timeline or onto another track. Segments snap to neighbouring edges and the playhead. Dragging onto the dashed lane creates a new track.
- **Right-click a segment**: Delete, Ripple delete (deletes and closes the gap), Split at playhead, Effects. Del / Shift+Del do the same from the keyboard.
- **Play / Pause / Stop** buttons (Space plays and pauses). Click or drag in the ruler to move the playhead; Stop returns to where playback started. The player pauses while the editor plays.
- **Effects** on the selected segments: Amplify, Normalize, Fade in/out, Echo, Reverb, Speed (pitch follows), Reverse. Echo and reverb make a segment longer by their tail.
- Scroll = tracks up/down (or along the timeline when they all fit), Shift+scroll = along the timeline, Ctrl+scroll or Zoom −/+ = zoom, **Fit** = whole timeline. Undo/Redo: Ctrl+Z / Ctrl+Y.
- **Export…** (Ctrl+S) asks for the format (MP3 at 320, 256, 192 or 128 kbps, FLAC, or WAV), then mixes the whole timeline into a new file ("Title (muzakked)") that is added to Muzakk Player with the blue **muzakked** source. Existing files are never overwritten.
- Closing Muzakk Player closes the editor too (it asks first if the timeline was not exported).

## Themes
Click **● Themes** at the top right of the player (click anywhere outside the menu, or its ×, to close it):
- **Transparency**: 10 - 100 % opacity for the Muzakk window and the mini player (default 100 %; it stops at 10 % so the window never disappears completely).
- **Theme**: Claude, Forest, Halo Reach (the first-launch theme, picture at 50 %), PlayStation, Demon's Souls, Bloodborne, Bodycam, Matrix, Windows Classic. Each shows a row of colour swatches; switching is instant and recolours every open window, the editor included.
- **✻ Theme Editor** (the big button at the bottom of the Themes menu) opens the theme editor inside the player window: pick one of the 15 base colours on the left, then set it with the saturation/brightness square, the hue bar, or the Hex/RGB boxes. Changes show in the editor's preview only; **Apply theme** puts them on the player (leaving with unapplied changes asks Apply or Discard). "Start from" loads any built-in theme as a starting point. **← Go Back to Muzakk Player** returns to the player.
- **Font sizes** (theme editor, under the font list): one size for each part of the player (title bar, side panel, song list, now playing, status line, messages, command box, hints and footer). **-** / **+** (or the mouse wheel over the number) change it live; *Default sizes* puts them back.
- **Preview** (theme editor, on the right): a small copy of the player with made-up songs, built from the same widgets, so colours, the background picture and font sizes can be judged without leaving the editor.
- **Font**: the app's font, for every theme, chosen in the theme editor's Font list (installed monospace fonts); *Default* goes back. Check the sample's symbols look right.

- **Background picture**: sits behind the whole player window. Halo Reach and PlayStation come with a picture. *Choose picture…* sets your own for the theme you are on (any theme), *None* removes it, *Built-in* brings the original back. The *picture opacity* slider sets how much of the picture shows over the theme's background colour (100 % is the picture as it is, 0 % is only the colour).

Theme, custom colours, font, font sizes, backgrounds and transparency are remembered between launches.

Everything opens inside the one Muzakk window and follows the theme: the Themes menu, questions and warnings, the export settings and the file and folder pickers are small panels on top of the player, not separate windows. (Right-click menus and the mini player are still their own small windows.)

## Song effects and presets
The status line has a bar for **speed** (vinyl style, pitch follows), **reverb**, **pitch** and **bass** (click a block, scroll, double-click to reset). **⚙ Settings** (top bar, or `/settings`) chooses which of them are shown; a hidden one is off. Since 3.6 the volume bar is 4x and the effect bars 2x their old length; in a narrow window they shorten as needed so the whole line stays visible.

Muzakk opens at the window size it had when you last closed it (3.6), maximized if it was maximized.

Effects belong to the song: every song starts at the defaults. At the right of the seek bar:
- **save** keeps the current values for this song (a yellow ● appears before its title in the list);
- **reset** puts every value back to standard and removes the ● (greyed out when the song is already reset);
- **render** writes a new file, "<title> (rendered)", with the saved values baked in (same format as the original; progress in the top bar). It is added to the library.

Presets saved by older versions keep working; values they did not have (bass) read as the defaults; a treble value saved by 3.4-3.6 is ignored (treble was removed in 3.7).

## Visualizers
**► Start Visualizer** (top bar, or `/visualizer`) shows the music as one of 11 visualizers in the spirit of the old Windows Media Player: Oscilloscope, Spectrum Bars, Ambience Swirl, Warp Tunnel, Starfield, Radial Spectrum, Fire Waves, Particle Fountain, Stereo Lissajous, Glitch Art (slow green rain of Japanese characters that fade as they fall) and Hacker Terminal (3.5: a fake hacking screen that types made-up code by itself; old lines are deleted as they scroll away). ◄ / ► or the arrow keys change it, and **▲** next to the name opens a list of all of them; **Full screen**, F, F11 or a double-click toggle full screen; Esc leaves full screen, then the visualizer.

**Modifiers (3.5):** **Edit** in the visualizer's bottom bar (or the E key) opens a panel with its **speed** (how fast it moves), **density** (how much of it there is) and **variance** (extra shapes in contrasting colours; in Hacker Terminal, code-website colours instead of green). Drag or scroll a slider, double-click it to reset it; **reset** puts all three back. Changes are live; **○ save** keeps them for that visualizer (it then shows **● saved**, and "saved" in the ▲ list). Press **Edit** again (or Esc) to close the panel.

**Changelog (3.5):** ⚙ Settings › **Changelog** shows what changed in each version (`assets/CHANGELOG.md`).

## Updates
**⚙ Settings > Check for updates** (or `/update`) looks for a newer version at github.com/UncleZaly/muzakk. In the settings the answer appears right under the button ("Up to date", or "New version found" with an **Update now** button) and the settings stay open; `/update` answers in the console and asks before downloading. The download shows its progress in the top bar. Updating never touches your themes, playlists, song presets, settings or history.

## Right-click on a song
Play, add to the queue or a playlist, open in the Muzakk Editor, edit metadata, **Open file location** (shows the file selected in Explorer, Dolphin or your file manager; YouTube songs once downloaded), download / move to Muzakk Files, remove.

## Mini player
**▬ Mini** at the top right (or `/mini`) swaps the window for a small, borderless one with the song name and artist (a long line scrolls from right to left), Previous / Play / Next buttons, the volume and the song's effects as numbers (`vol spd rvb …`, scroll one to change it) the song's progress on the right (`4:56/5:05`; scroll it to skip 5 s forward or back) and the command box, whose hint (and the player's latest message) shows inside it until you type. Drag it by any empty spot to move it. **On top** keeps it above other programs. **Full player** goes back to the main window.

## Footer and audio output
The bottom line shows the playing song's format and bitrate and how much memory Muzakk itself is using. When the audio output changes (headphones unplugged, another device picked) playback pauses; press space to carry on.

## Commands
Press `/` (or `:`) to open the command bar. Matching commands are suggested as you type: `Tab` completes, `↑/↓` pick, `Enter` runs, `Esc` closes. Typing plain text without a slash is treated as `/play <text>`.

| Command | Does |
|---|---|
| `/play [song/artist/album/link]` | play the best library match (a song continues through its album); no match = stream from YouTube; no text = resume |
| `/yt <search/link>` (`/youtube`) | stream from YouTube even if the library has a match |
| `/pause` `/resume` `/stop` | |
| `/skip` (`/next`) `/prev` (`/back`) | |
| `/seek 1:23` `/seek +10` `/seek -10` | jump in the current track |
| `/volume 60` (`/vol`) | |
| `/speed 0.3-2` | playback speed; pitch follows speed, like a record |
| `/reverb 0-200` | reverb amount in %, `0`/`off` turns it off |
| `/pitch -12..12` | pitch in semitones, speed stays the same |
| `/bass -12..12` | bass in dB |
| `/save` `/reset` `/render` | save the song's preset, reset it, render it to a new file |
| `/settings` `/update` `/visualizer` | settings, check for updates, visualizers |
| `/shuffle [on\|off]` `/repeat [off\|all\|one]` (`/loop`) | |
| `/queue [song/album/link]` (`/q`) | show the up-next queue, or add to it (library, else YouTube) |
| `/clearqueue` | |
| `/np` | now playing |
| `/search <text>` (`/find`) | filter the library view |
| `/clear` | clear filter and log |
| `/add` `/addfiles` `/rescan` `/remove` | library management |
| `/ytupdate` | update the YouTube component (yt-dlp) |
| `/mini` | mini player on/off |
| `/help` `/quit` | |

## Keys
| Key | Action | Key | Action |
|---|---|---|---|
| space | play / pause | enter / double-click | play highlighted |
| ↑ ↓ | move | pgup pgdn home end | page, top, bottom |
| ← → | seek 5 s (shift: 30 s) | ctrl+← ctrl+→ (or p / n) | previous / next |
| s | stop | q | add highlighted to queue |
| + / - | volume | m | mute |
| ctrl+s / ctrl+r | shuffle / repeat | [ / ] | speed |
| ctrl+l | jump to playing track | tab | switch pane |
| del | remove from the list shown (library, playlist, history) | ctrl+f | search |
| / | command bar | ? / f1 | help |
| esc | close help / clear filter | | |

**Media keys** on the keyboard (Play/Pause, Stop, Next, Previous) work everywhere, even while another program has the focus. On Linux Muzakk is an MPRIS player (`org.mpris.MediaPlayer2.muzakk`, needs PyGObject), so the desktop's media widget and lock screen controls work too; on Windows it registers the four media keys as hotkeys. If neither is possible they still work while a Muzakk window has the focus; the log says which at start-up. On the Muzakk Editor page Play/Pause and Stop drive the editor's own playback, and Next/Previous do nothing.

Clicking the shuffle/repeat labels toggles them. Scrolling over the vol, speed, reverb, pitch or echo bar changes it, and double-clicking one resets it; `[` `]` change speed and `{` `}` change reverb.

**Per-song settings (3.3):** speed, reverb, pitch and echo belong to the song. Every song starts at the defaults; click **○ save** at the end of the status line to keep the current values for the song playing (a coloured ● appears before its title, and the status shows **● saved**). Saving the defaults removes the preset. Nothing is rendered: the song just starts with those settings. The mini player shows them as `spd rvb pch ech` numbers you can scroll.

**Experimental (3.3):** hidden from the command suggestions (type the whole name), listed in `/help`: `/bpm` (tempo and key), `/bpmmatch` (beat-matched crossfades), `/flow` (auto-DJ by tempo, key and energy), `/karaoke` (vocal remover), `/8d [secs]` (8D audio). The Muzakk Editor has **Smart Extend…**, which loops the parts of a song that repeat to make it longer.

## Packaging
- Windows installer: `powershell -ExecutionPolicy Bypass -File packaging\build_windows.ps1` (needs Inno Setup 6). Defaults: `-Python %LOCALAPPDATA%\Programs\muzakk-build\venv\Scripts\python.exe` (a venv with pyinstaller + requirements.txt) and `-Bin %LOCALAPPDATA%\Programs\muzakk-build\bin` holding `ffmpeg.exe` and `deno.exe`, which get bundled -> `build\installer\Muzakk-Player-<ver>-Setup.exe`. Installs to Program Files by default (the folder can be changed), with Start menu shortcuts and an uninstaller.
- Arch Linux: `python packaging\build_arch.py` -> `build\arch\muzakk-player-<ver>-1-x86_64.pkg.tar.zst`, install with `sudo pacman -U <file>`. Add `--testing` for the 2.9b build with downloads (the normal build now).
- Android: `powershell -ExecutionPolicy Bypass -File packaging\build_android.ps1` -> `build\android\Muzakk-Player-<ver>.apk`. Needs JDK 17 + Android SDK (platform/build-tools 35); defaults to the portable installs in `%LOCALAPPDATA%\Programs\jdk17x` and `%LOCALAPPDATA%\Android\Sdk`. The Android app is a separate native Kotlin app in `android\` (ExoPlayer for gapless playback, touch-only iPod-style menus, no command bar). The first build creates the signing key `android\muzakk-release.jks` + `android\keystore.properties`: back these up, because Android only installs updates signed with the same key.
- Bump `__version__` in muzak.py plus `AppVersion` in packaging\muzakk.iss and packaging\version_info.txt when releasing (the Android app has its own version in `android/version.txt`).
- User data: `%APPDATA%\Muzakk Player` on Windows, `~/.local/share/muzakk-player` on Linux.
