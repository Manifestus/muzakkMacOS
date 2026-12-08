#!/usr/bin/env python3
"""Build an Arch Linux package (muzakk-player-<ver>-1-x86_64.pkg.tar.zst) on any OS.

    python packaging/build_arch.py [--testing [--test-version 3.5]]

--testing builds the private 3.5 variant (YouTube downloads + Muzakk Files on) by
bundling the DOWNLOADS_ENABLED marker next to muzak.py. Never distribute it.

Install on Arch with:  sudo pacman -U muzakk-player-*.pkg.tar.zst

Layout:
    /usr/bin/muzakk-player                      launcher script
    /usr/lib/muzakk-player/muzak.py             the app
    /usr/lib/muzakk-player/vendor/              miniaudio + sounddevice (not in the Arch repos)
    /usr/share/applications/, icons/hicolor/    desktop integration

miniaudio's compiled module is Python-version specific, so the builds for every
supported CPython (3.11-3.15) are bundled side by side under their versioned
extension-module names; Python picks the one matching the system interpreter.
Everything else comes from official Arch packages (see DEPENDS).
Needs network access (pip download) and either the `zstandard` module or a
`zstd` executable.
"""
import gzip
import hashlib
import io
import re
import shutil
import subprocess
import sys
import tarfile
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "build" / "arch"
WHEELS = OUT / "wheels"

PKGNAME = "muzakk-player"
PKGREL = "1"
ARCH = "x86_64"
PKGDESC = "Keyboard-driven, gapless MP3/FLAC music player with YouTube streaming and a colourful GUI"
DEPENDS = ["python", "python-numpy", "python-cffi", "python-mutagen", "python-pillow", "python-gobject", "tk", "portaudio",
           "yt-dlp", "ffmpeg", "deno",
           "ttf-dejavu"]
PYVERS = ["3.11", "3.12", "3.13", "3.14", "3.15"]
MINIAUDIO = "1.73"
SOUNDDEVICE = "0.5.6"

LAUNCHER = """#!/bin/sh
export PYTHONPATH="/usr/lib/muzakk-player/vendor${PYTHONPATH:+:$PYTHONPATH}"
exec /usr/bin/python3 /usr/lib/muzakk-player/muzak.py "$@"
"""

DESKTOP = """[Desktop Entry]
Type=Application
Name=Muzakk Player
GenericName=Music Player
Comment=Keyboard-driven gapless MP3/FLAC player
Exec=muzakk-player %F
Icon=muzakk-player
Terminal=false
Categories=AudioVideo;Audio;Player;
MimeType=audio/mpeg;audio/flac;audio/x-flac;
Keywords=music;mp3;flac;player;gapless;
StartupWMClass=Muzakk-player
"""


def version():
    m = re.search(r'^__version__ = "([^"]+)"', (ROOT / "muzak.py").read_text("utf-8"), re.M)
    return m.group(1)


def fetch_wheels():
    WHEELS.mkdir(parents=True, exist_ok=True)
    pip = [sys.executable, "-m", "pip", "download", "--quiet", "--disable-pip-version-check",
           "--no-deps", "--only-binary=:all:", "-d", str(WHEELS)]
    for v in PYVERS:
        if not list(WHEELS.glob(f"miniaudio-{MINIAUDIO}-cp{v.replace('.', '')}-cp*manylinux*.whl")):
            subprocess.run(pip + ["--platform", "manylinux_2_28_x86_64", "--python-version", v,
                                  "--implementation", "cp", f"miniaudio=={MINIAUDIO}"], check=True)
    if not list(WHEELS.glob(f"sounddevice-{SOUNDDEVICE}-py3-none-any.whl")):
        subprocess.run(pip + ["--platform", "any", f"sounddevice=={SOUNDDEVICE}"], check=True)


