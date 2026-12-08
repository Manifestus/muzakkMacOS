# Building Muzakk Player 3.4

This folder is the complete source of Muzakk Player 3.4 (desktop) plus the separate Android app.
`README.md` is the user manual; `docs/ARCHITECTURE.md` maps the code, `docs/HISTORY.md` explains past decisions, `docs/LINUX.md` covers Linux specifics.

## What's here
| Path | What it is |
|---|---|
| `muzak.py` | the whole desktop app (Python 3.11+, Tk GUI, one file) |
| `requirements.txt` | Python dependencies |
| `assets/` | icons and the built-in theme background pictures (bundled into every build) |
| `packaging/` | build scripts: Windows installer, Arch package, Android APK |
| `android/` | separate native Kotlin app (v1.5.0, see `android/version.txt`); not a port of `muzak.py` |
| `Muzak.bat` | Windows shortcut to run from source |

## Run from source (any OS)
```sh
python -m venv .venv
.venv/bin/pip install -r requirements.txt      # Windows: .venv\Scripts\pip
.venv/bin/python muzak.py
```
YouTube streaming also needs `ffmpeg` and `deno` on PATH. On Linux, media keys use MPRIS and need PyGObject (`python-gobject` on Arch); without it they still work while the window has the focus.

Test with a throwaway data folder so you don't touch a real library: on Linux set `XDG_DATA_HOME=<temp dir>`. User data otherwise lives in `~/.local/share/muzakk-player` (Linux) or `%APPDATA%\Muzakk Player` (Windows).

## Two build variants
- **Standard** (default): playback, YouTube streaming, editor, themes. No YouTube downloads.
- **Downloads-enabled**: also YouTube download and "Move to Muzakk Files". It is switched on by a `DOWNLOADS_ENABLED` file next to `muzak.py`, or `MUZAKK_DOWNLOADS=1` when running from source. The build scripts make it with `--testing` / `-Testing`. This variant is for private use only; do not distribute it.

The window title shows `3.4` only in the downloads-enabled variant (`BUILD_TAG` in `muzak.py`).

## Windows installer (on Windows)
Needs Inno Setup 6, a Python 3.12 venv with `pyinstaller` + `requirements.txt`, and a folder holding `ffmpeg.exe` and `deno.exe` (these get bundled).
```powershell
powershell -ExecutionPolicy Bypass -File packaging\build_windows.ps1 -Python <venv>\Scripts\python.exe -Bin <folder with ffmpeg.exe, deno.exe> -Iscc "<path>\ISCC.exe"
```
Output: `build\installer\Muzakk-Player-3.4-Setup.exe` (`-Testing` puts the downloads variant in `build\testing\installer\`).

## Windows installer (on Linux, through Wine)
`packaging/build_windows_wine.sh` does the same as `build_windows.ps1 -Testing` under Wine. Prepare a folder `$MUZAKK_BUILD` with:
- `wineprefix/` containing Windows Python 3.12 at `C:\Python312` (with pyinstaller + requirements.txt) and Inno Setup 6 at `C:\InnoSetup6`
- `bin/ffmpeg.exe`, `bin/deno.exe`

```sh
MUZAKK_BUILD=/path/to/that/folder packaging/build_windows_wine.sh 3.4
```
Output: `build/testing/installer/Muzakk-Player-3.4-Setup.exe`. Note this script always builds the downloads-enabled variant. Wine is not real Windows: check the installer on a real Windows machine.

## Arch Linux package
```sh
python packaging/build_arch.py            # standard
python packaging/build_arch.py --testing  # downloads-enabled
```
Needs network access (it downloads the miniaudio and sounddevice wheels, which are not in the Arch repos) and `zstd` or the Python `zstandard` module. Output: `build/arch/muzakk-player-3.4.0-1-x86_64.pkg.tar.zst` (standard) or `muzakk-player-3.4-1-…` (`--testing`); install with `sudo pacman -U <file>`. Runtime dependencies are listed in `DEPENDS` in the script.

## Android APK
Needs JDK 17 and the Android SDK (platform 35, build-tools 35).
- Windows: `powershell -ExecutionPolicy Bypass -File packaging\build_android.ps1 -JavaHome <jdk> -Sdk <sdk>`
- Linux/macOS: create `android/local.properties` with `sdk.dir=/path/to/android-sdk`, then `cd android && ./gradlew assembleRelease`.

The release signing key is **not** included. The Windows script creates a new one on first run (`android/muzakk-release.jks` + `android/keystore.properties`). An APK signed with a new key cannot update an existing install signed by the owner's key; uninstall first.

## Version numbers
For a new version update `__version__` in `muzak.py`, `AppVersion` in `packaging/muzakk.iss`, `packaging/version_info.txt`, and the `--test-version` / `-TestVersion` defaults in `build_arch.py` and `build_windows.ps1`. The Android app has its own version in `android/version.txt`.

## Things to know before changing code
- Audio is miniaudio (decode) + sounddevice/PortAudio (output) for gapless playback. soundfile and pygame were tried and rejected.
- All theme colours live in dict `C` in `muzak.py`; don't hard-code colours.
- Create only one `Muzak()` per process in tests, or Tk crashes.
- Speed is vinyl-style (pitch follows speed) on purpose; pitch is a separate control.
- Check font coverage before adding new Unicode glyphs.
