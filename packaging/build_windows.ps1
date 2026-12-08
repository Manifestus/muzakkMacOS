# Builds "Muzakk Player" for Windows: PyInstaller app folder, then Inno Setup installer.
#   powershell -ExecutionPolicy Bypass -File packaging\build_windows.ps1 [-Python <python.exe>] [-Bin <dir>] [-Testing]
# -Testing builds the PRIVATE test variant (3.5) with YouTube downloads and
# 'Move to Muzakk Files' switched on, into build\testing. Never distribute it.
# The Python used needs: pyinstaller miniaudio mutagen numpy sounddevice pillow "yt-dlp[default]"
# -Bin must hold ffmpeg.exe and deno.exe (bundled for YouTube streaming).
param(
    [string]$Python = "$env:LOCALAPPDATA\Programs\muzakk-build\venv\Scripts\python.exe",
    [string]$Bin = "$env:LOCALAPPDATA\Programs\muzakk-build\bin",
    [string]$Iscc = "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe",
    [switch]$Testing,
    [string]$TestVersion = "3.5"
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$build = Join-Path $root "build"
$dist = Join-Path $build "dist"
$work = Join-Path $build "work"
$extra = @()
$isccArgs = @()
if ($Testing) {
    $tb = Join-Path $build "testing"
    New-Item -ItemType Directory -Force $tb | Out-Null
    $marker = Join-Path $tb "DOWNLOADS_ENABLED"
    Set-Content -Path $marker -Value "private test build - downloads enabled" -Encoding utf8
    $dist = Join-Path $tb "dist"
    $work = Join-Path $tb "work"
    $extra = @("--add-data", "$marker;.")
    $isccArgs = @("/DAppVersion=$TestVersion", "/DDistDir=$dist", "/DOutDir=$(Join-Path $tb 'installer')")
}

foreach ($exe in "ffmpeg.exe", "deno.exe") {
    if (-not (Test-Path (Join-Path $Bin $exe))) { throw "$exe not found in $Bin" }
}

& $Python -m PyInstaller --noconfirm --clean --windowed `
    --name "Muzakk Player" `
    --icon (Join-Path $root "assets\muzakk.ico") `
    --version-file (Join-Path $PSScriptRoot "version_info.txt") `
    --add-data "$(Join-Path $root 'assets');assets" `
    --add-binary "$(Join-Path $Bin 'ffmpeg.exe');bin" `
    --add-binary "$(Join-Path $Bin 'deno.exe');bin" `
    --collect-submodules yt_dlp --collect-all yt_dlp_ejs `
    --exclude-module PyInstaller --exclude-module pip --exclude-module setuptools `
    @extra `
    --distpath $dist --workpath $work `
    --specpath $build `
    (Join-Path $root "muzak.py")
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }

& $Iscc @isccArgs (Join-Path $PSScriptRoot "muzakk.iss")
if ($LASTEXITCODE -ne 0) { throw "Inno Setup failed" }
Write-Host "Installer: $(if ($Testing) { Join-Path $build 'testing\installer' } else { Join-Path $build 'installer' })"