def collect(testing=False):
    """Return {archive path: (bytes, mode)} for every file in the package."""
    files = {}
    lib = "usr/lib/muzakk-player"
    if testing:
        files[f"{lib}/DOWNLOADS_ENABLED"] = (b"private test build - downloads enabled\n", 0o644)
    files["usr/bin/muzakk-player"] = (LAUNCHER.encode(), 0o755)
    files[f"{lib}/muzak.py"] = ((ROOT / "muzak.py").read_bytes(), 0o644)
    files[f"{lib}/assets/muzakk.png"] = ((ROOT / "assets" / "muzakk.png").read_bytes(), 0o644)
    files[f"{lib}/assets/CHANGELOG.md"] = ((ROOT / "assets" / "CHANGELOG.md").read_bytes(), 0o644)
    for bgf in sorted((ROOT / "assets" / "backgrounds").glob("*.jpg")):     # track-list pictures
        files[f"{lib}/assets/backgrounds/{bgf.name}"] = (bgf.read_bytes(), 0o644)
    for v in PYVERS:
        tag = v.replace(".", "")
        whl = next(WHEELS.glob(f"miniaudio-{MINIAUDIO}-cp{tag}-cp{tag}-manylinux*.whl"))
        with zipfile.ZipFile(whl) as z:
            files[f"{lib}/vendor/miniaudio.py"] = (z.read("miniaudio.py"), 0o644)
            so = next(n for n in z.namelist() if n.startswith("_miniaudio") and n.endswith(".so"))
            files[f"{lib}/vendor/_miniaudio.cpython-{tag}-x86_64-linux-gnu.so"] = (z.read(so), 0o755)
    with zipfile.ZipFile(next(WHEELS.glob(f"sounddevice-{SOUNDDEVICE}-py3-none-any.whl"))) as z:
        for n in ("sounddevice.py", "_sounddevice.py"):
            files[f"{lib}/vendor/{n}"] = (z.read(n), 0o644)
    files["usr/share/applications/muzakk-player.desktop"] = (DESKTOP.encode(), 0o644)
    for sz in (32, 48, 64, 128, 256):
        files[f"usr/share/icons/hicolor/{sz}x{sz}/apps/muzakk-player.png"] = (
            (ROOT / "assets" / f"muzakk-{sz}.png").read_bytes(), 0o644)
    files["usr/share/doc/muzakk-player/README.md"] = ((ROOT / "README.md").read_bytes(), 0o644)
    return files


def dirs_of(paths):
    out = set()
    for p in paths:
        parts = p.split("/")[:-1]
        for i in range(1, len(parts) + 1):
            out.add("/".join(parts[:i]))
    return sorted(out)


def mtree(entries, now):
    lines = ["#mtree", "/set type=file uid=0 gid=0 mode=644"]
    for name, data, mode, is_dir in entries:
        if is_dir:
            lines.append(f"./{name} time={now}.0 mode={mode:o} type=dir")
        else:
            m = "" if mode == 0o644 else f" mode={mode:o}"
            lines.append(f"./{name} time={now}.0{m} size={len(data)} "
                         f"md5digest={hashlib.md5(data).hexdigest()} "
                         f"sha256digest={hashlib.sha256(data).hexdigest()}")
    raw = ("\n".join(lines) + "\n").encode()
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb", mtime=now) as g:
        g.write(raw)
    return buf.getvalue()


def zstd_compress(data):
    try:
        import zstandard
        return zstandard.ZstdCompressor(level=19).compress(data)
    except ImportError:
        exe = shutil.which("zstd") or next((p for p in (r"C:\msys64\usr\bin\zstd.exe",)
                                            if Path(p).exists()), None)
        if not exe:
            sys.exit("Need the 'zstandard' Python module or a 'zstd' executable.")
        return subprocess.run([exe, "-19", "-q", "-c", "-"], input=data,
                              stdout=subprocess.PIPE, check=True).stdout


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--testing", action="store_true")
    ap.add_argument("--test-version", default="3.5")
    args = ap.parse_args()
    ver = f"{args.test_version if args.testing else version()}-{PKGREL}"
    fetch_wheels()
    files = collect(args.testing)
    now = int(time.time())
    installed = sum(len(d) for d, _ in files.values())

    pkginfo = "\n".join([
        "# Generated by Muzakk Player packaging/build_arch.py",
        f"pkgname = {PKGNAME}", f"pkgbase = {PKGNAME}", "xdata = pkgtype=pkg",
        f"pkgver = {ver}", f"pkgdesc = {PKGDESC}", f"builddate = {now}",
        "packager = Muzakk Player build script", f"size = {installed}", f"arch = {ARCH}",
        "license = LicenseRef-custom", *[f"depend = {d}" for d in DEPENDS]]) + "\n"

    entries = [(".PKGINFO", pkginfo.encode(), 0o644, False)]
    for d in dirs_of(files):
        entries.append((d, b"", 0o755, True))
    for name in sorted(files):
        data, mode = files[name]
        entries.append((name, data, mode, False))
    entries.sort(key=lambda e: (e[0] != ".PKGINFO", e[0]))
    entries.insert(1, (".MTREE", mtree(entries, now), 0o644, False))

    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.GNU_FORMAT) as tar:
        for name, data, mode, is_dir in entries:
            ti = tarfile.TarInfo(name)
            ti.uid = ti.gid = 0
            ti.uname = ti.gname = "root"
            ti.mtime = now
            ti.mode = mode
            if is_dir:
                ti.type = tarfile.DIRTYPE
                tar.addfile(ti)
            else:
                ti.size = len(data)
                tar.addfile(ti, io.BytesIO(data))

    OUT.mkdir(parents=True, exist_ok=True)
    out = OUT / f"{PKGNAME}-{ver}-{ARCH}.pkg.tar.zst"
    out.write_bytes(zstd_compress(buf.getvalue()))
    print(out)


if __name__ == "__main__":
    main()
