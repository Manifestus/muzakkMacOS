# Builds the Muzakk Player Android APK (signed release).
#   powershell -ExecutionPolicy Bypass -File packaging\build_android.ps1
# Needs a JDK 17 and the Android SDK (platform 35, build-tools 35). Defaults are the
# portable installs under %LOCALAPPDATA%; override with -JavaHome / -Sdk.
# On first run a signing key is created in android\ (keep it: Android only accepts
# updates signed with the same key).
param(
    [string]$JavaHome = (Get-ChildItem "$env:LOCALAPPDATA\Programs\jdk17x" -Directory -ErrorAction SilentlyContinue | Select-Object -First 1).FullName,
    [string]$Sdk = "$env:LOCALAPPDATA\Android\Sdk",
    [string]$Gradle = "$env:LOCALAPPDATA\Programs\gradle-8.11.1\bin\gradle.bat"
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$proj = Join-Path $root "android"
$out = Join-Path $root "build\android"

if (-not $JavaHome -or -not (Test-Path "$JavaHome\bin\java.exe")) { throw "JDK 17 not found; pass -JavaHome" }
if (-not (Test-Path "$Sdk\platforms\android-35")) { throw "Android SDK (platform 35) not found; pass -Sdk" }
$env:JAVA_HOME = $JavaHome
$env:ANDROID_HOME = $Sdk
$env:Path = "$JavaHome\bin;$env:Path"

# SDK location for Gradle (forward slashes avoid .properties escaping)
Set-Content -Encoding ascii (Join-Path $proj "local.properties") "sdk.dir=$($Sdk -replace '\\','/')"

# signing key, created once
$props = Join-Path $proj "keystore.properties"
if (-not (Test-Path $props)) {
    $pw = -join ((48..57) + (65..90) + (97..122) | Get-Random -Count 24 | ForEach-Object { [char]$_ })
    & "$JavaHome\bin\keytool.exe" -genkeypair -keystore (Join-Path $proj "muzakk-release.jks") `
        -alias muzakk -keyalg RSA -keysize 4096 -validity 36500 `
        -storepass $pw -keypass $pw -dname "CN=Muzakk Player"
    if ($LASTEXITCODE -ne 0) { throw "keytool failed" }
    Set-Content -Encoding ascii $props @"
storeFile=muzakk-release.jks
storePassword=$pw
keyAlias=muzakk
keyPassword=$pw
"@
}

# Gradle wrapper, generated once from a local Gradle
if (-not (Test-Path (Join-Path $proj "gradlew.bat"))) {
    Push-Location $proj
    try { & $Gradle wrapper --gradle-version 8.11.1 --no-daemon; if ($LASTEXITCODE -ne 0) { throw "gradle wrapper failed" } }
    finally { Pop-Location }
}

Push-Location $proj
try {
    & .\gradlew.bat assembleRelease --no-daemon
    if ($LASTEXITCODE -ne 0) { throw "Gradle build failed" }
} finally { Pop-Location }

$ver = (Get-Content (Join-Path $root "android\version.txt") -Raw).Trim()
New-Item -ItemType Directory -Force $out | Out-Null
$apk = Join-Path $out "Muzakk-Player-$ver.apk"
Copy-Item (Join-Path $proj "app\build\outputs\apk\release\app-release.apk") $apk -Force
Write-Host "APK: $apk"
