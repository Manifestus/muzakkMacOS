#!/bin/sh
# Builds the Windows installer of Muzakk Player on Linux, under Wine
# (the same steps as packaging/build_windows.ps1 -Testing: the PRIVATE
# downloads-enabled variant). Usage: build_windows.sh <version>
# Output: <source>/build/testing/installer/Muzakk-Player-<version>-Setup.exe
set -e
VER="${1:?version}"
B="${MUZAKK_BUILD:?set MUZAKK_BUILD to the folder holding wineprefix/ and bin/ffmpeg.exe, bin/deno.exe}"
SRC="$(cd "$(dirname "$0")/.." && pwd)"
export WINEPREFIX=$B/wineprefix WINEDEBUG=-all
w() { winepath -w "$1"; }
TB="$SRC/build/testing"
rm -rf "$TB/dist" "$TB/work" "$TB/installer"
mkdir -p "$TB"
printf 'private test build - downloads enabled\n' > "$TB/DOWNLOADS_ENABLED"
cd "$SRC"
wine 'C:\Python312\python.exe' -m PyInstaller --noconfirm --clean --windowed \
    --name "Muzakk Player" \
    --icon "$(w "$SRC/assets/muzakk.ico")" \
    --version-file "$(w "$SRC/packaging/version_info.txt")" \
    --add-data "$(w "$SRC/assets");assets" \
    --add-binary "$(w "$B/bin/ffmpeg.exe");bin" \
    --add-binary "$(w "$B/bin/deno.exe");bin" \
    --collect-submodules yt_dlp --collect-all yt_dlp_ejs \
    --exclude-module PyInstaller --exclude-module pip --exclude-module setuptools \
    --add-data "$(w "$TB/DOWNLOADS_ENABLED");." \
    --distpath "$(w "$TB/dist")" --workpath "$(w "$TB/work")" --specpath "$(w "$SRC/build")" \
    "$(w "$SRC/muzak.py")"
wine 'C:\InnoSetup6\ISCC.exe' "/DAppVersion=$VER" "/DDistDir=$(w "$TB/dist")" \
    "/DOutDir=$(w "$TB/installer")" "$(w "$SRC/packaging/muzakk.iss")"
ls -la "$TB/installer"
