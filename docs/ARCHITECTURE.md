# muzak.py architecture map

`muzak.py` is one file of about 6,500 lines (3.0 test). It is split into sections by banner comments (`# ----- #` lines). The sections below are in file order. The line numbers are approximate for 2.9b (3.0 added about 850 lines, so everything sits lower), so grep for the names.

## 1. Globals and paths (lines ~1-105)
- Imports. A missing dependency prints the pip hint and exits. At import, `EasyID3.RegisterTXXXKey("muzakked", "MUZAKKED")` registers the tag the editor writes.
- `APP_NAME`, `__version__` (stale "2.2.0", see CLAUDE.md), `EXTENSIONS = {.mp3, .flac, .wav}`. Pillow (`Image`, `ImageTk`) is an optional import used only for backgrounds.
- Side-tree ids: `ALL_ARTISTS = "\0all"`, `YT_HISTORY = "\0yt"`, `PLAYLISTS = "\0pl"`, playlists = `"p\x01<name>"`. `HISTORY_MAX = 300`.
- `_data_dir()` gives `%APPDATA%\Muzakk Player` on Windows and `$XDG_DATA_HOME/muzakk-player` (default `~/.local/share/muzakk-player`) on Linux.
- Data files in DATA_DIR: `library.json` (list of track dicts), `settings.json`, `youtube_history.json`, `playlists.json`, `downloads.json` (yt path -> local file), `yt-dlp.pyz` (self-updated yt-dlp), `yt-selftest.txt`.
- `RES_DIR` is `sys._MEIPASS` when frozen and the script folder otherwise. This is where the `assets/` and `DOWNLOADS_ENABLED` marker are looked up.
- `pick_fonts(root)` checks real installed families. Windows uses Consolas + Segoe UI Symbol. Linux prefers DejaVu Sans Mono + DejaVu Sans, which is why the Arch package depends on `ttf-dejavu`.

## 2. Themes (~107-270)
- `C` is the **live palette** dict. Every colour in the app is read from `C[key]`, and widgets/editor buttons can take palette KEYS.
- `THEME_ROLES` lists the 15 base roles. `THEME_BASE` maps each theme name to its base colours. `derive_palette(base)` expands a base into a full `C`, and Claude keeps its exact handmade palette (`THEMES["Claude"] = dict(C)`).
- `SOLID_SELECTION` themes (Matrix, Windows Classic) colour the whole selected row. `THEME_STATE` holds the current name and that flag.
- `uniquify` makes every palette value distinct so a reverse map is unambiguous. `set_palette(new)` returns an old->new map, and `recolor(widget, remap)` walks widget options, Text tags and Canvas items recursively.
- `contrast()`/`_lum()` pick a readable knob colour (transparency slider).
- `THEME_BACKGROUNDS` maps a theme to its built-in picture in `assets/backgrounds`; `BG_DIM`/`THEME_BG_DIM` are the default fades.

## 3. Library (~270-345)
- `read_track(path)` reads mutagen easy tags into a dict: `path, title, artist (albumartist or artist), track_artist, muzakked, album, track, disc, year?, genre?, length, ...`
- WAV tags: `easy_tags(audio)` gives every format the same easy-key view (WAV = ID3 frames + `riff_info`), `write_tags` saves. `audio_facts`/`stream_facts` feed the footer, `process_ram` reads this process's memory.
- `sort_key`, `fmt_time`, `load_json`, `save_json` (save_json is atomic-ish).

## 4. YouTube (~345-575)
- `is_stream(p)` is true for `yt:` paths. `find_tool(name)` looks for ffmpeg/deno, first in the bundled `RES_DIR/bin`, then on PATH.
- `_PyzFirst` is a meta_path finder so `DATA_DIR/yt-dlp.pyz` beats the bundled yt-dlp.
- `class YouTube`: `ytdlp()` (lazy import), `version()`, `problem()` (missing ffmpeg/deno etc.), `CLIENTS` (player-client fallbacks), `_good` (the remembered working client, class attribute), `_probe` (HEAD/range checks a stream URL), `lookup(query)` (search or link, playlist aware), `resolve(meta)` (returns a stream URL + headers, cached for `STREAM_TTL`), `update()` (downloads a new pyz from GitHub releases; auto-checked once a day).

