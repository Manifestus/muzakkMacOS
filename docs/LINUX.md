# Running and building on Arch Linux

## Run from source
```sh
sudo pacman -S --needed python python-numpy python-cffi python-mutagen tk portaudio \
    yt-dlp ffmpeg deno ttf-dejavu
python -m venv --system-site-packages .venv
. .venv/bin/activate
pip install miniaudio sounddevice        # not in the Arch repos
MUZAKK_DOWNLOADS=1 python muzak.py       # =1 enables the download features
```
(Or run `pip install -r requirements.txt` inside a plain venv. That also pulls numpy, mutagen and yt-dlp from pip.)

User data goes to `~/.local/share/muzakk-player/`. You can copy the files from Windows `%APPDATA%\Muzakk Player` (settings.json, playlists.json, youtube_history.json, downloads.json), but library/download paths in them are Windows paths (`D:\...`), so they would need rewriting or a rescan.

## Build the Arch package
`python packaging/build_arch.py --testing` writes `build/arch/muzakk-player-2.9c-1-x86_64.pkg.tar.zst`. It needs network access (pip download of the wheels) and `zstd` or the `zstandard` module. Install it with `sudo pacman -U <file>`. On real Arch it would be cleaner to write a proper `PKGBUILD` and use `makepkg`. That is a reasonable first task if the owner wants it.

## Found on the owner's laptop (CachyOS, KDE Plasma Wayland, Tk 8.6.16 under XWayland)
- 2.9b installs and runs from the pacman package.
- **Right-click menus** closed on button release and ran their first entry (fixed in 2.9c, see `Muzak.popup_menu`). Tk's `tk_popup` on a `<Button-3>` press maps the menu under the pointer, the menu gets `<Enter>` at 0,0 and activates entry 0, and the release of the same click then invokes it. Always open context menus through `popup_menu`.
- Real mouse input cannot be injected here (XTest does not move the pointer in rootless Xwayland), so interactive behaviour has to be tried by the owner. A sandbox run is `XDG_DATA_HOME=<temp dir> MUZAKK_DOWNLOADS=1 .venv/bin/python muzak.py <folder of test files>` with a `settings.json` containing `{"setup_done": true}`.

## Things never tested on Linux (suspect these first)
1. **Fonts / glyphs**: `pick_fonts` falls back to DejaVu. Check that the spinner glyphs (`·✢✳✶✻✽`) and ✓ ✗ ❯ ● ♪ render.
2. **Window class**: the `.desktop` `StartupWMClass` must match Tk's WM_CLASS, or the taskbar icon/grouping breaks.
3. **Python version**: miniaudio wheels are bundled for cp311-cp315 only.
4. **Transparency** (`-alpha`) needs a compositing WM/compositor. Without one it may do nothing.
5. **Razor cursor**: Linux uses a generated `.xbm` (`razor_cursor()`). Untested.
6. **Drag-and-drop ghost** uses `overrideredirect` toplevels. Behaviour varies between WMs and Wayland (XWayland).
7. **Audio**: sounddevice → PortAudio → ALSA/PipeWire. Sample-rate changes reopen the stream.
8. **YouTube**: needs `ffmpeg` and `deno` on PATH (`find_tool`). Run `python muzak.py --yt-selftest` and read `~/.local/share/muzakk-player/yt-selftest.txt`.
9. **Modifier bits** in `TrackList` (Ctrl/Shift from `event.state`) were written to be portable, but have only been exercised on Windows.

## Windows-only parts (safe to ignore on Linux)
`Muzak.bat`, `packaging/build_windows.ps1`, `packaging/muzakk.iss`, `packaging/version_info.txt`, `assets/muzakk.ico`, and the `ctypes.windll` DPI call in `main()` (wrapped in try). `packaging/build_android.ps1` is PowerShell, but the Gradle project itself builds on Linux with `./gradlew assembleRelease`, given JDK 17, an Android SDK (platform/build-tools 35) and `android/local.properties` containing `sdk.dir=...`.
