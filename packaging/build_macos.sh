#!/bin/bash
# Builds "Muzakk Player.app" and a .dmg for macOS (run it ON a Mac: PyInstaller does
# not cross-compile). The build is for the CPU of the Mac (or Python) running it:
# Apple Silicon -> arm64, Intel -> x86_64.
#
#   packaging/build_macos.sh [--testing] [--python python3.12]
#
# --testing builds the PRIVATE downloads-enabled variant into build/macos-testing.
# Never distribute it.
#
# ffmpeg and deno are bundled. They are taken from $MUZAKK_MAC_BIN (a folder holding
# both) when set; otherwise they are downloaded (ffmpeg from the imageio-ffmpeg
# wheel on PyPI, deno from its GitHub release).
# Output: build/macos/Muzakk-Player-<version>-macOS-<arch>.dmg
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PY=python3
TESTING=0
TEST_VERSION=3.7
while [ $# -gt 0 ]; do
    case "$1" in
        --testing) TESTING=1 ;;
        --test-version) TEST_VERSION="$2"; shift ;;
        --python) PY="$2"; shift ;;
        *) echo "unknown option: $1" >&2; exit 2 ;;
    esac
    shift
done

[ "$(uname -s)" = "Darwin" ] || { echo "build_macos.sh must run on macOS" >&2; exit 1; }

OUT="$ROOT/build/macos"
[ $TESTING = 1 ] && OUT="$ROOT/build/macos-testing"
mkdir -p "$OUT"

ARCH="$("$PY" -c 'import platform; print(platform.machine())')"
case "$ARCH" in
    arm64) DENO_TRIPLE=aarch64-apple-darwin; FF_WHEEL_PLAT=macosx_11_0_arm64 ;;
    x86_64) DENO_TRIPLE=x86_64-apple-darwin; FF_WHEEL_PLAT=macosx_10_9_x86_64 ;;
    *) echo "unsupported CPU: $ARCH" >&2; exit 1 ;;
esac
VERSION="$(sed -n 's/^__version__ = "\(.*\)"/\1/p' "$ROOT/muzak.py")"
[ $TESTING = 1 ] && VERSION="$TEST_VERSION"
echo "Muzakk Player $VERSION for macOS ($ARCH)"

# --- Python environment --------------------------------------------------------- #
VENV="$OUT/venv"
if [ ! -x "$VENV/bin/python" ]; then
    "$PY" -m venv "$VENV"
fi
"$VENV/bin/python" -m pip install --quiet --upgrade pip
"$VENV/bin/python" -m pip install --quiet pyinstaller -r "$ROOT/requirements.txt"
"$VENV/bin/python" -c "import tkinter; tkinter.Tcl()" || {
    echo "This Python has no working Tk; use the python.org installer or 'brew install python-tk'" >&2
    exit 1; }

# --- ffmpeg + deno --------------------------------------------------------------- #
BIN="${MUZAKK_MAC_BIN:-$OUT/bin}"
mkdir -p "$BIN"
if [ ! -x "$BIN/ffmpeg" ]; then
    TMP="$(mktemp -d)"
    "$VENV/bin/python" -m pip download --quiet --no-deps --only-binary=:all: \
        --platform "$FF_WHEEL_PLAT" -d "$TMP" imageio-ffmpeg
    (cd "$TMP" && unzip -q imageio_ffmpeg-*.whl 'imageio_ffmpeg/binaries/ffmpeg-*')
    cp "$TMP"/imageio_ffmpeg/binaries/ffmpeg-* "$BIN/ffmpeg"
    chmod +x "$BIN/ffmpeg"
    rm -rf "$TMP"
fi
if [ ! -x "$BIN/deno" ]; then
    TMP="$(mktemp -d)"
    curl -fsSL -o "$TMP/deno.zip" \
        "https://github.com/denoland/deno/releases/latest/download/deno-$DENO_TRIPLE.zip"
    unzip -q "$TMP/deno.zip" -d "$TMP"
    cp "$TMP/deno" "$BIN/deno"
    chmod +x "$BIN/deno"
    rm -rf "$TMP"
fi
"$BIN/ffmpeg" -hide_banner -version | head -1
"$BIN/deno" --version | head -1

# --- PyInstaller ------------------------------------------------------------------ #
EXTRA=()
if [ $TESTING = 1 ]; then
    echo "private test build - downloads enabled" > "$OUT/DOWNLOADS_ENABLED"
    EXTRA+=(--add-data "$OUT/DOWNLOADS_ENABLED:.")
fi
rm -rf "$OUT/dist" "$OUT/work"
"$VENV/bin/python" -m PyInstaller --noconfirm --clean --windowed \
    --name "Muzakk Player" \
    --osx-bundle-identifier com.muzakk.player \
    --icon "$ROOT/assets/muzakk-256.png" \
    --add-data "$ROOT/assets:assets" \
    --add-binary "$BIN/ffmpeg:bin" \
    --add-binary "$BIN/deno:bin" \
    --collect-submodules yt_dlp --collect-all yt_dlp_ejs \
    --exclude-module PyInstaller --exclude-module pip --exclude-module setuptools \
    ${EXTRA[@]+"${EXTRA[@]}"} \
    --distpath "$OUT/dist" --workpath "$OUT/work" --specpath "$OUT" \
    "$ROOT/muzak.py"

APP="$OUT/dist/Muzakk Player.app"
PLIST="$APP/Contents/Info.plist"
plutil -replace CFBundleShortVersionString -string "$VERSION" "$PLIST"
plutil -replace CFBundleVersion -string "$VERSION" "$PLIST"
plutil -replace NSHighResolutionCapable -bool true "$PLIST"
plutil -replace LSMinimumSystemVersion -string "11.0" "$PLIST"
plutil -replace CFBundleDocumentTypes -json \
    '[{"CFBundleTypeName":"Audio","CFBundleTypeRole":"Viewer","LSHandlerRank":"Alternate","LSItemContentTypes":["public.mp3","org.xiph.flac","com.microsoft.waveform-audio"]}]' \
    "$PLIST"
# Info.plist changed, so the (ad-hoc) signature must be redone. Not notarized: on
# first launch right-click the app > Open, or run: xattr -cr "/Applications/Muzakk Player.app"
codesign --force --deep --sign - "$APP"
codesign --verify --deep --strict "$APP"

# smoke test (no window): the frozen app imports everything, finds the bundled
# ffmpeg/deno and tries 3 s of YouTube audio. A YouTube failure is only reported.
SELFTEST_HOME="$(mktemp -d)"
HOME="$SELFTEST_HOME" "$APP/Contents/MacOS/Muzakk Player" --yt-selftest || true
cat "$SELFTEST_HOME/Library/Application Support/Muzakk Player/yt-selftest.txt"
grep -q "^ffmpeg: .*Muzakk Player.app" \
    "$SELFTEST_HOME/Library/Application Support/Muzakk Player/yt-selftest.txt"
rm -rf "$SELFTEST_HOME"

# --- DMG -------------------------------------------------------------------------- #
DMG="$OUT/Muzakk-Player-$VERSION-macOS-$ARCH.dmg"
STAGE="$OUT/dmg"
rm -rf "$STAGE" "$DMG"
mkdir -p "$STAGE"
cp -R "$APP" "$STAGE/"
ln -s /Applications "$STAGE/Applications"
hdiutil create -volname "Muzakk Player $VERSION" -srcfolder "$STAGE" -ov -format UDZO "$DMG"
rm -rf "$STAGE"
echo "DMG: $DMG"