## 5. Downloads / Muzakk Files (~575-705), gated by `DOWNLOADS`
- `BUILD_TAG = "2.9c"` when downloads are on, and it is shown in the header.
- `safe_name`, `unique_path`, `muzakk_folder(root, artist, album)` build the layout `Muzakk Files/Artist/Album/` or `Muzakk Files/Artist/`.
- `clean_artist`/`clean_title` strip "(Official Video)", "- Topic", etc.
- `youtube_download(yt, meta, root)` uses yt-dlp to get bestaudio and converts it with ffmpeg libmp3lame **V0**. It writes tags and tries the clients in order.

## 6. Engine, the gapless player (~693-1070)
Threads: the **UI thread** calls `play/seek/pause/stop/set_*`. **One decoder thread per play()** runs `_decode` and fills `_q` (max 24 blocks of 4096 frames). The **PortAudio callback** `_callback` pulls from `_q` through `_read()`.
- `_open(path, frame)` returns a generator of PCM. Local files use `miniaudio.stream_file` (MP3 LAME padding trimmed). Streams use `_ffmpeg(url…)`, a subprocess that outputs f32le at the card rate, started lazily on the decoder thread. `source` / `local_for` are callables injected by the UI.
- Gapless: when a file ends, the decoder continues straight into `next_path` (set via `set_next`) in the same stream, unless the sample rate differs. A different rate puts `("ended", next)` on the event queue and the UI reopens the stream.
- Every block carries `(gen, seg)`. `gen` is bumped on play/seek/stop so stale blocks are dropped. `seg` changes per file, so the callback can post `("track", path)` exactly when the audible track changes.
- `events` queue to the UI: `track`, `ended`, `error`, `fallback` (downloaded file missing, so it streams).
- Speed: a linear-interpolation resampler in `_read()` with `_carry`/`_frac`, where pitch follows speed. `reopen_output()` drops the stream so the next play uses the current default device. `class DeviceWatch` reports default-output changes (pactl on Linux, COM polling on Windows). Reverb: `class Reverb` does FFT overlap-add convolution with a generated 1.8 s impulse response. Together they cost about 5 ms of the ~43 ms callback budget.

## 6b. MediaKeys (3.1)
`MediaKeys(on_key, position)` starts one worker thread: `_mpris` (Linux; Gio D-Bus, own GLib main loop, bus name `org.mpris.MediaPlayer2.muzakk`, properties built in `_prop`, changes sent by `update(status, meta, volume)` from `Muzak._update_now`/`set_volume`) or `_windows` (RegisterHotKey + GetMessage loop). `on_key(name, *args)` is called from that thread, so `Muzak` posts it to `ui_q`; `Muzak.media_key` does the work (routing to the editor on its page). `how` says which way worked (None = in-window only, via `_bind_media_keys`).

## 7. Widgets (~1071-1553)
- `gradient(t)`, `_cw`/`fit` (width-aware truncation for wide glyphs), `setup_tags`.
- `RichLine` is a multi-colour label (a Canvas, see Window picture below). `SeekBar(tk.Canvas)` is the progress bar.
- `TrackList(tk.Frame)` is the custom track table drawn on a **Canvas** (3.0; a Text cannot have a picture behind it). `_draw` repaints the header plus the visible rows (items tagged `row`) on every change, `_first` is the top row (scrolling is by whole rows), `set_background(pil_image, dim)` puts a cover-cropped, faded picture underneath (item tagged `bg`). Colours are read from `C` at draw time. Multi-select state: `sel` (set of paths) + `anchor` + cursor. `select(i, mode)` with modes `single/toggle/range/addrange/move`. Modifiers are read from `event.state` bits so behaviour is the same on Linux. A press inside a multi-selection defers collapsing until release, so the group can be dragged. Drag-and-drop to the side tree or editor uses a floating `overrideredirect` toplevel.
- **Window picture**: `Backdrop` (one per window, `Muzak.backdrop`) scales the picture to cover the window, blends it over `C["bg"]` by `opacity`, and keeps one PhotoImage. `Backed` is the Canvas mixin that draws that image (item tag `bg`) at minus the widget's offset in the window; `Backdrop._moved` (toplevel `<Configure>`/`<Map>`, which also fire for children) re-places every user at idle. A window without a `backdrop` attribute (mini player, editor) just shows the colour. On a picture `_ink("faint")` returns the `dim` colour. `RichLine` is now a Canvas (same `set`, `tag_bind`, `tag_names("@x,y")`; `configure` takes padx/pady/height/width/spacing). `LogView` is the log (`add`, `clear`, `set_lines`, `see_item`; wraps with `wrap_parts`). `SideTree` stands in for the ttk.Treeview and keeps its calls (`insert`, `delete`, `item`, `selection_set`, `identify_row`, `<<TreeviewSelect>>`): inside it use `tk.Canvas.delete(self, ...)` for canvas items, because `delete` is the Treeview call. `BackCanvas` replaces Frames, `BackLabel` Labels (fg is a palette key).
- **Pages and dialogs** (3.0): `Muzak.player_page` (a BackCanvas holding the whole player), `Editor.win` and `ThemeDesigner.win` are Frames packed one at a time by `show_page`; pages marked `_solid` get no picture. Player shortcuts (bind_all) are ignored unless `page == "player"` and no dialog is open (`_modals`); the editor's keys use the bindtag `MuzakkEditor` (`tag_tree`). `Overlay` is the in-window modal dialog used by `ask_yes_no`, `alert`, `ask_form`, `ask_choice`, `pick_path`, `choose_font`; `_host()` closes the mini player first so dialogs always appear in the full window. `heading()` / `title_ink()` / `refresh_headings()` keep titles readable across themes. `set_font` + `font_picker` + `mono_families` handle the font.

## 8. Muzakk Editor (~1553-3025)
- Helpers: `decode_audio(path)` (via `ma.decode` on bytes, which avoids the non-ASCII path bug), `decode_url`, `encode_audio` (ffmpeg; FLAC, WAV or MP3 at a bitrate from `EXPORT_FORMATS`; `-n` so it never overwrites), `resample`, `make_icon(kind, colour)` (draws button icons as PhotoImage from `ICON_SHAPES` polygons), `razor_cursor()` (generates a `.cur` on Windows and a `.xbm` on X11 in the temp dir).
- Model: `Src` is immutable decoded audio, float32 (n,2) + 256-sample peak cache. `Clip` is a window into a Src, placed at `pos` (samples). `Editor.tracks = [{"clips": [...], "muted": bool}]`. Undo/redo are snapshots of the clip lists, memory-capped.
- `class Editor` (a Toplevel owned by the main window): tools Select (S), Split/razor (C), Move (V). `region = (a, b, lanes)` is the selected time range. `_range_fx` applies fade/amplify/normalize to exactly that range across segments, and `_fx` applies whole-segment effects (echo, reverb, speed, reverse). The editor has its own sounddevice stream (`play/_tick/pause/stop`) and pauses the player. `export()` mixes all unmuted tracks into a NEW file "Title (muzakked)", tagged MUZAKKED=1, and adds it to the library (blue source).
- Drawing: one canvas. Clips are drawn as zigzag polylines per channel from the peak cache, with the ruler and playhead on top. `_schedule` coalesces redraws.

## 9. ThemeDesigner (~3025-3275)
A page with the base-role list, an HSV square, a hue bar and Hex/RGB entries, the font list with the font sizes (3.1, `FONT_AREAS`, `Muzak.set_font_size`), and `PlayerPreview` (3.1, `player_preview`; note `self.preview` is the colour swatch). Images are built as PNG bytes via `_rgb_image` (Tk rejected base64 PPM). Each change calls the app's `apply_theme` live.

## 9b. MiniPlayer
A small Toplevel (song line, prev/play/next, command box, On top, Full player). `Muzak.open_mini` withdraws the main window, `close_mini(pause)` brings it back. `Muzak.front()` is whichever of the two is showing, and is the parent for dialogs.

## 10. class Muzak(tk.Tk), the main window (~3275-5535)
- `__init__` loads json files, builds the Engine and YouTube, `_build()` creates the UI, starts the `tick` (250 ms) and `spin` (120 ms) loops, runs `_auto_ytupdate`, and runs `first_run_setup` only when there is no settings.json and no library.json.
- Threading pattern: **`self.bg(work, done)`** runs `work` on a daemon thread and puts `(done, result, error)` on `ui_q`. `tick()` drains `ui_q`, scan results and `engine.events` on the UI thread. **Never touch Tk from a worker thread.**
- Output log: `say/ok/err/sub` write coloured lines. `flash()` turns the status bar red for 5 s.
- Command bar: `_commands()` returns the table of command -> handler/aliases/help. `open_cmd`, `_update_sugg` (suggestions), `_complete` (Tab), and `run_command` dispatch to `c_<name>` methods (`c_play`, `c_yt`, `c_queue`, `c_seek`, `c_speed`…). Plain text runs as `/play`.
- `find(query)` is the fuzzy library search (difflib + normalisation). `c_play` tries the library first, then falls back to `yt_play`.
- Library management: `add_folder`, `change_folder`, `add_files`, `rescan`, `_scan` (thread) + `_drain_scan`, `remove_cursor`, `edit_metadata` (mutagen write, via `ask_form`).
- Downloads: `c_download`/`download`/`_dl_next` (a sequential queue), `move_to_muzakk`, `source_of(path)` (local/youtube/downloaded/muzakked), `_local_for` (given to Engine.local_for), `_download_lost`.
- History and playlists: `_record_history` (only *fresh* searches/links move a song to the top), `new_/rename_/delete_playlist`, `add_to_playlist`, `_drop` (DnD target logic).
- Menus: `_track_menu`, `_tree_menu`, `_header_menu`, `_playlist_menu`. Themes: `toggle_theme_menu` (a custom popup: transparency, themes, background picture + fade, ×; closed by `_global_click`/`_focus_lost`), `choose_/clear_/default_background`, `_load_background`, `apply_theme`, `set_alpha` (clamped 0.1-1.0), `open_designer`, `open_editor`.
- Dialogs: `ask_form`, `ask_choice` (pick one), both placed with `place_window` so they open on Muzakk's monitor.
- Views: `_update_footer`, `refresh_tree`, `refresh_tracks`, `_update_header`, `_update_now`, `_update_status`.
- Playback control: `play_path`, `_became_current`, `_following` (what plays next: queue -> context/album -> repeat/shuffle), `_queue_next` (sends it to engine.set_next, and pre-resolves YouTube), `next/prev/seek_*`, `set_volume/speed/reverb`.
- `_save_settings` keys: volume, speed, reverb, shuffle, repeat, last_dir, yt_checked, folders, yt_client, muzakk_dir, theme, custom_theme, alpha, setup_done, backgrounds, bg_dims, bg_dir, mini_pinned, mini_pos, export_choice. `on_close` saves settings and the library and closes the editor (which asks first if there are unsaved edits).

## 11. Entry point
- `yt_selftest()` exists for packaged builds that have no console: `--yt-selftest` writes `DATA_DIR/yt-selftest.txt`.
- `main()` sets Windows DPI awareness (wrapped in try, a no-op on Linux), creates `Muzak()`, and scans any file/folder arguments.

## Packaging files
- `packaging/build_windows.ps1`: PyInstaller (bundles assets, ffmpeg.exe, deno.exe, yt_dlp, plus the DOWNLOADS_ENABLED marker with `-Testing`), then Inno Setup `muzakk.iss`.
- `packaging/build_arch.py`: hand-rolls a pacman package on any OS (tar + .MTREE + .PKGINFO, zstd). It vendors miniaudio wheels for cp311-cp315 + sounddevice into `/usr/lib/muzakk-player/vendor`, and everything else comes from Arch repo deps. `--testing` adds the marker. On Arch you could also write a normal PKGBUILD instead.
- `packaging/build_android.ps1` + `android/`: Gradle Kotlin app. It reads its version from `../muzak.py`.
- `packaging/version_info.txt`: Windows exe version resource.

## Android app (android/app/src/main/java/com/muzakk/player/)
`MainActivity.kt` (iPod-style drill-down menus, long-press action menus, bottom 1/8 of the screen kept empty for 3-button nav), `PlaybackService.kt` (Media3 MediaSessionService + ExoPlayer, gapless, notification controls), `Library.kt` (MediaStore query; **don't filter by IS_MUSIC**, which can be NULL before the scanner finishes), `Theme.kt`, `Widgets.kt`.
