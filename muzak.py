"""Muzakk Player - a small, stylized, keyboard-driven GUI music player.

Plays MP3 and FLAC, always gapless. Artists/albums on the left, tracks on the
right, and a command bar: press / and type commands like a Discord music bot
(/play <song>, /skip, /queue <album>, /vol 60 ...). Press ? for everything.
Anything /play can't find in the library is streamed from YouTube instead
(yt-dlp finds it, ffmpeg decodes it; audio only, nothing is saved).
"""

# =========================================================================== #
# FILE MAP (for humans and AI agents; full guide in docs/ARCHITECTURE.md)
# Build 3.0. Sections are marked with "# ---- #" banner comments, in order:
#   Globals/paths/fonts -> Themes (C palette, derive_palette, recolor)
#   -> Library (read_track, load/save_json) -> YouTube (class YouTube, yt-dlp
#   self-update via _PyzFirst) -> Downloads/Muzakk Files (gated by DOWNLOADS)
#   -> Engine (gapless decoder thread + PortAudio callback, speed, Reverb)
#   -> Widgets (RichLine, SeekBar, TrackList multi-select)
#   -> Muzakk Editor (Src, Clip, Editor timeline) -> ThemeDesigner
#   -> class Muzak(tk.Tk) main window (commands are c_<name> methods)
#   -> yt_selftest(), main().
# Threading rule: workers never touch Tk; use Muzak.bg(work, done), results
# are delivered on the UI thread by Muzak.tick() (also drains engine.events).
# Run from source with MUZAKK_DOWNLOADS=1 to get the download features.
# =========================================================================== #

import difflib
import importlib.machinery
import json
import math
import os
import platform
import queue
import random
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import types
import tkinter as tk
import tkinter.font as tkfont
import unicodedata
from pathlib import Path
from tkinter import ttk

try:
    import miniaudio as ma
    import mutagen
    from mutagen.easyid3 import EasyID3
    EasyID3.RegisterTXXXKey("muzakked", "MUZAKKED")
    import numpy as np
    import sounddevice as sd
except ImportError:
    print("Missing dependencies. Run:  pip install -r requirements.txt")
    sys.exit(1)
try:                                    # Pillow: background pictures (optional)
    from PIL import Image, ImageTk
except ImportError:
    Image = ImageTk = None

APP_NAME = "Muzakk Player"
__version__ = "3.7.0"
EXTENSIONS = {".mp3", ".flac", ".wav"}
ALL_ARTISTS = "\u0000all"
YT_HISTORY = "\u0000yt"         # side-tree ids; playlists are "p\x01<name>"
PLAYLISTS = "\u0000pl"
HISTORY_MAX = 300


def _data_dir():
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home()))
        new, old = base / APP_NAME, base / "Muzak"
    elif sys.platform == "darwin":
        new = Path.home() / "Library" / "Application Support" / APP_NAME
        old = Path.home() / "Muzak"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
        new, old = base / "muzakk-player", Path.home() / "Muzak"
    if not new.exists() and (old / "library.json").exists():    # carry over pre-1.0 data
        try:
            import shutil
            shutil.copytree(old, new)
        except Exception:
            pass
    return new


DATA_DIR = _data_dir()
LIBRARY_FILE = DATA_DIR / "library.json"
SETTINGS_FILE = DATA_DIR / "settings.json"
HISTORY_FILE = DATA_DIR / "youtube_history.json"
PLAYLISTS_FILE = DATA_DIR / "playlists.json"
DOWNLOADS_FILE = DATA_DIR / "downloads.json"   # YouTube songs saved to disk (test builds)
PRESETS_FILE = DATA_DIR / "presets.json"       # 3.3: speed/reverb/pitch/... saved per song
ANALYSIS_FILE = DATA_DIR / "analysis.json"     # 3.3: tempo / key per song (experimental features)
# bundled resources (PyInstaller unpacks to _MEIPASS; otherwise next to this file)
RES_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))

# Theme: dark terminal palette with Claude-orange accents. Fonts are chosen at
# startup by pick_fonts(); these are the Windows defaults.
MONO = "Consolas"            # layout font (verified glyphs: ♪ ► ● ○ █ ░ │ └ … ← →)
SYM = "Segoe UI Symbol"      # decorative glyphs only (✻ ✶ ❯ ✓ ✗)


def pick_fonts(root):
    """Choose installed monospace + symbol fonts (needs a Tk root)."""
    global MONO, SYM
    have = set(tkfont.families(root))
    if sys.platform == "win32":
        mono_pref, sym_pref = ["Consolas", "Cascadia Mono", "Courier New"], ["Segoe UI Symbol"]
    elif sys.platform == "darwin":
        mono_pref = ["Menlo", "SF Mono", "Monaco", "DejaVu Sans Mono", "Courier New"]
        sym_pref = ["Apple Symbols", "Menlo", "DejaVu Sans"]
    else:
        mono_pref = ["DejaVu Sans Mono", "JetBrains Mono", "Noto Sans Mono", "Liberation Mono",
                     "Hack", "Ubuntu Mono", "Source Code Pro"]
        sym_pref = ["DejaVu Sans", "Noto Sans Symbols 2", "Noto Sans Symbols", "Symbola"]
    MONO = next((f for f in mono_pref if f in have), "TkFixedFont")
    SYM = next((f for f in sym_pref if f in have), MONO)
C = {
    "bg": "#141413", "panel": "#1c1c1a", "line": "#2e2e2b",
    "fg": "#ecebe6", "dim": "#8b8a84", "faint": "#5a5954",
    "claude": "#d97757", "claude_hi": "#f2a582",
    "green": "#4eba65", "cyan": "#4fd6e8", "blue": "#7aa2f7",
    "purple": "#b48cff", "pink": "#f472b6", "yellow": "#e8c468", "red": "#ff6b80",
    "cur_bg": "#1f3150", "cur_bg_idle": "#242a33", "play_bg": "#2b1d17", "bar_bg": "#2a2a27",
    "yt_title": "#ffb0b0", "drop_bg": "#3a2a12", "sel_bg": "#18263d", "sel_bg_idle": "#1f242b",
    "dl_title": "#b9f0c6", "mz_title": "#c4d3ff",
}
GRADIENT = [C["claude"], C["pink"], C["purple"], C["blue"]]
SPINNER = "·✢✳✶✻✽✻✶✳✢"   # · ✢ ✳ ✶ ✻ ✽ ...
VERBS = ["Grooving", "Vibing", "Jamming", "Bopping", "Noodling", "Shredding", "Boogieing",
         "Rocking", "Swaying", "Humming", "Headbanging", "Moonwalking", "Riffing", "Crooning"]


# --------------------------------------------------------------------------- #
# Themes
#
# C is the live palette. A theme is a full palette; most themes are derived from
# 14 base roles (THEME_BASE) so every shade stays consistent. Switching themes
# recolours every existing widget in place (apply_theme): each old colour value is
# mapped to the new value of the same key, so palettes are kept free of duplicate
# values (uniquify) to keep that mapping unambiguous.
# --------------------------------------------------------------------------- #
C.update({"hi": "#ffffff", "btn": "#262624", "btn_hover": "#30302d", "head": "#1a1a18",
          "panel2": "#191918", "pl": "#f2d98c"})
for _k, _v in list(C.items()):          # (uniquify is defined below; Claude has no clashes)
    C[_k] = _v.lower()
THEME_ROLES = [("bg", "Background"), ("panel", "Panels"), ("fg", "Text"), ("dim", "Dim text"),
               ("claude", "Accent"), ("claude_hi", "Accent highlight"),
               ("cur_bg", "Selection"), ("hi", "Selected text"),
               ("cyan", "Artists"), ("purple", "Albums"), ("yellow", "Times, notes"),
               ("green", "Good, downloaded"), ("red", "Errors, YouTube"),
               ("pink", "Volume, YouTube artists"), ("blue", "Muzakked, links")]
THEME_BASE = {
    "Claude": {k: C[k] for k, _ in THEME_ROLES},
    "Forest": {"bg": "#12170f", "panel": "#1a2116", "fg": "#e2e4d0", "dim": "#9ea58a",
               "claude": "#8c9a4a", "claude_hi": "#c9d38a", "cur_bg": "#3a4a28", "hi": "#f4f6e6",
               "cyan": "#a8c47e", "purple": "#c4ab7c", "yellow": "#d6b25a", "green": "#73ac5c",
               "red": "#c0663f", "pink": "#b38a5c", "blue": "#86a17c"},
    "Halo Reach": {"bg": "#081833", "panel": "#0d2244", "fg": "#dce9ff", "dim": "#8ba6d3",
             "claude": "#38ccff", "claude_hi": "#a2eaff", "cur_bg": "#1b3f78", "hi": "#ffffff",
             "cyan": "#5ae2ff", "purple": "#bcaaff", "yellow": "#d3c6ff", "green": "#5ff0d2",
             "red": "#ff74ad", "pink": "#c9a0ff", "blue": "#71a9ff"},
    "PlayStation": {"bg": "#05070f", "panel": "#0b1020", "fg": "#dfe6f5", "dim": "#8793b0",
                    "claude": "#4f8dff", "claude_hi": "#a9c8ff", "cur_bg": "#1c2f5e",
                    "hi": "#ffffff", "cyan": "#8fc4f2", "purple": "#b3a7e8",
                    "yellow": "#c9d2e6", "green": "#40e2a0", "red": "#ff6666",
                    "pink": "#ff8df4", "blue": "#6f9dff"},
    "Demon's Souls": {"bg": "#0b0a08", "panel": "#13110d", "fg": "#e2d5b5", "dim": "#9d8d6b",
                  "claude": "#d1a42b", "claude_hi": "#f2d170", "cur_bg": "#3b301d", "hi": "#fff4d6",
                  "cyan": "#c8a36a", "purple": "#a98b5b", "yellow": "#e8c048", "green": "#a9a157",
                  "red": "#b4463a", "pink": "#cb8b48", "blue": "#8e7c5d"},
    "Bloodborne": {"bg": "#070506", "panel": "#100b0c", "fg": "#e6dcd6", "dim": "#9a8a86",
                   "claude": "#b3122e", "claude_hi": "#e0475f", "cur_bg": "#4a0f19",
                   "hi": "#ffe9ec", "cyan": "#c7a49a", "purple": "#9b6b7a", "yellow": "#c99a5b",
                   "green": "#8a9a6a", "red": "#d0213e", "pink": "#a8324a", "blue": "#7d6a8f"},
    "Bodycam": {"bg": "#2a2c2b", "panel": "#323533", "fg": "#c9ccc5", "dim": "#8a8f88",
                "claude": "#a3a88f", "claude_hi": "#d1d4bf", "cur_bg": "#4b5049", "hi": "#f0f2ea",
                "cyan": "#9aa7a6", "purple": "#a39a8c", "yellow": "#b8b08a", "green": "#8f9c7c",
                "red": "#a87468", "pink": "#9e8a80", "blue": "#8495a0"},
    "Matrix": {"bg": "#000000", "panel": "#020902", "fg": "#00e83c", "dim": "#00a12a",
               "claude": "#00ff41", "claude_hi": "#b4ffc4", "cur_bg": "#063d14", "hi": "#b4ffc4",
               "cyan": "#00e83c", "purple": "#00e83c", "yellow": "#00ff41", "green": "#00ff41",
               "red": "#00e83c", "pink": "#00e83c", "blue": "#00e83c"},
    "Windows Classic": {"bg": "#c0c0c0", "panel": "#d4d0c8", "fg": "#000000", "dim": "#404040",
                        "claude": "#000080", "claude_hi": "#0000c0", "cur_bg": "#000080",
                        "hi": "#ffffff", "cyan": "#000000", "purple": "#000000",
                        "yellow": "#000000", "green": "#006400", "red": "#a00000",
                        "pink": "#800080", "blue": "#000080"},
}
# Themes whose selection is a strong colour: the whole selected row takes the
# "selected text" colour (white on Windows blue, light green on Matrix).
SOLID_SELECTION = {"Matrix", "Windows Classic"}
# Pictures shown behind the whole player window (assets/backgrounds); the owner can swap or
# remove them per theme in the Themes menu (settings "backgrounds").
THEME_BACKGROUNDS = {"Halo Reach": "halo-reach.jpg", "PlayStation": "playstation.jpg"}
BG_MAX_SIDE = 2560              # stored pictures are scaled down to this
DEFAULT_THEME = "Halo Reach"    # the look of the very first launch (no settings yet)
BG_DIM = 0.6                    # how far a picture is faded into the theme colour...
THEME_BG_DIM = {"PlayStation": 0.7, "Halo Reach": 0.5}   # ...unless the theme says otherwise
THEME_STATE = {"name": "Claude", "solid_sel": False}


def _blend(c1, c2, t):
    a = [int(c1[k:k + 2], 16) for k in (1, 3, 5)]
    b = [int(c2[k:k + 2], 16) for k in (1, 3, 5)]
    return "#%02x%02x%02x" % tuple(round(x + (y - x) * t) for x, y in zip(a, b))


def derive_palette(b):
    """A full palette from the base roles."""
    bl = _blend
    p = {k: v.lower() for k, v in b.items()}
    p.update(line=bl(b["bg"], b["fg"], .13), faint=bl(b["bg"], b["fg"], .36),
             cur_bg_idle=bl(b["bg"], b["cur_bg"], .6), play_bg=bl(b["bg"], b["claude"], .15),
             bar_bg=bl(b["bg"], b["fg"], .09), yt_title=bl(b["fg"], b["red"], .4),
             drop_bg=bl(b["bg"], b["yellow"], .22), sel_bg=bl(b["bg"], b["cur_bg"], .8),
             sel_bg_idle=bl(b["bg"], b["cur_bg"], .4), dl_title=bl(b["fg"], b["green"], .4),
             mz_title=bl(b["fg"], b["blue"], .4), btn=bl(b["bg"], b["fg"], .08),
             btn_hover=bl(b["bg"], b["fg"], .14), head=bl(b["bg"], b["fg"], .035),
             panel2=bl(b["bg"], b["fg"], .025), pl=bl(b["fg"], b["yellow"], .55))
    return p


THEMES = {"Claude": dict(C)}
THEMES.update({name: derive_palette(base) for name, base in THEME_BASE.items() if name != "Claude"})


def _lum(c):
    r, g, b = (int(c[i:i + 2], 16) / 255 for i in (1, 3, 5))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(c1, c2):
    """How far apart two colours are in brightness (0 - 1)."""
    return abs(_lum(c1) - _lum(c2))


_HEADINGS = []     # (widget, background palette key) of every heading, for theme changes
FONT_SAMPLE = "Muzakk Player 0123456789\n♪ ► ● ○ … ← →"
# Font sizes of the player's areas (theme editor, setting "font_sizes"):
# (key, label, default size). Widgets join an area with Muzak._sized.
FONT_AREAS = [("header", "Title bar", 11), ("side", "Side panel", 10),
              ("list", "Song list", 10), ("now", "Now playing", 12),
              ("status", "Status line", 10), ("log", "Messages", 10),
              ("command", "Command box", 11), ("footer", "Hints and footer", 9)]
FONT_SIZE_MIN, FONT_SIZE_MAX = 7, 24
FONT_DEFAULTS = {k: size for k, _, size in FONT_AREAS}


def title_ink(bg_key="bg"):
    """The most readable accent colour for a heading on a palette background."""
    back, picks = C[bg_key], ("claude_hi", "claude", "hi", "fg")
    for k in picks:
        if contrast(C[k], back) >= 0.4:
            return C[k]
    return max((C[k] for k in picks), key=lambda c: contrast(c, back))


def heading(parent, text, bg_key="bg", size=10, sym=False, **kw):
    """A bold title label that stays readable on every theme (refresh_headings)."""
    lab = tk.Label(parent, text=text, font=(SYM if sym else MONO, size, "bold"),
                   fg=title_ink(bg_key), bg=C[bg_key], **kw)
    _HEADINGS.append((lab, bg_key))
    return lab


def refresh_headings():
    keep = []
    for w, k in _HEADINGS:
        try:
            if w.winfo_exists():
                w.configure(fg=title_ink(k))
                keep.append((w, k))
        except tk.TclError:
            pass
    _HEADINGS[:] = keep


def _set_mono(family):
    global MONO
    MONO = family


def refont(w, old, new):
    """Swap a font family on a widget tree: widget options, canvas text items and
    Text tags given as (family, size, ...). Named fonts are changed separately."""
    def swap(spec):
        try:
            parts = w.tk.splitlist(spec)
        except tk.TclError:
            return None
        return (new,) + tuple(parts[1:]) if len(parts) > 1 and parts[0] == old else None
    try:
        if "font" in w.keys():
            f = swap(w.cget("font"))
            if f:
                w.configure(font=f)
    except (tk.TclError, AttributeError):
        pass
    if isinstance(w, tk.Canvas):
        for item in w.find_all():
            if w.type(item) == "text":
                f = swap(w.itemcget(item, "font"))
                if f:
                    w.itemconfigure(item, font=f)
    elif isinstance(w, tk.Text):
        for tag in w.tag_names():
            f = swap(w.tag_cget(tag, "font"))
            if f:
                w.tag_configure(tag, font=f)
    for ch in w.winfo_children():
        refont(ch, old, new)


def tag_tree(w, tag):
    """Put a bindtag in front of a widget and all its children (page key bindings)."""
    if tag not in w.bindtags():
        w.bindtags((tag,) + tuple(w.bindtags()))
    for ch in w.winfo_children():
        tag_tree(ch, tag)


def uniquify(p):
    """Nudge duplicate colour values by one step so old->new remapping stays exact."""
    seen, out = set(), {}
    for k, v in p.items():
        v = v.lower()
        r, g, b = int(v[1:3], 16), int(v[3:5], 16), int(v[5:7], 16)
        n = 0
        while v in seen:
            n += 1
            nb = b + n if b + n <= 255 else b - n
            ng = g if 0 <= nb <= 255 else (g + 1) % 256
            v = "#%02x%02x%02x" % (r, ng, max(0, min(255, nb)))
        seen.add(v)
        out[k] = v
    return out


COLOR_OPTS = ("background", "foreground", "activebackground", "activeforeground",
              "highlightbackground", "highlightcolor", "insertbackground", "selectbackground",
              "selectforeground", "inactiveselectbackground", "disabledforeground", "troughcolor",
              "readonlybackground")


def recolor(w, remap, scope=False):
    """Swap colours on a widget tree: every option/tag/item value found in remap.
    A part with its own palette (own_palette) is only recoloured when the walk
    starts there."""
    pal = getattr(w, "_pal", None)
    if scope is False:
        scope = pal
    elif pal is not scope:
        return
    try:
        keys = set(w.keys())
    except (tk.TclError, AttributeError):
        keys = set()
    for opt in COLOR_OPTS:
        if opt in keys:
            try:
                v = str(w.cget(opt)).lower()
                if v in remap:
                    w.configure({opt: remap[v]})
            except tk.TclError:
                pass
    if isinstance(w, tk.Text):
        for tag in w.tag_names():
            for opt in ("foreground", "background"):
                try:
                    v = str(w.tag_cget(tag, opt)).lower()
                    if v in remap:
                        w.tag_configure(tag, {opt: remap[v]})
                except tk.TclError:
                    pass
    elif isinstance(w, tk.Canvas):
        for item in w.find_all():
            for opt in ("fill", "outline"):
                try:
                    v = str(w.itemcget(item, opt)).lower()
                    if v in remap:
                        w.itemconfigure(item, {opt: remap[v]})
                except tk.TclError:
                    pass
    for ch in w.winfo_children():
        recolor(ch, remap, scope)


def set_palette(new):
    """Make `new` the live palette; returns the old->new colour mapping."""
    new = uniquify(new)
    remap = {}
    for k, v in C.items():
        if k in new and v.lower() != new[k]:
            remap.setdefault(v.lower(), new[k])
    C.update(new)
    GRADIENT[:] = [C["claude"], C["pink"], C["purple"], C["blue"]]
    return remap


class use_palette:
    """3.4: draw with another palette for a moment (the theme editor's preview has
    its own draft palette while the app keeps its theme). `pal` is a full palette
    dict; "_solid_sel" in it stands for THEME_STATE's solid selection."""
    _active = None

    def __init__(self, pal):
        self.pal = pal

    def __enter__(self):
        self.prev = None
        if self.pal is None or use_palette._active is self.pal:
            return self
        self.prev = (dict(C), list(GRADIENT), THEME_STATE["solid_sel"], use_palette._active)
        C.update({k: v for k, v in self.pal.items() if not k.startswith("_")})
        GRADIENT[:] = [C["claude"], C["pink"], C["purple"], C["blue"]]
        THEME_STATE["solid_sel"] = bool(self.pal.get("_solid_sel"))
        use_palette._active = self.pal
        return self

    def __exit__(self, *exc):
        if self.prev is not None:
            c, g, solid, active = self.prev
            C.clear()
            C.update(c)
            GRADIENT[:] = g
            THEME_STATE["solid_sel"] = solid
            use_palette._active = active
        return False


def paletted(fn):
    """Run a drawing method with the widget's own palette (`_pal`), if it has one."""
    import functools

    @functools.wraps(fn)
    def wrap(self, *a, **k):
        pal = getattr(self, "_pal", None)
        if pal is None:
            return fn(self, *a, **k)
        with use_palette(pal):
            return fn(self, *a, **k)
    return wrap


def own_palette(w, pal):
    """Give a widget tree its own palette (see use_palette); recolor() skips it."""
    w._pal = pal
    for ch in w.winfo_children():
        own_palette(ch, pal)


# --------------------------------------------------------------------------- #
# Library
# --------------------------------------------------------------------------- #
def _first(tags, key, default=""):
    try:
        v = tags.get(key)
        if v:
            return str(v[0]).strip()
    except Exception:
        pass
    return default


def _num(s):
    try:
        return int(str(s).split("/")[0])
    except (ValueError, TypeError):
        return 0


# WAV files carry ID3 frames (mutagen has no "easy" view of them)
WAV_FRAMES = {"title": "TIT2", "artist": "TPE1", "albumartist": "TPE2", "album": "TALB",
              "tracknumber": "TRCK", "discnumber": "TPOS", "date": "TDRC", "genre": "TCON"}


RIFF_INFO = {b"INAM": "title", b"IART": "artist", b"IPRD": "album", b"ICRD": "date",
             b"IGNR": "genre", b"ITRK": "tracknumber", b"IPRT": "tracknumber"}


def riff_info(path):
    """The plain LIST/INFO tags of a WAV file (what most programs write) as easy tags."""
    import struct
    out = {}
    try:
        with open(path, "rb") as f:
            if f.read(4) != b"RIFF":
                return out
            f.seek(12)
            while True:
                head = f.read(8)
                if len(head) < 8:
                    break
                cid, size = head[:4], struct.unpack("<I", head[4:])[0]
                if cid == b"LIST" and size <= 1 << 20:
                    data = f.read(size)
                    if data[:4] == b"INFO":
                        i = 4
                        while i + 8 <= len(data):
                            k, n = data[i:i + 4], struct.unpack("<I", data[i + 4:i + 8])[0]
                            text = data[i + 8:i + 8 + n].split(b"\0")[0]
                            text = text.decode("utf-8", "replace").strip()
                            if k in RIFF_INFO and text:
                                out.setdefault(RIFF_INFO[k], [text])
                            i += 8 + n + (n & 1)
                    f.seek(size & 1, 1)
                else:
                    f.seek(size + (size & 1), 1)
    except (OSError, struct.error):
        pass
    return out


def easy_tags(audio):
    """Tags of a mutagen file as {easy key: [text]} (WAV frames are translated)."""
    tags = audio.tags
    if type(audio).__name__ != "WAVE":
        return {} if tags is None else tags
    out = {}
    if tags is None:
        return riff_info(audio.filename)
    for k, v in riff_info(audio.filename).items():
        out[k] = v
    for key, frame in WAV_FRAMES.items():
        f = tags.get(frame)
        if f is not None and getattr(f, "text", None):
            out[key] = [str(f.text[0])]
    if tags.get("TXXX:MUZAKKED") is not None:
        out["muzakked"] = ["1"]
    return out


def write_tags(audio, vals):
    """Set/remove tags given as {easy key: text} and save the file."""
    if audio.tags is None:
        audio.add_tags()
    if type(audio).__name__ == "WAVE":
        from mutagen import id3
        for k, v in vals.items():
            if k == "muzakked":
                audio.tags.delall("TXXX:MUZAKKED")
                if v:
                    audio.tags.add(id3.TXXX(encoding=3, desc="MUZAKKED", text=[v]))
                continue
            frame = WAV_FRAMES.get(k)
            if not frame:
                continue
            audio.tags.delall(frame)
            if v:
                audio.tags.add(getattr(id3, frame)(encoding=3, text=[v]))
    else:
        for k, v in vals.items():
            if v:
                audio.tags[k] = [v]
            elif k in audio.tags:
                del audio.tags[k]
    audio.save()


def stream_facts(info):
    """Codec and bitrate of a resolved YouTube stream, as track-dict fields."""
    codec = str(info.get("acodec") or "").split(".")[0]
    if not codec or codec == "none":
        return {}
    return {"fmt": {"mp4a": "AAC"}.get(codec, codec.upper()),
            "bitrate": round(float(info.get("abr") or info.get("tbr") or 0))}


def audio_facts(path):
    """(format name, bitrate in kbps) of a local file, for the footer: ("FLAC", 1024)."""
    fmt = Path(path).suffix.lstrip(".").upper()
    try:
        info = mutagen.File(path).info
        return fmt, round((getattr(info, "bitrate", 0) or 0) / 1000)
    except Exception:
        return fmt, 0


def process_ram():
    """Memory this program itself is using right now, in bytes (0 if unknown)."""
    try:
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes

            class PMC(ctypes.Structure):
                _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + [
                    (n, ctypes.c_size_t) for n in (
                        "PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage",
                        "QuotaPagedPoolUsage", "QuotaPeakNonPagedPoolUsage",
                        "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage")]
            pmc = PMC()
            pmc.cb = ctypes.sizeof(PMC)
            k32 = ctypes.WinDLL("kernel32")
            k32.GetCurrentProcess.restype = wintypes.HANDLE
            try:
                fn = k32.K32GetProcessMemoryInfo
            except AttributeError:
                fn = ctypes.WinDLL("psapi").GetProcessMemoryInfo
            fn.argtypes = [wintypes.HANDLE, ctypes.POINTER(PMC), wintypes.DWORD]
            if fn(k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb):
                return int(pmc.WorkingSetSize)
            return 0
        with open("/proc/self/statm") as f:
            return int(f.read().split()[1]) * os.sysconf("SC_PAGE_SIZE")
    except Exception:
        return 0


def read_track(path):
    """Return a metadata dict for an audio file, or None if unreadable."""
    try:
        audio = mutagen.File(path, easy=True)
    except Exception:
        audio = None
    if audio is None:
        return None
    tags = easy_tags(audio)
    length = getattr(audio.info, "length", 0) or 0
    p = Path(path)
    return {
        "path": str(p),
        "title": _first(tags, "title", p.stem),
        "artist": _first(tags, "albumartist") or _first(tags, "artist", "Unknown Artist"),
        "track_artist": _first(tags, "artist", ""),
        "muzakked": bool(_first(tags, "muzakked", "")),
        "album": _first(tags, "album", "Unknown Album"),
        "track": _num(_first(tags, "tracknumber", "0")),
        "disc": _num(_first(tags, "discnumber", "0")),
        "length": float(length),
    }


def sort_key(t):
    return (t["artist"].casefold(), t["album"].casefold(), t["disc"], t["track"],
            t["title"].casefold())


def fmt_time(sec):
    sec = max(0, int(sec))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def load_json(path, default):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def save_json(path, data):
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, path)
    except Exception as e:
        print(f"Could not save {path}: {e}")


# --------------------------------------------------------------------------- #
# YouTube streaming
#
# Library paths are file paths; streamed tracks use "yt:<id>" pseudo-paths and
# live in Muzak.yt instead of the library. yt-dlp finds the video and its
# audio-only stream URL, and the Engine pipes that URL through ffmpeg.
#
# YouTube breaks yt-dlp regularly, so yt-dlp must update independently of the
# app: /ytupdate (and a daily background check) downloads the official
# zipimport release to DATA_DIR/yt-dlp.pyz, which then takes priority over the
# copy bundled with the app.
# --------------------------------------------------------------------------- #
YTDLP_PYZ = DATA_DIR / "yt-dlp.pyz"
YTDLP_DL = "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp"
YTDLP_API = "https://api.github.com/repos/yt-dlp/yt-dlp/releases/latest"
STREAM_TTL = 3 * 3600          # YouTube stream URLs expire after ~6 h
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
URL_RE = re.compile(r"^(https?://|www\.|(m\.|music\.)?youtube\.com/|youtu\.be/)", re.I)


def is_stream(path):
    return isinstance(path, str) and path.startswith("yt:")


def find_tool(name):
    """Bundled helper (bin/ next to the app) first, then PATH."""
    exe = name + (".exe" if sys.platform == "win32" else "")
    bundled = RES_DIR / "bin" / exe
    if bundled.exists():
        return str(bundled)
    found = shutil.which(name)
    if not found and sys.platform == "darwin":     # apps started from Finder get a bare PATH
        found = shutil.which(name, path="/opt/homebrew/bin:/usr/local/bin:/opt/local/bin")
    return found


def _ver(v):
    return tuple(int(x) for x in re.findall(r"\d+", v or ""))


class _PyzFirst:
    """Meta-path finder that loads yt_dlp from the downloaded .pyz in preference to
    the bundled copy (PyInstaller's frozen importer would otherwise always win)."""

    def __init__(self, pyz):
        self.pyz = pyz

    def find_spec(self, name, path=None, target=None):
        if name.split(".")[0] not in ("yt_dlp", "yt_dlp_ejs"):
            return None
        return importlib.machinery.PathFinder.find_spec(name, path or [self.pyz])


class _QuietLog:
    def debug(self, msg):
        pass

    warning = info = debug

    def error(self, msg):
        pass


class YouTube:
    def __init__(self):
        self._mod = None
        self._locks = {}
        self._guard = threading.Lock()
        if YTDLP_PYZ.exists():
            sys.meta_path.insert(0, _PyzFirst(str(YTDLP_PYZ)))

    def ytdlp(self):
        if self._mod is None:
            try:
                import yt_dlp
            except Exception:
                # a broken download: drop it and fall back to the bundled copy
                sys.meta_path[:] = [f for f in sys.meta_path if not isinstance(f, _PyzFirst)]
                for m in [m for m in sys.modules if m.split(".")[0] in ("yt_dlp", "yt_dlp_ejs")]:
                    del sys.modules[m]
                try:
                    import yt_dlp
                except ImportError:
                    raise RuntimeError("yt-dlp is missing — type /ytupdate to download it")
            self._mod = yt_dlp
        return self._mod

    def version(self):
        try:
            return self.ytdlp().version.__version__
        except Exception:
            return None

    def problem(self):
        """Why streaming can't work, or None."""
        if not find_tool("ffmpeg"):
            return "ffmpeg was not found (needed to decode YouTube audio)"
        try:
            self.ytdlp()
        except RuntimeError as e:
            return str(e)
        return None

    # YouTube serves through several "player clients", and which of them hand out
    # stream URLs that actually play changes over time (and per network). So each
    # stream is probed, and on a refusal the next client set is tried; the one
    # that worked is tried first from then on. None = yt-dlp's own default.
    CLIENTS = [None, ("visionos",), ("android_vr",), ("tv_samsung",), ("mweb",)]
    _good = None

    def _opts(self, flat=False, client=None):
        o = {"quiet": True, "no_warnings": True, "noprogress": True, "logger": _QuietLog(),
             "noplaylist": True, "skip_download": True, "format": "bestaudio/best",
             "socket_timeout": 15, "cachedir": str(DATA_DIR / "yt-cache")}
        deno = find_tool("deno")
        if deno:
            o["js_runtimes"] = {"deno": {"path": deno}}
        if flat:
            o["extract_flat"] = "in_playlist"
        if client:
            o["extractor_args"] = {"youtube": {"player_client": list(client)}}
        return o

    def _extract(self, target, flat=False, client=None):
        yd = self.ytdlp()
        try:
            with yd.YoutubeDL(self._opts(flat, client)) as y:
                return y.extract_info(target, download=False)
        except yd.utils.DownloadError as e:
            msg = re.sub(r"\x1b\[[0-9;]*m", "", str(e)).replace("ERROR: ", "")
            raise RuntimeError(msg.split("\n")[0][:200]) from None

    @staticmethod
    def _probe(info):
        """Does the chosen stream URL actually serve data?"""
        import urllib.request
        url = info.get("url") or ""
        if not url.startswith("http"):
            return False
        req = urllib.request.Request(url, headers={**(info.get("http_headers") or {}),
                                                   "Range": "bytes=0-1023"})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status in (200, 206)
        except Exception:
            return False

    def _video(self, url):
        """Full info for one video, with a stream URL that was checked to work."""
        order = [self._good] + [c for c in self.CLIENTS if c != self._good]
        last = None
        for client in order:
            try:
                info = self._extract(url, client=client)
            except RuntimeError as e:
                last = e
                continue
            if info.get("_type") == "playlist":       # e.g. a channel link
                return info
            if self._probe(info):
                YouTube._good = client
                return info
            last = RuntimeError("YouTube refused the audio stream (HTTP 403)")
        raise last

    @staticmethod
    def _meta(e):
        vid = e.get("id")
        if not vid:
            return None
        site = e.get("extractor_key") or e.get("ie_key") or "Youtube"
        youtube = site.lower().startswith("youtube")
        m = {"path": ("yt:" if youtube else f"yt:{site}:") + vid,
             "title": e.get("title") or vid,
             "artist": e.get("artist") or e.get("channel") or e.get("uploader") or "YouTube",
             "track_artist": "", "album": "YouTube" if youtube else site,
             "track": 0, "disc": 0, "length": float(e.get("duration") or 0),
             "live": bool(e.get("is_live")),
             "web": (f"https://www.youtube.com/watch?v={vid}" if youtube
                     else e.get("webpage_url") or e.get("url"))}
        if e.get("_type", "video") == "video" and e.get("url"):
            m.update(stream=e["url"], headers=e.get("http_headers") or {}, at=time.time())
            m.update(stream_facts(e))
        return m

    def lookup(self, query):
        """Search text or a link -> list of track dicts (several for a playlist). Blocks."""
        if URL_RE.match(query):
            url = query if "://" in query else "https://" + query
            info = self._extract(url, flat=True) if "/playlist" in url else self._video(url)
        else:
            found = self._extract(f"ytsearch1:{query}", flat=True).get("entries") or []
            if not found:
                return []
            info = self._video(f"https://www.youtube.com/watch?v={found[0]['id']}")
        entries = info.get("entries") if info.get("_type") == "playlist" else [info]
        return [m for m in (self._meta(e) for e in entries or [] if e) if m]

    def resolve(self, m):
        """Make sure track dict m has a fresh stream URL. Blocks; any thread."""
        with self._guard:
            lock = self._locks.setdefault(m["path"], threading.Lock())
        with lock:
            if m.get("stream") and time.time() - m.get("at", 0) < STREAM_TTL:
                return m["stream"], m.get("headers") or {}
            info = self._video(m["web"])
            m.update(stream=info["url"], headers=info.get("http_headers") or {}, at=time.time())
            m.update(stream_facts(info))
            if not m["length"] and info.get("duration"):
                m["length"] = float(info["duration"])
            return m["stream"], m["headers"]

    def update(self):
        """Download the latest yt-dlp if newer. Returns (old, new or None). Blocks."""
        import urllib.request
        import zipfile
        old = self.version()
        req = urllib.request.Request(YTDLP_API, headers={"User-Agent": "muzakk-player"})
        with urllib.request.urlopen(req, timeout=20) as r:
            tag = json.load(r)["tag_name"]
        if old and _ver(tag) <= _ver(old):
            return old, None
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        tmp = YTDLP_PYZ.with_suffix(".part")
        req = urllib.request.Request(YTDLP_DL, headers={"User-Agent": "muzakk-player"})
        with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "wb") as f:
            shutil.copyfileobj(r, f)
        with zipfile.ZipFile(tmp) as z:
            if "yt_dlp/__init__.py" not in z.namelist():
                raise RuntimeError("downloaded file is not a yt-dlp release")
        os.replace(tmp, YTDLP_PYZ)
        if self._mod is None and not any(isinstance(f, _PyzFirst) for f in sys.meta_path):
            sys.meta_path.insert(0, _PyzFirst(str(YTDLP_PYZ)))     # usable right away
        return old, tag


# --------------------------------------------------------------------------- #
# Muzakk updates (3.4): Settings > Check for updates looks at the GitHub repo's
# newest release and picks the installer for this system (Setup .exe on Windows,
# .pkg.tar.zst on Linux). With no release published yet it reads the version in
# muzak.py on the main branch, so a newer source version is still reported.
# --------------------------------------------------------------------------- #
UPDATE_REPO = "UncleZaly/muzakk"
UPDATE_REPO_URL = f"https://github.com/{UPDATE_REPO}"


def version_tuple(v):
    return tuple(int(x) for x in re.findall(r"\d+", str(v))[:4]) or (0,)


def _get_json(url, timeout=20):
    import urllib.request
    req = urllib.request.Request(url, headers={"User-Agent": "muzakk-player",
                                               "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def latest_release():
    """{"version", "page", "asset": {"name", "url", "size"} or None}. Blocks."""
    import urllib.error
    import urllib.request
    try:
        rels = _get_json(f"https://api.github.com/repos/{UPDATE_REPO}/releases?per_page=10")
    except urllib.error.HTTPError as e:
        if e.code != 404:
            raise
        rels = []
    rels = [r for r in rels if isinstance(r, dict) and not r.get("draft")]
    if rels:
        rel = max(rels, key=lambda r: version_tuple(r.get("tag_name", "")))
        if sys.platform == "win32":
            want = lambda n: n.endswith(".exe")
        elif sys.platform == "darwin":
            arch = "arm64" if platform.machine() == "arm64" else "x86_64"
            want = lambda n: n.endswith(".dmg") and (arch in n or "universal" in n)
        else:
            want = lambda n: n.endswith(".pkg.tar.zst") and ("x86_64" in n or "-any" in n)
        asset = next(({"name": a["name"], "url": a["browser_download_url"],
                       "size": a.get("size") or 0}
                      for a in rel.get("assets") or [] if want(a.get("name", "").lower())), None)
        return {"version": ".".join(map(str, version_tuple(rel.get("tag_name", "")))),
                "page": rel.get("html_url") or UPDATE_REPO_URL, "asset": asset}
    req = urllib.request.Request(
        f"https://raw.githubusercontent.com/{UPDATE_REPO}/main/muzak.py",
        headers={"User-Agent": "muzakk-player"})
    with urllib.request.urlopen(req, timeout=30) as r:
        text = r.read(64 * 1024).decode("utf-8", "replace")
    m = re.search(r'^__version__\s*=\s*"([^"]+)"', text, re.M)
    return {"version": m.group(1) if m else None, "page": UPDATE_REPO_URL, "asset": None}


def download_file(url, target, progress=None):
    """Download url to target (via a .part file); progress(fraction). Blocks."""
    import urllib.request
    target = Path(target)
    tmp = target.with_name(target.name + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": "muzakk-player"})
    with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        got, last = 0, 0.0
        while True:
            chunk = r.read(256 * 1024)
            if not chunk:
                break
            f.write(chunk)
            got += len(chunk)
            if progress and total and got / total - last >= 0.01:
                last = got / total
                progress(last)
    os.replace(tmp, target)
    if progress:
        progress(1.0)
    return target


# --------------------------------------------------------------------------- #
# Downloads and the "Muzakk Files" folder - PRIVATE TEST BUILDS ONLY
#
# Release builds are streaming-only. Saving YouTube audio and moving files into
# Muzakk Files are switched on only when the build bundles a DOWNLOADS_ENABLED
# marker (build_windows.ps1 -Testing), or MUZAKK_DOWNLOADS=1 when run from source.
# Layout: Muzakk Files/<Artist>/<Album>/<file>, or Muzakk Files/<Artist>/<file>
# when there is no album (the usual case for YouTube downloads).
# --------------------------------------------------------------------------- #
DOWNLOADS = (RES_DIR / "DOWNLOADS_ENABLED").exists() or os.environ.get("MUZAKK_DOWNLOADS") == "1"
BUILD_TAG = "3.7" if DOWNLOADS else ""
MUZAKK_DIRNAME = "Muzakk Files"
_BAD_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)),
             *(f"LPT{i}" for i in range(1, 10))}
_TITLE_JUNK = re.compile(r"\s*[\(\[][^\)\]]*\b(official|video|audio|lyrics?|visuali[sz]er|"
                         r"hd|hq|4k|mv)\b[^\)\]]*[\)\]]", re.I)


def safe_name(s, fallback="Unknown"):
    """A file/folder name that is valid on Windows and Linux."""
    s = _BAD_CHARS.sub("_", str(s or "")).strip()[:120].rstrip(". ")
    if not s:
        s = fallback
    if s.split(".")[0].upper() in _RESERVED:
        s = "_" + s
    return s


def unique_path(p):
    """p, or 'name (2).ext', 'name (3).ext'... if p already exists."""
    p, n = Path(p), 2
    out = p
    while out.exists():
        out = p.with_name(f"{p.stem} ({n}){p.suffix}")
        n += 1
    return out


def muzakk_folder(root, artist, album):
    """Muzakk Files/Artist/Album, or Muzakk Files/Artist without a real album."""
    folder = Path(root) / safe_name(artist, "Unknown Artist")
    if album and album != "Unknown Album":
        folder /= safe_name(album, "Unknown Album")
    return folder


def clean_artist(name):
    name = re.sub(r"\s+-\s+Topic$", "", name or "").strip()
    return re.sub(r"VEVO$", "", name).strip() or name


def clean_title(title, artist):
    """'Daft Punk - Around The World (Official Video)' -> 'Around The World'."""
    t = _TITLE_JUNK.sub("", title or "").strip()
    for sep in (" - ", " – ", " — "):
        head, s, tail = t.partition(sep)
        if s and head.strip().casefold() == (artist or "").casefold():
            t = tail.strip()
            break
    return t or title


def youtube_download(yt, m, root):
    """Save YouTube track m as an MP3 under root. Blocks; returns the new path."""
    import tempfile
    yd = yt.ytdlp()
    ff = find_tool("ffmpeg")
    if not ff:
        raise RuntimeError("ffmpeg not found")
    tmp = Path(tempfile.mkdtemp(prefix="muzakk-dl-"))
    try:
        info, last = None, None
        for client in [YouTube._good] + [c for c in YouTube.CLIENTS if c != YouTube._good]:
            opts = yt._opts(client=client)
            opts.update(skip_download=False, outtmpl=str(tmp / "%(id)s.%(ext)s"),
                        overwrites=True, retries=3)
            try:
                with yd.YoutubeDL(opts) as y:
                    info = y.extract_info(m["web"], download=True)
                if any(tmp.iterdir()):
                    YouTube._good = client
                    break
            except yd.utils.DownloadError as e:
                last = e
            info = None
            for f in tmp.iterdir():
                f.unlink(missing_ok=True)
        if info is None:
            msg = re.sub(r"\x1b\[[0-9;]*m", "", str(last or "download failed"))
            raise RuntimeError(msg.replace("ERROR: ", "").split("\n")[0][:200])
        src = max(tmp.iterdir(), key=lambda f: f.stat().st_size)
        artist = clean_artist(info.get("artist") or info.get("creator") or info.get("channel")
                              or info.get("uploader") or m["artist"])
        artist = artist.split(",")[0].strip() or artist
        title = info.get("track") or clean_title(info.get("title") or m["title"], artist)
        album = info.get("album") or ""
        folder = muzakk_folder(root, artist, album)
        folder.mkdir(parents=True, exist_ok=True)
        out = unique_path(folder / (safe_name(title, info.get("id", "track")) + ".mp3"))
        tags = {"title": title, "artist": artist, "album_artist": artist, "album": album,
                "date": str(info.get("release_year") or info.get("upload_date", "")[:4] or ""),
                "comment": m["web"]}
        cmd = [ff, "-nostdin", "-hide_banner", "-loglevel", "error", "-i", str(src),
               "-vn", "-map_metadata", "-1", "-c:a", "libmp3lame", "-q:a", "0",
               "-id3v2_version", "3"]
        for k, v in tags.items():
            if v:
                cmd += ["-metadata", f"{k}={v}"]
        r = subprocess.run(cmd + [str(out)], capture_output=True, creationflags=NO_WINDOW)
        if r.returncode != 0:
            out.unlink(missing_ok=True)
            tail = r.stderr.decode("utf-8", "replace").strip().splitlines()[-1:]
            raise RuntimeError("converting to MP3 failed: " + ("".join(tail) or str(r.returncode)))
        return str(out)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# --------------------------------------------------------------------------- #
# Player engine - gapless
#
# A decoder thread reads PCM blocks into a queue; the sound card callback pulls
# from it. When a file runs out, the decoder opens the queued next file and
# carries on in the same stream, so tracks join sample-accurately (miniaudio's
# MP3 decoder trims the encoder delay/padding recorded in the LAME header).
# Only a change of sample rate forces the output stream to be reopened.
#
# Every block is tagged with a generation (bumped on play/seek/stop so stale
# blocks are dropped) and a segment id (one per opened file) so the UI can be
# told exactly when the audible track changes.
# --------------------------------------------------------------------------- #
class Engine:
    BLOCK = 4096              # frames per decoded block
    QUEUE_BLOCKS = 24         # ~2 s of read-ahead at 44.1 kHz

    def __init__(self):
        self.stream = None
        self.sr = None
        self.volume = 1.0
        self.playing = False
        self.paused = False
        self.next_path = None
        self.started = False            # first audio of the current play() reached the card
        self.source = None              # callable(path) -> (url, headers) for streams; may block
        self.local_for = None           # callable(path) -> downloaded file for a stream, or None
        self.speed = 1.0                # 0.3 - 2.0, pitch follows speed
        self.reverb = 0.0               # 0 - 2.0 (0 - 200 %)
        self._rv = None                 # Reverb, built for the current sample rate
        self.pitch = 0.0                # -12 .. +12 semitones, tempo unchanged (3.3)
        self.bass = 0.0                 # -12 .. +12 dB low shelf (3.4)
        self.treble = 0.0               # -12 .. +12 dB high shelf (3.4)
        self.karaoke = False            # experimental: vocal remover (3.3)
        self.orbit = False              # experimental: 8D audio (3.3)
        self.orbit_period = 10.0        # seconds per circle
        self.mix = None                 # experimental: BPM-matched crossfade plan (3.3)
        self._ps = self._eq = self._kar = self._orb = None
        self._vis = np.zeros((4096, 2), dtype="float32")   # what was played last (visualizers)
        self._vis_at = 0
        self._carry = np.zeros((0, 2), dtype="float32")   # source frames read but not yet used
        self._frac = 0.0                # fractional read position into _carry
        self._held = 0
        self.events = queue.Queue()     # ("track", path) | ("ended", next) | ("error", (path, msg))
        self._procs = set()             # running ffmpeg processes
        self._q = queue.Queue(maxsize=self.QUEUE_BLOCKS)
        self._lock = threading.Lock()
        self._gen = 0
        self._segs = iter(range(1, 1 << 62))
        self._seg = 0
        self._buf = None
        self._off = 0
        self._pos = 0

    # -- control (UI thread) -- #
    def _local(self, path):
        """A downloaded copy of a streamed track, if one exists and is readable.
        The track keeps its "yt:" identity; only the audio comes from disk."""
        if not (is_stream(path) and self.local_for):
            return None
        loc = self.local_for(path)
        if loc:
            try:
                ma.get_file_info(loc)
                return loc
            except Exception:
                self.events.put(("fallback", path))
        return None

    def _rate(self, path):
        loc = self._local(path)
        if loc:
            return ma.get_file_info(loc).sample_rate
        if is_stream(path):         # ffmpeg resamples to whatever the card is running at
            return self.sr or 48000
        return ma.get_file_info(path).sample_rate       # raises if unreadable

    def _open(self, path, frame=0):
        """Return (samplerate, start frame, block generator); raises if unreadable."""
        if is_stream(path):
            loc = self._local(path)
            if loc:
                path = loc
            else:
                rate = self.sr or 48000
                frame = max(0, frame)
                return rate, frame, self._ffmpeg(path, frame / rate, rate)
        info = ma.get_file_info(path)
        if not 0 < frame < info.num_frames:
            frame = 0
        blocks = ma.stream_file(path, ma.SampleFormat.FLOAT32, 2, info.sample_rate,
                                self.BLOCK, seek_frame=frame)
        return info.sample_rate, frame, blocks

    def _ffmpeg(self, path, start, rate):
        """Block generator for a stream. Lazy: runs on the decoder thread, so the
        (slow) URL lookup and network start-up never block the UI."""
        url, headers = self.source(path)
        ff = find_tool("ffmpeg")
        if not ff:
            raise RuntimeError("ffmpeg not found")
        cmd = [ff, "-nostdin", "-hide_banner", "-loglevel", "error"]
        if url.startswith("http"):
            cmd += ["-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_delay_max", "5"]
        if headers:
            cmd += ["-headers", "".join(f"{k}: {v}\r\n" for k, v in headers.items())]
        if start > 0:
            cmd += ["-ss", f"{start:.3f}"]
        cmd += ["-i", url, "-vn", "-f", "f32le", "-ac", "2", "-ar", str(rate), "pipe:1"]
        p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, creationflags=NO_WINDOW)
        self._procs.add(p)
        err = []
        threading.Thread(target=lambda: err.extend(
            p.stderr.read().decode("utf-8", "replace").strip().splitlines()[-2:]),
            daemon=True).start()
        try:
            size, got = self.BLOCK * 8, 0
            while True:
                raw = p.stdout.read(size)
                if not raw:
                    break
                got += len(raw)
                yield raw[:len(raw) // 8 * 8]
            if p.wait() != 0:
                raise RuntimeError("; ".join(err) or f"ffmpeg exited with code {p.returncode}")
            if not got:
                raise RuntimeError("the stream returned no audio")
        finally:
            self._procs.discard(p)
            if p.poll() is None:
                p.kill()
            p.stdout.close()

    def _kill_procs(self):
        for p in list(self._procs):
            try:
                p.kill()
            except Exception:
                pass

    def play(self, path, start=0.0, paused=False):
        rate = self._rate(path)
        with self._lock:
            self._gen += 1
            gen = self._gen
            self.next_path = None
            self.mix = None
        self._kill_procs()
        self._drain()
        self._buf = None
        if self.stream is None or self.sr != rate:
            self._close_stream()
            self.sr = rate
            self.stream = sd.OutputStream(samplerate=self.sr, channels=2, dtype="float32",
                                          blocksize=2048, callback=self._callback)
            self._rv = Reverb(self.sr)              # build it here, not in the audio thread
            self._rv._prepare(2048)
            self._ps, self._eq = PitchShift(self.sr), ShelfEQ(self.sr)
            self._kar, self._orb = Karaoke(self.sr), Orbit(self.sr, self.orbit_period)
        self._reset_resampler()
        _, frame, blocks = self._open(path, int(max(0.0, start) * rate))
        seg = next(self._segs)
        self._seg, self._pos = seg, frame
        self.playing, self.paused, self.started = True, paused, False
        threading.Thread(target=self._decode, args=(gen, seg, blocks, frame, path),
                         daemon=True).start()
        if not self.stream.active:
            self.stream.start()

    def set_next(self, path):
        """File to continue into seamlessly when the current one ends (None = stop)."""
        with self._lock:
            self.next_path = path
            if self.mix and self.mix["path"] != path:
                self.mix = None

    def set_mix(self, plan):
        """Experimental: blend into the next song instead of joining it end to end.
        plan: from (current path), path (next), at (source frame of `from` where the
        blend starts), in_at (source frame of `path`), fade (output frames), step
        (tempo match), settle (output frames to ease back), info (for the log)."""
        with self._lock:
            self.mix = plan if plan and plan["path"] == self.next_path else None

    def seek(self, pos, path):
        self.play(path, pos, paused=self.paused)

    def pause(self):
        if self.playing:
            self.paused = True

    def resume(self):
        if self.playing:
            self.paused = False

    def stop(self):
        with self._lock:
            self._gen += 1
            self.next_path = None
            self.mix = None
        self.playing = self.paused = False
        self._kill_procs()
        self._drain()
        self._buf = None
        self._reset_resampler()
        self._close_stream()

    def position(self):
        return max(0, self._pos - self._held) / self.sr if self.playing and self.sr else 0.0

    def reopen_output(self):
        """Drop the output stream so the next play() opens the CURRENT default device
        (after headphones were unplugged, another sound card was picked, ...)."""
        self._close_stream()
        if sys.platform == "win32":     # PortAudio caches the device list: rebuild it
            try:
                sd._terminate()
                sd._initialize()
            except Exception:
                pass

    def set_volume(self, v):
        self.volume = max(0.0, min(1.0, v))

    def set_speed(self, v):
        self.speed = max(0.3, min(2.0, v))

    def set_reverb(self, v):
        self.reverb = max(0.0, min(2.0, v))

    def set_pitch(self, v):
        self.pitch = max(-12.0, min(12.0, v))

    def set_bass(self, v):
        self.bass = max(-12.0, min(12.0, v))

    def set_treble(self, v):
        self.treble = max(-12.0, min(12.0, v))

    def _reset_resampler(self):
        self._carry = np.zeros((0, 2), dtype="float32")
        self._frac = 0.0
        self._held = 0

    def _drain(self):
        try:
            while True:
                self._q.get_nowait()
        except queue.Empty:
            pass

    def _close_stream(self):
        if self.stream is not None:
            try:
                self.stream.abort()
                self.stream.close()
            except Exception:
                pass
            self.stream = None

    # -- decoder thread -- #
    def _put(self, gen, item):
        while gen == self._gen:
            try:
                self._q.put(item, timeout=0.1)
                return True
            except queue.Full:
                pass
        return False

    def _decode(self, gen, seg, blocks, frame, path):
        feed = Feed(blocks, frame)
        try:
            while gen == self._gen:
                limit = None
                plan = self.mix
                if plan and plan["from"] == path and plan["path"] == self.next_path:
                    left = plan["at"] - feed.pos
                    if left <= 0:
                        r = None
                        if -left < self.BLOCK * 4:          # not when we seeked past it
                            r = self._crossfade(gen, feed, path, seg, plan)
                        if r is False:
                            return
                        with self._lock:
                            if self.mix is plan:
                                self.mix = None
                        if r:
                            feed, path, seg = r
                            continue
                    else:
                        limit = left
                start = feed.out_pos
                try:
                    data = feed.read(limit)
                except Exception as e:
                    data = None         # corrupt tail, dead stream etc.: treat as end of file
                    if is_stream(path) and gen == self._gen:
                        self.events.put(("error", (path, str(e) or type(e).__name__)))
                if data is not None and len(data):
                    if not self._put(gen, (gen, seg, path, start, data)):
                        return
                    continue
                # end of file: continue into the next one if it fits this stream
                feed.close()
                with self._lock:
                    if gen != self._gen:
                        return
                    nxt, self.next_path = self.next_path, None
                    self.mix = None
                if nxt:
                    try:
                        rate, frame, nblocks = self._open(nxt)
                        if rate == self.sr:
                            feed, path, seg = Feed(nblocks, frame), nxt, next(self._segs)
                            continue
                        nblocks.close()
                    except Exception:
                        pass        # UI will try it via play() and report the error
                self._put(gen, (gen, None, nxt, 0, None))
                return
        finally:
            feed.close()

    def _crossfade(self, gen, feed, path, seg, plan):
        """Blend `feed` (ending) into plan["path"] (starting). Returns the new
        (feed, path, seg), None when it cannot be done (carry on as usual) or
        False when playback was stopped meanwhile."""
        nxt = plan["path"]
        with self._lock:
            if gen != self._gen or self.next_path != nxt:
                return None
        try:
            rate, fb, blocks = self._open(nxt, plan["in_at"])
        except Exception:
            return None
        with self._lock:
            if gen != self._gen:
                blocks.close()
                return False
            self.next_path = None
        base = rate / self.sr
        nb = Feed(blocks, fb, base, plan["step"] * base)
        nseg = next(self._segs)
        fade = max(1, int(plan["fade"]))
        self.events.put(("mix", plan.get("info")))
        done = 0
        try:
            while done < fade:
                if gen != self._gen:
                    nb.close()
                    return False
                n = min(self.BLOCK, fade - done)
                a_at, b_at = feed.out_pos, nb.out_pos
                try:
                    a = feed.read_out(n)
                except Exception:
                    a = np.zeros((n, 2), "float32")
                b = nb.read_out(n)
                t = (done + np.arange(n)) / fade * (np.pi / 2)
                out = a * np.cos(t)[:, None].astype("float32") + b * np.sin(t)[:, None].astype("float32")
                np.clip(out, -1.0, 1.0, out=out)
                item = ((gen, seg, path, a_at, out) if done + n / 2 < fade / 2
                        else (gen, nseg, nxt, b_at, out))
                if not self._put(gen, item):
                    nb.close()
                    return False
                done += n
        except Exception:
            nb.close()
            return False
        feed.close()
        nb.glide(base, plan.get("settle", self.sr * 8))
        return nb, nxt, nseg

    # -- audio callback (PortAudio thread) -- #
    def _read(self, dst, n):
        """Copy up to n source frames from the decoder queue into dst (track-change
        and end events are raised here). Returns how many frames were copied."""
        filled = 0
        while filled < n:
            if self._buf is None or self._buf[0] != self._gen:
                self._buf = None
                try:
                    item = self._q.get_nowait()
                except queue.Empty:
                    break
                if item[0] != self._gen:
                    continue
                if item[1] is None:                       # end marker
                    self.events.put(("ended", item[2]))
                    self._buf = None
                    break
                self._buf, self._off = item, 0
                if item[1] != self._seg:
                    self._seg = item[1]
                    self.events.put(("track", item[2]))
            _, _, _, start, data = self._buf
            k = min(n - filled, len(data) - self._off)
            dst[filled:filled + k] = data[self._off:self._off + k]
            self._off += k
            filled += k
            self._pos = start + self._off
            if self._off >= len(data):
                self._buf = None
        return filled

    def _callback(self, out, frames, _time, _status):
        if not self.playing or self.paused:
            out.fill(0)
            return
        # Speed: read frames*speed source frames and resample them to `frames`
        # (linear interpolation, so pitch follows speed like a record). The last
        # couple of source frames are carried over to keep the read point exact.
        sp = self.speed
        carry = self._carry
        c = len(carry)
        need = int(self._frac + frames * sp) + 2
        buf = np.empty((max(need, c), 2), dtype="float32")
        buf[:c] = carry[:need]
        got = c + (self._read(buf[c:need], need - c) if need > c else 0)
        idx = self._frac + np.arange(frames) * sp
        n_out = frames if got >= need else int(np.searchsorted(idx, got - 1, side="left"))
        if n_out > 0:
            i0 = idx[:n_out].astype(np.int64)
            t = (idx[:n_out] - i0)[:, None].astype("float32")
            out[:n_out] = buf[i0] * (1 - t) + buf[np.minimum(i0 + 1, got - 1)] * t
        end = self._frac + frames * sp
        used = min(int(end), got)
        self._frac = end - int(end) if got >= need else 0.0
        self._carry = buf[used:got].copy()
        self._held = len(self._carry)
        out[n_out:] = 0                 # end of the track inside this block
        if n_out:
            self.started = True
        # 3.3: pitch (tempo kept) and the experimental karaoke / 8D; 3.4: bass / treble.
        o = out[:frames]
        if self.pitch and self._ps is not None:
            self._ps.process(o, self.pitch)
        elif self._ps is not None and self._ps.phase:
            self._ps.reset()
        if self.karaoke and self._kar is not None:
            self._kar.process(o)
        eq = (self.bass or self.treble) and self._eq is not None
        if eq:
            self._eq.process(o, self.bass, self.treble)
        elif self._eq is not None and self._eq.active:
            self._eq.reset()
        if self.orbit and self._orb is not None:
            self._orb.process(o)
        if eq or self.karaoke or self.orbit:
            np.clip(o, -1.0, 1.0, out=o)
        # Reverb: convolve with a synthetic room, mixed in on top of the dry signal.
        amt = max(self.reverb, 0.35) if self.orbit else self.reverb
        if amt > 0:
            if self._rv is None or self._rv.sr != self.sr:
                self._rv = Reverb(self.sr)
            wet = self._rv.process(out[:frames])
            out[:frames] = (out[:frames] + wet * (0.45 * amt)) / (1 + 0.3 * amt)
            np.clip(out, -1.0, 1.0, out=out)
        elif self._rv is not None:
            self._rv.reset()
        self._vis_put(out[:frames])
        out[:frames] *= self.volume

    def _vis_put(self, x):
        n, size = len(x), len(self._vis)
        if n >= size:
            self._vis[:] = x[-size:]
            self._vis_at = 0
            return
        a = self._vis_at
        k = min(n, size - a)
        self._vis[a:a + k] = x[:k]
        self._vis[:n - k] = x[k:]
        self._vis_at = (a + n) % size

    def vis_frames(self):
        """The last 4096 frames sent to the speakers (before volume), oldest first;
        silence while paused or stopped."""
        if not self.playing or self.paused:
            return np.zeros_like(self._vis)
        return np.roll(self._vis, -self._vis_at, axis=0)


class DeviceWatch:
    """Notices when the default audio output changes (headphones unplugged, another
    sound card chosen) and calls on_change() from a worker thread. Linux listens to
    PipeWire/PulseAudio through `pactl subscribe`; Windows polls the default render
    endpoint. If neither is possible it quietly does nothing."""

    def __init__(self, on_change):
        self.on_change = on_change
        self._proc = None
        self._stop = False
        target = self._windows if sys.platform == "win32" else self._pulse
        threading.Thread(target=target, daemon=True).start()

    def stop(self):
        self._stop = True
        try:
            if self._proc is not None:
                self._proc.kill()
        except Exception:
            pass

    # -- Linux -- #
    @staticmethod
    def _pulse_state(pactl, env):
        """(default sink, its active port) - the port changes when a jack is pulled."""
        def run(*a):
            return subprocess.run([pactl, *a], capture_output=True, text=True, env=env,
                                  timeout=5).stdout
        sink = run("get-default-sink").strip()
        port, inside = "", False
        for line in run("list", "sinks").splitlines():
            s = line.strip()
            if s.startswith("Name:"):
                inside = s.split(":", 1)[1].strip() == sink
            elif inside and s.startswith("Active Port:"):
                port = s.split(":", 1)[1].strip()
                break
        return sink, port

    def _pulse(self):
        pactl = shutil.which("pactl")
        if not pactl:
            return
        env = dict(os.environ, LC_ALL="C")
        try:
            state = self._pulse_state(pactl, env)
        except Exception:
            return
        while not self._stop:
            try:
                self._proc = subprocess.Popen([pactl, "subscribe"], stdout=subprocess.PIPE,
                                              stderr=subprocess.DEVNULL, text=True, env=env)
                for line in self._proc.stdout:
                    if self._stop:
                        return
                    if "on sink #" not in line and "on server" not in line \
                            and "on card" not in line:
                        continue
                    time.sleep(0.4)             # let the switch settle
                    new = self._pulse_state(pactl, env)
                    if new != state and new[0]:
                        state = new
                        self.on_change()
            except Exception:
                pass
            if self._stop:
                return
            time.sleep(5)                       # sound server restarted: listen again

    # -- Windows -- #
    def _windows(self):
        try:
            import ctypes
            ole32 = ctypes.OleDLL("ole32")
            ole32.CoInitializeEx(None, 0)

            class GUID(ctypes.Structure):
                _fields_ = [("a", ctypes.c_ulong), ("b", ctypes.c_ushort),
                            ("c", ctypes.c_ushort), ("d", ctypes.c_ubyte * 8)]

            def guid(text):
                g = GUID()
                ole32.CLSIDFromString(ctypes.c_wchar_p(text), ctypes.byref(g))
                return g

            def method(obj, index, *argtypes):
                vtbl = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
                return ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *argtypes)(vtbl[index])

            clsid = guid("{BCDE0395-E52F-467C-8E3D-C4579291692E}")    # MMDeviceEnumerator
            iid = guid("{A95664D2-9614-4F35-A746-DE8DB63617E6}")      # IMMDeviceEnumerator
            enum = ctypes.c_void_p()
            ole32.CoCreateInstance.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong,
                                               ctypes.c_void_p, ctypes.c_void_p]
            ole32.CoCreateInstance(ctypes.byref(clsid), None, 1, ctypes.byref(iid),
                                   ctypes.byref(enum))
            ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
            ole32.CoTaskMemFree.restype = None

            def current():
                dev = ctypes.c_void_p()
                # IMMDeviceEnumerator::GetDefaultAudioEndpoint(eRender, eMultimedia, &dev)
                if method(enum, 4, ctypes.c_int, ctypes.c_int, ctypes.c_void_p)(
                        enum, 0, 1, ctypes.byref(dev)) != 0 or not dev:
                    return ""                   # no output device at all
                try:
                    pid = ctypes.c_void_p()
                    if method(dev, 5, ctypes.c_void_p)(dev, ctypes.byref(pid)) != 0 or not pid:
                        return ""               # IMMDevice::GetId
                    text = ctypes.wstring_at(pid.value)
                    ole32.CoTaskMemFree(pid)
                    return text
                finally:
                    method(dev, 2)(dev)         # Release
            state = current()
            while not self._stop:
                time.sleep(1.0)
                new = current()
                if new != state:
                    state = new
                    self.on_change()
        except Exception:
            pass


class MediaKeys:
    """The keyboard's media keys (Play/Pause, Stop, Next, Previous), system wide.

    Linux: Muzakk shows up as an MPRIS player on the session D-Bus
    (org.mpris.MediaPlayer2.muzakk). That is how KDE Plasma, GNOME and most desktops
    hand the media keys to a player, so they work while another program has the
    focus (also the media widget / lock screen controls). Needs PyGObject (gi).
    Windows: RegisterHotKey for the four media keys, on a thread with a message loop.
    Either way on_key(name) is called from a worker thread, name being play_pause,
    play, pause, stop, next or prev; Tk key bindings (Muzak._bind_media_keys) cover
    the case where neither works, while a Muzakk window has the focus."""
    BUS_NAME, PATH = "org.mpris.MediaPlayer2.muzakk", "/org/mpris/MediaPlayer2"
    XML = """<node>
      <interface name="org.mpris.MediaPlayer2">
        <method name="Raise"/><method name="Quit"/>
        <property name="CanQuit" type="b" access="read"/>
        <property name="CanRaise" type="b" access="read"/>
        <property name="HasTrackList" type="b" access="read"/>
        <property name="Identity" type="s" access="read"/>
        <property name="DesktopEntry" type="s" access="read"/>
        <property name="SupportedUriSchemes" type="as" access="read"/>
        <property name="SupportedMimeTypes" type="as" access="read"/>
      </interface>
      <interface name="org.mpris.MediaPlayer2.Player">
        <method name="Next"/><method name="Previous"/><method name="Pause"/>
        <method name="PlayPause"/><method name="Stop"/><method name="Play"/>
        <method name="Seek"><arg direction="in" name="Offset" type="x"/></method>
        <method name="SetPosition"><arg direction="in" name="TrackId" type="o"/>
          <arg direction="in" name="Position" type="x"/></method>
        <method name="OpenUri"><arg direction="in" name="Uri" type="s"/></method>
        <signal name="Seeked"><arg name="Position" type="x"/></signal>
        <property name="PlaybackStatus" type="s" access="read"/>
        <property name="Rate" type="d" access="readwrite"/>
        <property name="Metadata" type="a{sv}" access="read"/>
        <property name="Volume" type="d" access="readwrite"/>
        <property name="Position" type="x" access="read"/>
        <property name="MinimumRate" type="d" access="read"/>
        <property name="MaximumRate" type="d" access="read"/>
        <property name="CanGoNext" type="b" access="read"/>
        <property name="CanGoPrevious" type="b" access="read"/>
        <property name="CanPlay" type="b" access="read"/>
        <property name="CanPause" type="b" access="read"/>
        <property name="CanSeek" type="b" access="read"/>
        <property name="CanControl" type="b" access="read"/>
      </interface>
    </node>"""
    METHODS = {"Next": "next", "Previous": "prev", "Pause": "pause", "PlayPause": "play_pause",
               "Stop": "stop", "Play": "play", "Raise": "raise"}
    # Windows virtual-key codes
    VK = {0xB3: "play_pause", 0xB2: "stop", 0xB0: "next", 0xB1: "prev"}

    def __init__(self, on_key, position=lambda: 0.0):
        self.on_key = on_key                # (name, *args), from a worker thread
        self.position = position            # seconds into the song (read from the bus thread)
        self.how = None                     # "MPRIS" | "Windows hotkeys" once working
        self.state = {"status": "Stopped", "meta": None, "volume": 1.0}
        self._ids, self._conn, self._loop, self._tid = {}, None, None, None
        target = self._windows if sys.platform == "win32" else self._mpris
        if sys.platform == "win32" or os.environ.get("DBUS_SESSION_BUS_ADDRESS") or \
                os.path.exists(f"/run/user/{os.getuid()}/bus"):
            threading.Thread(target=target, daemon=True, name="media-keys").start()

    # -- what is playing (UI thread) -- #
    def update(self, status, meta=None, volume=None):
        """status: "Playing" | "Paused" | "Stopped"; meta: the track dict or None."""
        old = self.state
        new = {"status": status, "meta": meta,
               "volume": old["volume"] if volume is None else volume}
        if (new["status"], new["volume"]) == (old["status"], old["volume"]) and \
                (meta or {}).get("path") == (old["meta"] or {}).get("path"):
            return
        self.state = new
        if self._conn is None:
            return
        changed = {}
        if new["status"] != old["status"]:
            changed["PlaybackStatus"] = self._prop("PlaybackStatus")
        if (meta or {}).get("path") != (old["meta"] or {}).get("path"):
            changed["Metadata"] = self._prop("Metadata")
        if new["volume"] != old["volume"]:
            changed["Volume"] = self._prop("Volume")
        if changed:
            self._changed(changed)

    def seeked(self):
        if self._conn is not None:
            self._emit("org.mpris.MediaPlayer2.Player", "Seeked",
                       self.GLib.Variant("(x)", (int(self.position() * 1e6),)))

    def stop(self):
        try:
            if self._loop is not None:
                self._loop.quit()
            if self._tid is not None:           # Windows: end the GetMessage loop
                import ctypes
                ctypes.windll.user32.PostThreadMessageW(self._tid, 0x0012, 0, 0)   # WM_QUIT
        except Exception:
            pass

    # -- Linux: MPRIS over D-Bus -- #
    def _trackid(self, meta):
        path = meta["path"]
        if path not in self._ids:
            self._ids[path] = len(self._ids) + 1
        return f"/org/muzakk/track/{self._ids[path]}"

    def _prop(self, name):
        V, st = self.GLib.Variant, self.state
        meta = st["meta"]
        if name == "PlaybackStatus":
            return V("s", st["status"])
        if name == "Metadata":
            d = {}
            if meta:
                d["mpris:trackid"] = V("o", self._trackid(meta))
                if meta.get("length"):
                    d["mpris:length"] = V("x", int(meta["length"] * 1e6))
                d["xesam:title"] = V("s", meta.get("title") or "")
                artist = meta.get("track_artist") or meta.get("artist") or ""
                d["xesam:artist"] = V("as", [artist] if artist else [])
                if meta.get("album"):
                    d["xesam:album"] = V("s", meta["album"])
                if not is_stream(meta["path"]):
                    d["xesam:url"] = V("s", Path(meta["path"]).as_uri())
            return V("a{sv}", d)
        if name == "Volume":
            return V("d", float(st["volume"]))
        if name == "Position":
            return V("x", int(self.position() * 1e6) if st["status"] != "Stopped" else 0)
        if name in ("Rate", "MinimumRate", "MaximumRate"):
            return V("d", 1.0)
        if name in ("CanGoNext", "CanGoPrevious", "CanPlay", "CanPause", "CanSeek",
                    "CanControl", "CanRaise"):
            return V("b", True)
        if name in ("CanQuit", "HasTrackList"):
            return V("b", False)
        if name == "Identity":
            return V("s", APP_NAME)
        if name == "DesktopEntry":
            return V("s", "muzakk-player")
        if name == "SupportedUriSchemes":
            return V("as", ["file"])
        if name == "SupportedMimeTypes":
            return V("as", ["audio/mpeg", "audio/flac", "audio/x-wav"])
        return None

    def _emit(self, iface, signal, params):
        try:
            self._conn.emit_signal(None, self.PATH, iface, signal, params)
        except Exception:
            pass

    def _changed(self, props):
        V = self.GLib.Variant
        self._emit("org.freedesktop.DBus.Properties", "PropertiesChanged",
                   V("(sa{sv}as)", ("org.mpris.MediaPlayer2.Player", props, [])))

    def _mpris(self):
        try:
            from gi.repository import Gio, GLib
        except Exception:
            return                              # no PyGObject: in-window keys only
        self.GLib = GLib
        ctx = GLib.MainContext.new()
        ctx.push_thread_default()
        try:
            conn = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            node = Gio.DBusNodeInfo.new_for_xml(self.XML)
        except Exception:
            return

        def call(conn, sender, path, iface, method, params, inv):
            if method in self.METHODS:
                self.on_key(self.METHODS[method])
            elif method == "Seek":
                self.on_key("seek_by", params.unpack()[0] / 1e6)
            elif method == "SetPosition":
                self.on_key("seek_to", params.unpack()[1] / 1e6)
            inv.return_value(None)

        def get(conn, sender, path, iface, prop):
            return self._prop(prop)

        def put(conn, sender, path, iface, prop, value):
            if prop == "Volume":
                self.on_key("volume", max(0.0, min(1.0, value.unpack())))
            return True

        try:
            for iface in node.interfaces:
                conn.register_object(self.PATH, iface, call, get, put)
        except Exception:
            return
        self._loop = GLib.MainLoop.new(ctx, False)

        def acquired(*a):
            self._conn = conn
            self.how = "MPRIS"
            # say what is already playing
            self._changed({k: self._prop(k) for k in ("PlaybackStatus", "Metadata")})
        # a second Muzakk waits in line for the name until the first one closes
        Gio.bus_own_name_on_connection(conn, self.BUS_NAME, Gio.BusNameOwnerFlags.NONE,
                                       acquired, None)
        self._loop.run()

    # -- Windows: global hotkeys -- #
    def _windows(self):
        try:
            import ctypes
            from ctypes import wintypes
            user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
            self._tid = kernel32.GetCurrentThreadId()
            got = [vk for vk in self.VK if user32.RegisterHotKey(None, vk, 0x4000, vk)]  # NOREPEAT
            if not got:
                return
            self.how = "Windows hotkeys"
            msg = wintypes.MSG()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == 0x0312 and msg.wParam in self.VK:     # WM_HOTKEY
                    self.on_key(self.VK[msg.wParam])
            for vk in got:
                user32.UnregisterHotKey(None, vk)
        except Exception:
            pass


class Reverb:
    """Convolution reverb with a generated impulse response (decaying, gently
    darkened stereo noise ~1.8 s long), run block by block with overlap-add."""

    def __init__(self, sr, seconds=1.8):
        self.sr = sr
        n = int(sr * seconds)
        rng = np.random.default_rng(7)
        t = np.arange(n) / sr
        ir = rng.standard_normal((n, 2)) * np.exp(-6.9 * t / seconds)[:, None]
        k = 4                                              # soften the highs a little
        cs = np.cumsum(np.vstack([np.zeros((k, 2)), ir]), axis=0)
        ir = (cs[k:] - cs[:-k]) / k
        ir[: int(0.018 * sr)] = 0                          # pre-delay
        ir /= np.sqrt((ir ** 2).sum(axis=0))
        self.ir = ir.astype("float32")
        self.size = 0
        self.H = None
        self.tail = None

    def _prepare(self, frames):
        size = 1 << (frames + len(self.ir) - 1).bit_length()
        if size != self.size:
            self.size = size
            self.H = np.fft.rfft(self.ir, size, axis=0)
            self.tail = np.zeros((size, 2), dtype="float32")

    def reset(self):
        if self.tail is not None:
            self.tail.fill(0)

    def process(self, x):
        n = len(x)
        self._prepare(n)
        y = np.fft.irfft(np.fft.rfft(x, self.size, axis=0) * self.H, self.size, axis=0)
        self.tail += y.astype("float32")
        out = self.tail[:n].copy()
        self.tail[:-n] = self.tail[n:]
        self.tail[-n:] = 0
        return out


# --------------------------------------------------------------------------- #
# Beat analysis (3.3, experimental): tempo, beat grid, key, where the music
# starts and ends. Used by /bpm, the BPM-matched crossfade, /flow and the
# editor's Smart Extend. Pure numpy, runs on worker threads.
#
# Tempo: an onset-strength envelope (spectral flux of a log-magnitude STFT at
# ~11 kHz), autocorrelated over 60-200 BPM with a gentle preference for
# 90-140, then refined to a fixed beat grid (period + phase) by a comb search
# over the whole song. Beats: that grid, each beat nudged to the nearest onset.
# Key: a chroma profile correlated with the Krumhansl-Schmuckler profiles.
# --------------------------------------------------------------------------- #
ANA_SR = 11025
ANA_HOP = 128
ANA_VERSION = 2
ANA_LAG = 0.075            # the onset envelope runs this much early (measured on synthetic drums)
KEY_NAMES = ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]
# Camelot wheel numbers for major (B) and minor (A) keys by tonic pitch class
CAMELOT_MAJOR = [8, 3, 10, 5, 12, 7, 2, 9, 4, 11, 6, 1]
CAMELOT_MINOR = [5, 12, 7, 2, 9, 4, 11, 6, 1, 8, 3, 10]
_KS_MAJOR = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
_KS_MINOR = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])


def _ana_mono(data, sr):
    """(n, 2) audio -> mono float32 near ANA_SR (box-filter decimation)."""
    mono = data.mean(axis=1, dtype="float32") if data.ndim == 2 else data.astype("float32")
    f = max(1, int(round(sr / ANA_SR)))
    if f > 1:
        n = len(mono) // f * f
        mono = mono[:n].reshape(-1, f).mean(axis=1)
    return mono, sr / f


def _stft_mag(x, nfft, hop):
    """Magnitude STFT, frames in rows. Done in slices to bound memory."""
    if len(x) < nfft:
        x = np.pad(x, (0, nfft - len(x)))
    n = 1 + (len(x) - nfft) // hop
    win = np.hanning(nfft).astype("float32")
    out = np.empty((n, nfft // 2 + 1), "float32")
    idx = np.arange(nfft)[None, :]
    for a in range(0, n, 4096):
        b = min(n, a + 4096)
        fr = x[(np.arange(a, b) * hop)[:, None] + idx] * win
        out[a:b] = np.abs(np.fft.rfft(fr, axis=1))
    return out


def onset_envelope(mono, sr):
    """Spectral-flux onset strength, one value per ANA_HOP samples."""
    mag = _stft_mag(mono, 1024, ANA_HOP)
    freqs = np.fft.rfftfreq(1024, 1 / sr)
    mag = mag[:, (freqs > 30) & (freqs < 5000)]
    lg = np.log1p(1000 * mag)
    flux = np.maximum(0, np.diff(lg, axis=0)).sum(axis=1)
    flux = np.concatenate([[0.0], flux]).astype("float32")
    # remove the slowly moving part so loud and quiet passages count alike
    k = 32
    if len(flux) > k:
        loc = np.convolve(flux, np.ones(k) / k, mode="same")
        flux = np.maximum(0, flux - loc)
    s = flux.std()
    return flux / s if s > 0 else flux, sr / ANA_HOP


def _tempo_coarse(env, fps, lo=60.0, hi=200.0):
    n = len(env)
    if n < fps * 8:
        return 0.0
    e = env - env.mean()
    spec = np.fft.rfft(e, 2 * n)
    ac = np.fft.irfft(spec * np.conj(spec))[:n]
    ac /= ac[0] if ac[0] > 0 else 1
    lags = np.arange(int(fps * 60 / hi), int(fps * 60 / lo) + 1)
    bpm = 60 * fps / lags
    # a beat is also supported by its double: add half-weight of 2x lag
    score = ac[lags] + 0.5 * ac[np.minimum(2 * lags, n - 1)]
    prior = np.exp(-0.5 * (np.log2(bpm / 120.0) / 0.9) ** 2)
    i = int(np.argmax(score * prior))
    if 0 < i < len(lags) - 1:            # parabolic interpolation between lags
        a, b, c = score[i - 1], score[i], score[i + 1]
        d = (a - c) / (2 * (a - 2 * b + c)) if (a - 2 * b + c) else 0.0
        return float(60 * fps / (lags[i] + d))
    return float(bpm[i])


def _comb(env, period, phase):
    t = phase + np.arange(int((len(env) - 1 - phase) / period) + 1) * period
    i0 = t.astype(np.int64)
    f = t - i0
    i1 = np.minimum(i0 + 1, len(env) - 1)
    return float((env[i0] * (1 - f) + env[i1] * f).mean())


def beat_grid(env, fps, bpm):
    """Refine bpm (+-2 %) and find the phase: (bpm, first beat in seconds)."""
    best = (-1.0, bpm, 0.0)
    for cand in bpm * np.linspace(0.98, 1.02, 41):
        period = 60 * fps / cand
        for phase in np.arange(0, period, 0.5):
            s = _comb(env, period, phase)
            if s > best[0]:
                best = (s, cand, phase)
    _, b, ph = best
    # finer pass around the winner
    for cand in b * np.linspace(0.999, 1.001, 21):
        period = 60 * fps / cand
        for phase in np.arange(max(0, ph - 1), ph + 1, 0.1):
            s = _comb(env, period, phase)
            if s > best[0]:
                best = (s, cand, phase)
    _, b, ph = best
    return float(b), float(ph / fps)


def track_beats(env, fps, bpm, first):
    """Beat times (s) over the song: the grid, each beat nudged (<= 8 % of a beat)
    to the strongest onset nearby, so a slightly drifting tempo is followed."""
    period = 60.0 / bpm
    out, t = [], first
    end = len(env) / fps
    win = 0.08 * period
    off = 0.0
    while t + off < end:
        c = t + off
        a, b = int((c - win) * fps), int((c + win) * fps) + 1
        a, b = max(0, a), min(len(env), b)
        if b > a and env[a:b].max() > 1.0:
            j = a + int(np.argmax(env[a:b]))
            off += 0.25 * (j / fps - c)     # follow drift slowly
            c = c + 0.5 * (j / fps - c)
        out.append(c + ANA_LAG)
        t += period
    return np.array(out)


def music_span(mono, sr, thresh_db=-35.0):
    """(start, end) in seconds of the audible part (leading/trailing quiet cut)."""
    hop = int(sr * 0.05)
    n = len(mono) // hop
    if n < 2:
        return 0.0, len(mono) / sr
    rms = np.sqrt((mono[:n * hop].reshape(n, hop) ** 2).mean(axis=1) + 1e-12)
    db = 20 * np.log10(rms)
    loud = np.nonzero(db > db.max() + thresh_db)[0]
    if not len(loud):
        return 0.0, len(mono) / sr
    return loud[0] * hop / sr, (loud[-1] + 1) * hop / sr


def detect_key(mono, sr):
    """(tonic pitch class 0-11, is_minor, confidence)."""
    mag = _stft_mag(mono[::2] if sr > 8000 else mono, 4096, 2048)
    fs = (sr / 2 if sr > 8000 else sr)
    freqs = np.fft.rfftfreq(4096, 1 / fs)
    ok = (freqs > 55) & (freqs < 2000)
    pc = (np.round(12 * np.log2(freqs[ok] / 440.0)) + 9) % 12
    e = mag[:, ok] ** 2
    chroma = np.array([e[:, pc == k].sum() for k in range(12)])
    chroma = np.log1p(chroma / (chroma.max() or 1) * 100)
    best = (-2, 0, False)
    for k in range(12):
        for minor, prof in ((False, _KS_MAJOR), (True, _KS_MINOR)):
            r = np.corrcoef(chroma, np.roll(prof, k))[0, 1]
            if r > best[0]:
                best = (r, k, minor)
    return best[1], best[2], float(best[0])


def key_name(k, minor):
    return KEY_NAMES[k] + ("m" if minor else "")


def camelot(k, minor):
    return f"{(CAMELOT_MINOR if minor else CAMELOT_MAJOR)[k]}{'A' if minor else 'B'}"


def analyze_audio(data, sr):
    """Everything the experimental features need about one song (a small dict)."""
    mono, asr = _ana_mono(data, sr)
    env, fps = onset_envelope(mono, asr)
    bpm = _tempo_coarse(env, fps)
    start, end = music_span(mono, asr)
    out = {"v": ANA_VERSION, "length": len(data) / sr, "sr": sr,
           "start": round(start, 3), "end": round(end, 3), "bpm": 0.0, "beat": 0.0,
           "energy": round(float(np.sqrt((mono ** 2).mean())), 4)}
    if bpm:
        bpm, first = beat_grid(env, fps, bpm)
        first = (first + ANA_LAG) % (60.0 / bpm)
        out["bpm"], out["beat"] = round(bpm, 3), round(first, 4)
    k, minor, conf = detect_key(mono, asr)
    out.update(key=k, minor=minor, key_conf=round(conf, 3))
    return out



def beat_features(mono, sr, beats):
    """One fingerprint per beat (timbre bands + chroma), unit length."""
    mag = _stft_mag(mono, 2048, 512)
    fps = sr / 512
    freqs = np.fft.rfftfreq(2048, 1 / sr)
    edges = np.geomspace(40, min(5000, sr / 2 - 1), 17)
    bands = [(freqs >= a) & (freqs < b) for a, b in zip(edges[:-1], edges[1:])]
    ok = (freqs > 55) & (freqs < 2000)
    pc = ((np.round(12 * np.log2(freqs[ok] / 440.0)) + 9) % 12).astype(int)
    e = mag ** 2
    timbre = np.log1p(np.stack([e[:, b].sum(axis=1) for b in bands], 1) * 100)
    ce = e[:, ok]
    chroma = np.stack([ce[:, pc == k].sum(axis=1) for k in range(12)], 1)
    chroma = chroma / (chroma.sum(axis=1, keepdims=True) + 1e-9)
    fr = np.clip((beats * fps).astype(int), 0, len(mag) - 1)
    fr = np.append(fr, len(mag))
    T, H = [], []
    for a, b in zip(fr[:-1], fr[1:]):
        b = max(b, a + 1)
        T.append(timbre[a:b].mean(axis=0))
        H.append(chroma[a:b].mean(axis=0))
    T, H = np.array(T), np.array(H)
    T = (T - T.mean(0)) / (T.std(0) + 1e-6)
    H = (H - H.mean(0)) / (H.std(0) + 1e-6)
    f = np.concatenate([T, 1.2 * H], 1)
    return f / (np.linalg.norm(f, axis=1, keepdims=True) + 1e-9)


# --------------------------------------------------------------------------- #
# Smart Extend (3.3, experimental, Muzakk Editor): find passages that repeat
# and loop them. Beats i < j make a good loop when the 16 beats from i sound
# like the 16 from j (and the 4 before them do too): jumping back from j to i
# then goes unnoticed. The song is rebuilt as
#   [0, j1) + [i1, j1) x n1 + [j1, j2) + [i2, j2) x n2 + ... + [jk, end)
# with a short crossfade at every jump, cut just before the beat.
# --------------------------------------------------------------------------- #
def find_loops(feat, beats, start_s, end_s, min_beats=16, ahead=16, behind=4, keep=4):
    """Loops [(score, i, j)], best first, not overlapping each other."""
    n = len(feat)
    if n < min_beats + ahead + behind + 2:
        return []
    S = feat @ feat.T
    D = np.zeros_like(S)
    for k in range(-behind, ahead):
        a, b = max(0, -k), min(n, n - k)
        sh = np.full_like(S, -1.0)
        sh[a:b, a:b] = S[a + k:b + k, a + k:b + k]
        D += sh
    D /= ahead + behind
    ok = (beats > start_s + 2) & (beats < end_s - 8)
    ok[:behind] = False
    ok[n - ahead:] = False
    i, j = np.meshgrid(np.arange(n), np.arange(n), indexing="ij")
    L = j - i
    valid = ok[:, None] & ok[None, :] & (L >= min_beats)
    bonus = np.where(L % 16 == 0, 0.04, np.where(L % 8 == 0, 0.02,
                                                 np.where(L % 4 == 0, 0.0, -0.08)))
    score = np.where(valid, D + bonus, -9.0)
    order = np.argsort(score, axis=None)[::-1]
    picked = []
    for flat in order[:20000]:
        s = float(score.flat[flat])
        if s < 0.55:
            break
        a, b = divmod(int(flat), n)
        if all(b <= q[1] or a >= q[2] for q in picked):
            picked.append((s, a, b))
            if len(picked) >= keep:
                break
    return picked


def plan_extension(loops, beats, extra):
    """Choose how often to repeat each loop to add about `extra` seconds.
    Returns {(i, j): repeats}."""
    uses = {}
    left = extra
    if not loops:
        return uses
    cap = 8 if len(loops) == 1 else 3
    lens = {(i, j): beats[j] - beats[i] for _, i, j in loops}
    while left > 0:
        free = [(s, i, j) for s, i, j in loops if uses.get((i, j), 0) < cap]
        if not free:
            if cap >= 8:
                break
            cap = 8                     # long target: let the loops repeat more
            continue
        fits = [c for c in free if lens[c[1], c[2]] <= left * 1.25]
        if fits:
            s, i, j = max(fits)
        else:
            s, i, j = min(free, key=lambda c: lens[c[1], c[2]])
            if lens[i, j] > left * 2:       # would overshoot by too much: stop here
                break
        uses[i, j] = uses.get((i, j), 0) + 1
        left -= lens[i, j]
    return uses


def render_extension(data, sr, beats, uses, xfade=0.04, lead=0.02):
    """Build the extended audio. Returns (audio, pieces) where pieces are
    (start in the output, length, is_repeat) for drawing the seams."""
    cut = lambda b: max(0, int((beats[b] - lead) * sr))
    segs = []                       # (src_a, src_b, is_repeat)
    pos = 0
    for (i, j) in sorted(uses):
        segs.append((pos, cut(j), False))
        segs += [(cut(i), cut(j), True)] * uses[i, j]
        pos = cut(j)
    segs.append((pos, len(data), False))
    segs = [s for s in segs if s[1] > s[0]]
    total = sum(b - a for a, b, _ in segs)
    h = max(1, int(xfade * sr / 2))
    out = np.zeros((total + 2 * h, 2), "float32")
    o = 0
    pieces = []
    for k, (a, b, rep) in enumerate(segs):
        lo = max(0, a - h) if k else a          # overlap the neighbours by h each side
        hi = min(len(data), b + h) if k < len(segs) - 1 else b
        x = data[lo:hi].copy()
        head, tail = a - lo, hi - b
        if k:
            f = min(len(x), head + h)
            x[:f] *= (np.sin(np.linspace(0, np.pi / 2, f, dtype="float32")) ** 2)[:, None]
        if k < len(segs) - 1:
            f = min(len(x), tail + h)
            x[len(x) - f:] *= (np.cos(np.linspace(0, np.pi / 2, f, dtype="float32")) ** 2)[:, None]
        at = h + o - head
        out[at:at + len(x)] += x
        pieces.append((o, b - a, rep))
        o += b - a
    return out[h:h + total], pieces


# --------------------------------------------------------------------------- #
# Live effects for the player (3.3, experimental): karaoke and 8D. They run in
# the PortAudio callback, so they are block-based and fully vectorised.
# --------------------------------------------------------------------------- #
class Karaoke:
    """Vocal remover: keeps the side signal (L - R, where centred vocals cancel)
    and puts back the bass of the mid signal so kick and bass survive."""

    def __init__(self, sr):
        self.m = max(8, int(sr / 180))      # box filter, first null near 180 Hz
        self.h1 = np.zeros(self.m - 1, "float64")
        self.h2 = np.zeros(self.m - 1, "float64")

    def _box(self, x, hist):
        y = np.concatenate([hist, x])
        c = np.cumsum(np.concatenate([[0.0], y]))
        return (c[self.m:] - c[:-self.m]) / self.m, y[-(self.m - 1):]

    def process(self, x):
        mid = x.mean(axis=1, dtype="float64")
        side = (x[:, 0] - x[:, 1]) * 0.5
        bass, self.h1 = self._box(mid, self.h1)
        bass, self.h2 = self._box(bass, self.h2)
        bass = bass.astype("float32")
        x[:, 0] = bass + side * 1.4
        x[:, 1] = bass - side * 1.4


class Orbit:
    """8D audio: the song circles around your head (equal-power auto-pan of a
    mostly-mono mix, quieter and a little duller when it is "behind" you)."""

    def __init__(self, sr, period=10.0):
        self.sr, self.period, self.t = sr, period, 0
        self.lp = np.zeros(2, "float32")

    def process(self, x):
        n = len(x)
        th = 2 * np.pi * (self.t + np.arange(n)) / (self.sr * self.period)
        self.t = (self.t + n) % int(self.sr * self.period)
        pan = np.sin(th).astype("float32")
        front = (0.85 + 0.15 * np.cos(th)).astype("float32")
        mono = x.mean(axis=1)
        a = (pan + 1) * (np.pi / 4)
        gl, gr = np.cos(a) * 1.4142, np.sin(a) * 1.4142
        x[:, 0] = (0.75 * mono * gl + 0.25 * x[:, 0]) * front
        x[:, 1] = (0.75 * mono * gr + 0.25 * x[:, 1]) * front


class PitchShift:
    """Pitch without changing speed (3.3): two read heads sweep through a short
    delay line at the pitch ratio and crossfade, so the song keeps its tempo
    while its key moves up or down (-12 .. +12 semitones)."""

    def __init__(self, sr, window=0.06):
        self.w = float(int(sr * window))
        self.hist = np.zeros((int(self.w) + 4, 2), "float32")
        self.phase = 0.0

    def reset(self):
        self.hist.fill(0)
        self.phase = 0.0

    def process(self, x, semis):
        n = len(x)
        ratio = 2.0 ** (semis / 12.0)
        buf = np.concatenate([self.hist, x])
        h = len(self.hist)
        d1 = (self.phase + np.arange(n) * (1.0 - ratio)) % self.w
        self.phase = float((self.phase + n * (1.0 - ratio)) % self.w)
        out = np.zeros_like(x)
        for d in (d1, (d1 + self.w / 2) % self.w):
            pos = h + np.arange(n) - d - 1
            i0 = pos.astype(np.int64)
            t = (pos - i0)[:, None].astype("float32")
            g = (np.sin(np.pi * d / self.w) ** 2)[:, None].astype("float32")
            out += (buf[i0] * (1 - t) + buf[i0 + 1] * t) * g
        self.hist = buf[-h:].copy()
        x[:] = out


class ShelfEQ:
    """Bass and treble (3.4): a low shelf around 120 Hz and a high shelf around
    6 kHz, -12 .. +12 dB each. Built as one minimum-phase FIR (no added latency, so
    turning it on or off doesn't shift the music) and run with FFT overlap-add."""

    TAPS = 2048

    def __init__(self, sr, lo=120.0, hi=6000.0):
        self.sr, self.lo, self.hi = sr, lo, hi
        self.key = None
        self.h = None
        self.size = 0
        self.H = None
        self.tail = None
        self.active = False

    def response_db(self, f, bass, treble):
        f = np.maximum(f, 1e-3)
        return bass / (1 + (f / self.lo) ** 2) + treble / (1 + (self.hi / f) ** 2)

    def _design(self, bass, treble):
        n = 16384
        f = np.fft.rfftfreq(n, 1 / self.sr)
        logmag = self.response_db(f, bass, treble) * (np.log(10) / 20)
        cep = np.fft.irfft(logmag, n)
        fold = np.zeros(n)
        fold[0] = 1
        fold[1:n // 2] = 2
        fold[n // 2] = 1
        h = np.fft.irfft(np.exp(np.fft.rfft(cep * fold)), n)[:self.TAPS]
        fade = 256
        h[-fade:] *= 0.5 + 0.5 * np.cos(np.linspace(0, np.pi, fade))
        return h

    def _prepare(self, frames, bass, treble):
        key = (round(bass, 2), round(treble, 2))
        size = 1 << (frames + self.TAPS - 1).bit_length()
        if key != self.key or size != self.size:
            if size != self.size:
                old = self.tail
                self.tail = np.zeros((size, 2), dtype="float32")
                if old is not None:
                    k = min(len(old), size)
                    self.tail[:k] = old[:k]
            self.key, self.size = key, size
            self.h = self._design(bass, treble)
            self.H = np.fft.rfft(self.h, size)[:, None]

    def reset(self):
        if self.tail is not None:
            self.tail.fill(0)
        self.active = False

    def process(self, x, bass, treble):
        n = len(x)
        self._prepare(n, bass, treble)
        self.active = True
        y = np.fft.irfft(np.fft.rfft(x, self.size, axis=0) * self.H, self.size, axis=0)
        self.tail += y.astype("float32")
        x[:] = self.tail[:n]
        self.tail[:-n] = self.tail[n:]
        self.tail[-n:] = 0


class Feed:
    """The decoder's view of one song: hands out output-rate frames, either the
    decoded blocks untouched (step 1, the normal gapless path) or resampled by
    linear interpolation at `step` source frames per output frame, which can
    glide to a new step (the BPM-matched crossfade plays the incoming song at
    the outgoing song's tempo, then eases back like a DJ's pitch fader)."""

    def __init__(self, blocks, frame, base=1.0, step=None):
        self.blocks, self.pos = blocks, frame       # pos: next source frame
        self.base = base                            # source rate / output rate
        self.step = base if step is None else step
        self.target, self.ramp = self.step, 0
        self.buf = np.zeros((0, 2), "float32")
        self.frac = 0.0
        self.eof = False

    @property
    def out_pos(self):
        """Position in output-rate frames (what the engine shows and seeks by)."""
        return int(self.pos / self.base)

    def close(self):
        try:
            self.blocks.close()
        except Exception:
            pass

    def glide(self, target, frames):
        self.target, self.ramp = target, max(1, int(frames))

    def _more(self):
        raw = next(self.blocks)         # StopIteration / errors go to the caller
        return np.frombuffer(raw, dtype="float32").reshape(-1, 2)

    def read(self, limit=None):
        """Next frames (None at the end). limit caps the SOURCE frames used."""
        if self.step == 1.0 and self.ramp == 0 and self.frac == 0.0:
            if len(self.buf):
                data, self.buf = self.buf, np.zeros((0, 2), "float32")
            else:
                try:
                    data = self._more()
                except StopIteration:
                    return None
            if limit is not None and len(data) > limit:
                data, self.buf = data[:max(1, limit)], data[max(1, limit):]
            self.pos += len(data)
            return data
        n = 4096
        if limit is not None:
            n = max(1, min(n, int(limit / max(self.step, 1e-6))))
        return self.read_out(n, pad=False)

    def read_out(self, n, pad=True):
        """Exactly n output frames (zero padded at the end when pad)."""
        if self.ramp:
            k = min(n, self.ramp)
            steps = np.full(n, self.target, "float64")
            steps[:k] = self.step + (self.target - self.step) * (np.arange(1, k + 1) / self.ramp)
            self.step = float(steps[k - 1]) if k < self.ramp else self.target
            self.ramp -= k
            if not self.ramp:
                self.step = self.target
        else:
            steps = np.full(n, self.step, "float64")
        idx = self.frac + np.concatenate([[0.0], np.cumsum(steps[:-1])])
        end = self.frac + steps.sum()
        need = int(idx[-1]) + 2
        while len(self.buf) < need and not self.eof:
            try:
                self.buf = np.concatenate([self.buf, self._more()])
            except StopIteration:
                self.eof = True
        got = len(self.buf)
        m = n if got >= need else int(np.searchsorted(idx, got - 1, side="left"))
        out = np.zeros((n if pad else m, 2), "float32")
        if m > 0:
            i0 = idx[:m].astype(np.int64)
            t = (idx[:m] - i0)[:, None].astype("float32")
            out[:m] = self.buf[i0] * (1 - t) + self.buf[np.minimum(i0 + 1, got - 1)] * t
        used = min(int(end), got) if m == n else got
        self.frac = end - int(end) if m == n else 0.0
        self.buf = self.buf[used:]
        self.pos += used
        if self.step == 1.0 and not self.ramp and self.frac < 0.02:
            self.frac = 0.0             # back to the untouched path (a < 1-sample nudge)
        if not pad and m == 0:
            return None
        return out


# --------------------------------------------------------------------------- #
# Widgets
# --------------------------------------------------------------------------- #
def gradient(t):
    t = max(0.0, min(1.0, t)) * (len(GRADIENT) - 1)
    i = min(int(t), len(GRADIENT) - 2)
    f = t - i
    a = [int(GRADIENT[i][k:k + 2], 16) for k in (1, 3, 5)]
    b = [int(GRADIENT[i + 1][k:k + 2], 16) for k in (1, 3, 5)]
    return "#%02x%02x%02x" % tuple(round(x + (y - x) * f) for x, y in zip(a, b))


def _cw(ch):
    return 2 if unicodedata.east_asian_width(ch) in "WF" else 1


def fit(s, w):
    """Pad/truncate to w terminal cells (CJK characters take two)."""
    width = sum(_cw(ch) for ch in s)
    if width <= w:
        return s + " " * (w - width)
    out, used = [], 0
    for ch in s:
        if used + _cw(ch) > w - 1:
            break
        out.append(ch)
        used += _cw(ch)
    return "".join(out) + "…" + " " * (w - 1 - used)


def setup_tags(text, size=10):
    """Shared colour/font tags for every rich text line."""
    bold = tkfont.Font(family=MONO, size=size, weight="bold")
    for name in ("fg", "dim", "faint", "claude", "claude_hi", "green", "cyan", "blue",
                 "purple", "pink", "yellow", "red"):
        text.tag_configure(name, foreground=C[name])
    text.tag_configure("bold", font=bold)
    text.tag_configure("sym", font=(SYM, size))


COLOR_TAGS = ("fg", "dim", "faint", "claude", "claude_hi", "green", "cyan", "blue",
              "purple", "pink", "yellow", "red")


class Backdrop:
    """One picture behind a whole window. Every see-through widget (Backed) draws
    the same image, shifted by its own place in the window, so the pieces line up
    into a single picture. The theme's background colour sits behind the picture:
    opacity 1 shows the picture as it is, 0 shows only the colour."""

    def __init__(self, root):
        self.root = root
        self.src = None             # PIL picture, or None
        self.opacity = 0.4
        self.photo = None
        self.users = []
        self._key = self._fit_job = self._place_job = None
        root.bind("<Configure>", self._moved, add="+")   # also sees every child move
        root.bind("<Map>", self._moved, add="+")

    def set(self, image, opacity=None):
        self.src = image if Image is not None else None
        if opacity is not None:
            self.opacity = max(0.0, min(1.0, opacity))
        self.fit()

    def _moved(self, e):
        if self.src is None:
            return
        if e.widget is self.root and e.type == tk.EventType.Configure:
            if self._fit_job:
                self.root.after_cancel(self._fit_job)
            self._fit_job = self.root.after(60, self.fit)
        if self._place_job is None:
            self._place_job = self.root.after_idle(self.place)

    def place(self):
        self._place_job = None
        self.users = [u for u in self.users if u.winfo_exists()]
        for u in self.users:
            u._bd_place()

    @paletted
    def fit(self):
        """Scale the picture to cover the window, mix it with the theme colour."""
        self._fit_job = None
        had = self.photo is not None
        w, h = self.root.winfo_width(), self.root.winfo_height()
        if self.src is None or w < 8 or h < 8:
            self.photo = self._key = None
        else:
            key = (id(self.src), w, h, self.opacity, C["bg"])
            if key == self._key:
                return
            src = self.src
            scale = max(w / src.width, h / src.height)      # cover the window, crop the rest
            sw, sh = max(w, round(src.width * scale)), max(h, round(src.height * scale))
            x0, y0 = (sw - w) // 2, (sh - h) // 2
            img = src.resize((sw, sh), Image.BILINEAR).crop((x0, y0, x0 + w, y0 + h))
            img = Image.blend(Image.new("RGB", (w, h), C["bg"]), img, self.opacity)
            self.photo, self._key = ImageTk.PhotoImage(img, master=self.root), key
        self.place()
        if had != (self.photo is not None):     # text colours differ on a picture
            for u in self.users:
                u._render()


class Backed:
    """Mixin for a Canvas: lets the window's Backdrop picture show through it.
    Widgets in a window without a Backdrop just keep their background colour."""
    _bd = None

    def _bd_init(self):
        w = self.master
        while w is not None:                # pages marked _solid keep the plain colour
            own = getattr(w, "_backdrop", None)
            if own is not None:             # a frame with its own picture (PlayerPreview)
                self._bd = own
                own.users.append(self)
                self._bd_place()
                return
            if getattr(w, "_solid", False):
                return
            w = w.master
        self._bd = getattr(self.winfo_toplevel(), "backdrop", None)
        if self._bd is not None:
            self._bd.users.append(self)
            self._bd_place()

    @property
    def pictured(self):
        return self._bd is not None and self._bd.photo is not None

    def _bd_place(self):
        bd = self._bd
        if bd is None or bd.photo is None:
            tk.Canvas.delete(self, "bg")
            return
        x = bd.root.winfo_rootx() - self.winfo_rootx()
        y = bd.root.winfo_rooty() - self.winfo_rooty()
        if self.find_withtag("bg"):
            self.coords("bg", x, y)
            self.itemconfigure("bg", image=bd.photo)
        else:
            self.create_image(x, y, anchor="nw", image=bd.photo, tags="bg")
        self.tag_lower("bg")

    def _ink(self, key):
        """Palette colour for text; the faintest one is lifted on a picture."""
        return C["dim" if key == "faint" and self.pictured else key]

    def _render(self):
        pass


class BackCanvas(Backed, tk.Canvas):
    """A plain see-through Canvas; also used in place of a Frame to hold widgets."""

    def __init__(self, master, **kw):
        kw = {"bd": 0, "highlightthickness": 0, "bg": C["bg"], "width": 1, "height": 1, **kw}
        super().__init__(master, **kw)
        self._bd_init()


class BackLabel(Backed, tk.Canvas):
    """A one-line label drawn on a Canvas. fg is a palette key. hover=True lights
    it up under the pointer (the header buttons)."""

    def __init__(self, master, text="", size=10, fg="fg", width=None, anchor="center",
                 padx=0, pady=0, hover=False, **kw):
        self.font = tkfont.Font(family=MONO, size=size)
        self._text, self._fg, self._anchor, self._padx, self._hot = text, fg, anchor, padx, False
        self._wchars, self._pady = width, pady
        super().__init__(master, bd=0, highlightthickness=0, bg=C["bg"], **kw)
        self.refit()
        self.bind("<Configure>", lambda e: self._render())
        if hover:
            self.bind("<Enter>", lambda e: self._hover(True))
            self.bind("<Leave>", lambda e: self._hover(False))
        self._bd_init()

    def refit(self):
        """Size from the font (again after a font change)."""
        f = self.font
        w = (self._wchars * f.measure("0") if self._wchars else f.measure(self._text))
        tk.Canvas.configure(self, width=w + 2 * self._padx,
                            height=f.metrics("linespace") + 2 * self._pady)
        self._render()

    def _hover(self, on):
        self._hot = on
        self._render()

    def configure(self, cnf=None, **kw):
        if isinstance(cnf, dict):
            kw, cnf = {**cnf, **kw}, None
        mine = [k for k in ("text", "fg") if k in kw]
        for k in mine:
            setattr(self, "_" + k, kw.pop(k))
        if mine:
            self._render()
            if not kw:
                return None
        return super().configure(cnf, **kw)
    config = configure

    @paletted
    def _render(self):
        self.delete("t")
        w, h = self.winfo_width(), self.winfo_height()
        if self._hot:
            self.create_rectangle(0, 0, w, h, fill=C["btn_hover"], width=0, tags="t")
        x = {"w": self._padx, "e": w - self._padx}.get(self._anchor, w / 2)
        self.create_text(x, h / 2, anchor=self._anchor, text=self._text, font=self.font,
                         fill=self._ink(self._fg), tags="t")


class RichLine(Backed, tk.Canvas):
    """A multi-coloured label drawn on a Canvas: set([(text, "tag tag"), ...]).
    Tags: a palette colour, "bold", "sym" (symbol font); any other tag only names
    the piece for tag_bind / tag_names. "\\n" in a text starts a new line."""

    def __init__(self, master, size=10, height=1, bg=None, width=80, **kw):
        self.font = tkfont.Font(family=MONO, size=size)
        self.bold = tkfont.Font(family=MONO, size=size, weight="bold")
        self.symf = tkfont.Font(family=SYM, size=size)
        self._ls = self.font.metrics("linespace")
        self._cell = max(1, self.font.measure("0"))
        self._geo = {"padx": 10, "pady": 2, "spacing1": 0, "spacing3": 0,
                     "height": height, "width": width}
        self._last, self._spans = None, []
        super().__init__(master, bd=0, highlightthickness=0, bg=bg or C["bg"], cursor="arrow",
                         takefocus=0, **kw)
        self._resize()
        self._bd_init()

    def refit(self):
        self._ls = self.font.metrics("linespace")
        self._cell = max(1, self.font.measure("0"))
        self._resize()
        self._render()

    def _line_h(self):
        return self._ls + self._geo["spacing1"] + self._geo["spacing3"]

    def _resize(self):
        g = self._geo
        tk.Canvas.configure(self, width=g["width"] * self._cell + 2 * g["padx"],
                            height=g["height"] * self._line_h() + 2 * g["pady"])

    def configure(self, cnf=None, **kw):
        if isinstance(cnf, dict):
            kw, cnf = {**cnf, **kw}, None
        mine = [k for k in self._geo if k in kw]
        for k in mine:
            self._geo[k] = int(kw.pop(k))
        kw.pop("state", None)
        if mine:
            self._resize()
            self._render()
            if not kw:
                return None
        return super().configure(cnf, **kw)
    config = configure

    def set(self, parts):
        if parts == self._last:
            return
        self._last = parts
        self._render()

    @paletted
    def _render(self):
        self.delete("t")
        self._spans = []
        g = self._geo
        lh = self._line_h()
        x, line = g["padx"], 0
        for text, tags in self._last or ():
            tags = tags.split() if tags else []
            font = self.symf if "sym" in tags else self.bold if "bold" in tags else self.font
            color = next((t for t in tags if t in COLOR_TAGS), "fg")
            for k, piece in enumerate(text.split("\n")):
                if k:
                    x, line = g["padx"], line + 1
                if not piece:
                    continue
                w = font.measure(piece)
                if tags or piece.strip():
                    y = g["pady"] + line * lh + g["spacing1"] + self._ls / 2
                    self.create_text(x, y, anchor="w", text=piece, font=font,
                                     fill=self._ink(color),
                                     tags=("t",) + tuple("t_" + t for t in tags))
                self._spans.append((line, x, x + w, tuple(tags)))
                x += w

    def tag_bind(self, tag, sequence=None, func=None, add=None):
        return super().tag_bind("t_" + tag, sequence, func, add)

    def text_width(self, parts):
        """Pixel width of a one-line [(text, tags)] in this line's fonts (3.6)."""
        n = 0
        for text, tags in parts:
            tags = tags.split() if tags else []
            font = self.symf if "sym" in tags else self.bold if "bold" in tags else self.font
            n += font.measure(text.replace("\n", ""))
        return n

    def tag_names(self, index=None):
        """Tags of the piece at "@x,y"."""
        if not index:
            return ()
        x, y = (int(float(v)) for v in str(index).lstrip("@").split(","))
        line = (y - self._geo["pady"]) // self._line_h()
        for ln, x0, x1, tags in self._spans:
            if ln == line and x0 <= x < x1:
                return tags
        return ()


class MarqueeLine(RichLine):
    """3.5 (the mini player's song line): a one-line RichLine whose text, when it is
    too long for the line, scrolls from right to left in a loop, pausing a moment
    at the start. set(parts, key): a new key (another song) starts it over."""
    GAP, STEP, TICK, HOLD = "     ·     ", 1, 30, 1800

    def __init__(self, master, **kw):
        self._shift, self._loop, self._job, self._key = 0, 0, None, None
        super().__init__(master, **kw)

    def set(self, parts, key=None):
        if key != self._key:
            self._key, self._shift = key, 0
            self._schedule(self.HOLD)
        super().set(parts)

    @paletted
    def _render(self):
        parts = self._last
        super()._render()
        g = self._geo
        end = max((s[2] for s in self._spans), default=g["padx"])
        if end - g["padx"] <= g["width"] * self._cell:
            self._loop, self._shift = 0, 0          # it fits: no scrolling
            return
        self._loop = end - g["padx"] + self.font.measure(self.GAP)
        try:                                        # the text twice, so it loops seamlessly
            self._last = list(parts) + [(self.GAP, "faint")] + list(parts)
            super()._render()
        finally:
            self._last = parts
        self._shift %= self._loop
        if self._shift:
            self.move("t", -self._shift, 0)
        if self._job is None:
            self._schedule(self.HOLD)

    def _schedule(self, ms):
        if self._job is not None:
            try:
                self.after_cancel(self._job)
            except tk.TclError:
                pass
        try:
            self._job = self.after(ms, self._tick)
        except tk.TclError:
            self._job = None

    def _tick(self):
        self._job = None
        if not self._loop:
            return                                  # fits now; set()/_render restart it
        self._shift += self.STEP
        if self._shift >= self._loop:
            self.move("t", self._loop - self.STEP, 0)
            self._shift = 0
            return self._schedule(self.HOLD)        # back at the start: rest a moment
        self.move("t", -self.STEP, 0)
        self._schedule(self.TICK)


def wrap_parts(parts, cols):
    """Word-wrap [(text, tags)] to cols terminal cells: a list of lines, each
    again [(text, tags)]."""
    lines, cur, width, space = [], [], 0, -1
    for text, tags in parts:
        for ch in text:
            if ch == "\n":
                lines.append(cur)
                cur, width, space = [], 0, -1
                continue
            cw = _cw(ch)
            if width + cw > cols and cur:
                if ch == " ":
                    lines.append(cur)
                    cur, width, space = [], 0, -1
                    continue
                if space >= 0:
                    lines.append(cur[:space + 1])
                    cur = cur[space + 1:]
                    width = sum(_cw(c) for c, _ in cur)
                else:
                    lines.append(cur)
                    cur, width = [], 0
                space = -1
            if ch == " ":
                space = len(cur)
            cur.append((ch, tags))
            width += cw
    lines.append(cur)
    out = []
    for line in lines:
        segs = []
        for ch, tags in line:
            if segs and segs[-1][1] == tags:
                segs[-1][0] += ch
            else:
                segs.append([ch, tags])
        out.append([(t, tags) for t, tags in segs])
    return out


class LogView(Backed, tk.Canvas):
    """The message log: coloured, word-wrapped messages drawn on a Canvas, newest
    at the bottom. The mouse wheel scrolls back."""
    MAX, PADX, PADY = 400, 12, 6

    def __init__(self, master, lines=7, size=10):
        self.font = tkfont.Font(family=MONO, size=size)
        self.bold = tkfont.Font(family=MONO, size=size, weight="bold")
        self.symf = tkfont.Font(family=SYM, size=size)
        self._cell = max(1, self.font.measure("0"))
        self._lh = self.font.metrics("linespace") + 1
        self.items = []             # (serial, parts), oldest first
        self.serial = 0             # number the next message gets
        self._rows = []             # (serial, [(text, tags)]) after wrapping
        self._cols, self._top, self._stick, self._job = 80, 0, True, None
        self.lines = lines
        super().__init__(master, bd=0, highlightthickness=0, bg=C["bg"], cursor="arrow",
                         takefocus=0, width=1, height=lines * self._lh + 2 * self.PADY)
        self.bind("<Configure>", self._resized)
        self.bind("<MouseWheel>", lambda e: self.scroll(-3 if e.delta > 0 else 3))
        self.bind("<Button-4>", lambda e: self.scroll(-3))
        self.bind("<Button-5>", lambda e: self.scroll(3))
        self._bd_init()

    def set_lines(self, n):
        self.lines = n
        self.configure(height=n * self._lh + 2 * self.PADY)

    def refit(self):
        self._cell = max(1, self.font.measure("0"))
        self._lh = self.font.metrics("linespace") + 1
        self._cols = max(20, (self.winfo_width() - 2 * self.PADX) // self._cell)
        self._rows = [(s, row) for s, parts in self.items for row in wrap_parts(parts, self._cols)]
        self.set_lines(self.lines)
        self._schedule()

    def _visible(self):
        return max(1, (self.winfo_height() - 2 * self.PADY) // self._lh)

    def _resized(self, e):
        cols = max(20, (e.width - 2 * self.PADX) // self._cell)
        if cols != self._cols:
            self._cols = cols
            self._rows = [(s, row) for s, parts in self.items
                          for row in wrap_parts(parts, cols)]
        self._schedule()

    def add(self, parts, see=True):
        self.items.append((self.serial, parts))
        self._rows += [(self.serial, row) for row in wrap_parts(parts, self._cols)]
        self.serial += 1
        while len(self.items) > self.MAX:
            old = self.items.pop(0)[0]
            n = 0
            while n < len(self._rows) and self._rows[n][0] == old:
                n += 1
            del self._rows[:n]
            self._top = max(0, self._top - n)
        if see:
            self._stick = True
        self._schedule()

    def clear(self):
        self.items, self._rows, self._top, self._stick = [], [], 0, True
        self._schedule()

    def see_end(self):
        self._stick = True
        self._schedule()

    def see_item(self, serial):
        """Put the first line of a message at the top."""
        for i, (s, _) in enumerate(self._rows):
            if s >= serial:
                self._top, self._stick = i, False
                break
        self._schedule()

    def scroll(self, rows):
        last = max(0, len(self._rows) - self._visible())
        self._top = max(0, min(last, (last if self._stick else self._top) + rows))
        self._stick = self._top >= last
        self._schedule()
        return "break"

    def _schedule(self):
        if self._job is None:
            self._job = self.after_idle(self._draw)

    def _render(self):
        self._schedule()

    @paletted
    def _draw(self):
        self._job = None
        self.delete("t")
        vis = self._visible()
        last = max(0, len(self._rows) - vis)
        if self._stick:
            self._top = last
        self._top = max(0, min(self._top, last))
        for i, (_, row) in enumerate(self._rows[self._top:self._top + vis]):
            x, y = self.PADX, self.PADY + i * self._lh + self._lh / 2
            for text, tags in row:
                tags = tags.split() if tags else []
                font = self.symf if "sym" in tags else self.bold if "bold" in tags else self.font
                if text.strip():
                    color = next((t for t in tags if t in COLOR_TAGS), "fg")
                    self.create_text(x, y, anchor="w", text=text, font=font,
                                     fill=self._ink(color), tags="t")
                x += font.measure(text)


class SideTree(Backed, tk.Canvas):
    """The side tree (playlists, artists, albums) drawn on a Canvas so the window
    picture shows through. It answers the ttk.Treeview calls the player uses and
    sends <<TreeviewSelect>> the same way."""
    INDENT = 16

    def __init__(self, master):
        self.font = tkfont.Font(family=MONO, size=10)
        self.RH = max(24, self.font.metrics("linespace") + 6)
        self.nodes = {}             # iid -> {"text", "parent", "kids", "open", "tags"}
        self.top_ids = []
        self._sel = None
        self._rows = []             # (iid, depth) of every row that is not folded away
        self._first = 0
        self._tag_fg, self._tag_bg = {}, {}
        self._yscroll = None
        self._focused, self._job = False, None
        super().__init__(master, bd=0, highlightthickness=0, bg=C["bg"], cursor="arrow",
                         takefocus=1, width=200, height=200)
        self.bind("<Configure>", lambda e: self._schedule())
        self.bind("<FocusIn>", lambda e: self._focus(True))
        self.bind("<FocusOut>", lambda e: self._focus(False))
        self.bind("<Button-1>", self._click)
        self.bind("<Double-Button-1>", self._dclick)
        self.bind("<MouseWheel>", lambda e: self.scroll(-3 if e.delta > 0 else 3))
        self.bind("<Button-4>", lambda e: self.scroll(-3))
        self.bind("<Button-5>", lambda e: self.scroll(3))
        for key, d in (("Up", -1), ("Down", 1), ("Prior", -10), ("Next", 10),
                       ("Home", -10 ** 6), ("End", 10 ** 6)):
            self.bind(f"<{key}>", lambda e, d=d: (self._step(d), "break")[1])
        self.bind("<Left>", lambda e: (self._fold(False), "break")[1])
        self.bind("<Right>", lambda e: (self._fold(True), "break")[1])
        self._bd_init()

    # the Treeview calls
    def configure(self, cnf=None, **kw):
        if "yscrollcommand" in kw:
            self._yscroll = kw.pop("yscrollcommand")
            if not kw and cnf is None:
                return None
        return super().configure(cnf, **kw)
    config = configure

    def insert(self, parent, index="end", iid=None, text="", open=False, tags=()):
        self.nodes[iid] = {"text": text, "parent": parent, "kids": [], "open": bool(open),
                           "tags": tuple(tags)}
        (self.nodes[parent]["kids"] if parent else self.top_ids).append(iid)
        self._schedule()
        return iid

    def delete(self, *iids):
        for iid in iids:
            n = self.nodes.get(iid)
            if n is None:
                continue
            self.delete(*list(n["kids"]))
            (self.nodes[n["parent"]]["kids"] if n["parent"] else self.top_ids).remove(iid)
            del self.nodes[iid]
            if self._sel == iid:
                self._sel = None
        self._schedule()

    def get_children(self, item=""):
        return tuple(self.nodes[item]["kids"] if item else self.top_ids)

    def exists(self, iid):
        return iid in self.nodes

    def item(self, iid, option=None, **kw):
        n = self.nodes[iid]
        if option is not None:
            return n[option]
        if "tags" in kw:
            n["tags"] = tuple(kw["tags"])
        if "open" in kw:
            n["open"] = bool(kw["open"])
        self._schedule()
        return None

    def tag_configure(self, tag, foreground=None, background=None):
        if foreground:
            self._tag_fg[tag] = foreground
        if background:
            self._tag_bg[tag] = background
        self._schedule()

    def selection(self):
        return (self._sel,) if self._sel in self.nodes else ()

    def selection_set(self, iid):
        if iid not in self.nodes:
            return
        self._sel = iid
        self._schedule()
        self.event_generate("<<TreeviewSelect>>", when="tail")

    def focus(self, iid=None):
        return self._sel or ""

    def see(self, iid):
        p = self.nodes[iid]["parent"] if iid in self.nodes else ""
        while p:
            self.nodes[p]["open"] = True
            p = self.nodes[p]["parent"]
        self._flatten()
        i = self._index(iid)
        if i is not None:
            vis = self._visible()
            if i < self._first:
                self._first = i
            elif i >= self._first + vis:
                self._first = i - vis + 1
        self._schedule()

    def identify_row(self, y):
        self._flatten()
        i = self._first + int(y) // self.RH
        return self._rows[i][0] if y >= 0 and 0 <= i < len(self._rows) else ""

    def yview(self, *args):
        if not args:
            return
        if args[0] == "moveto":
            self._first = round(float(args[1]) * len(self._rows))
            return self.scroll(0)
        page = str(args[2]).startswith("page")
        self.scroll(int(args[1]) * (max(1, self._visible() - 1) if page else 1))

    # rows
    def _flatten(self):
        rows = []

        def walk(ids, depth):
            for iid in ids:
                rows.append((iid, depth))
                if self.nodes[iid]["open"]:
                    walk(self.nodes[iid]["kids"], depth + 1)
        walk(self.top_ids, 0)
        self._rows = rows

    def _index(self, iid):
        return next((i for i, (r, _) in enumerate(self._rows) if r == iid), None)

    def _visible(self):
        return max(1, self.winfo_height() // self.RH)

    def refit(self):
        """Row height from the font (again after a font or size change)."""
        self.RH = max(24, self.font.metrics("linespace") + 6)
        self._schedule()

    def scroll(self, rows):
        self._first = max(0, min(len(self._rows) - self._visible(), self._first + rows))
        self._schedule()
        return "break"

    def _focus(self, on):
        self._focused = on
        self._schedule()

    def _step(self, d):
        self._flatten()
        if not self._rows:
            return
        i = self._index(self._sel)
        i = max(0, min(len(self._rows) - 1, (0 if i is None else i) + d))
        self.selection_set(self._rows[i][0])
        self.see(self._rows[i][0])

    def _fold(self, open_):
        n = self.nodes.get(self._sel)
        if n is None:
            return
        if n["kids"] and n["open"] != open_:
            n["open"] = open_
            self._schedule()
        elif open_ and n["kids"]:
            self._step(1)
        elif not open_ and n["parent"]:
            self.selection_set(n["parent"])
            self.see(n["parent"])

    def _click(self, e):
        self.focus_set()
        iid = self.identify_row(e.y)
        if not iid:
            return
        depth = self._rows[self._index(iid)][1]
        n = self.nodes[iid]
        if n["kids"] and e.x < 6 + depth * self.INDENT + 14:    # on the fold arrow
            n["open"] = not n["open"]
            self._schedule()
        else:
            self.selection_set(iid)

    def _dclick(self, e):
        iid = self.identify_row(e.y)
        n = self.nodes.get(iid)
        if n and n["kids"]:
            depth = self._rows[self._index(iid)][1]
            if e.x >= 6 + depth * self.INDENT + 14:
                n["open"] = not n["open"]
                self._schedule()

    def _schedule(self):
        if self._job is None:
            self._job = self.after_idle(self._draw)

    def _render(self):
        self._schedule()

    @paletted
    def _draw(self):
        self._job = None
        tk.Canvas.delete(self, "t")     # (self.delete is the Treeview call)
        self._flatten()
        n, vis, w = len(self._rows), self._visible(), self.winfo_width()
        self._first = max(0, min(self._first, n - vis))
        for i in range(self._first, min(n, self._first + vis + 1)):
            iid, depth = self._rows[i]
            node = self.nodes[iid]
            y0 = (i - self._first) * self.RH
            mid = y0 + self.RH / 2
            sel = iid == self._sel
            back = (C["cur_bg" if self._focused else "cur_bg_idle"] if sel else
                    next((self._tag_bg[t] for t in node["tags"] if t in self._tag_bg), None))
            if back:
                self.create_rectangle(0, y0, w, y0 + self.RH, fill=back, width=0, tags="t")
            x = 6 + depth * self.INDENT
            if node["kids"]:
                pts = ((x + 2, mid - 2, x + 10, mid - 2, x + 6, mid + 3) if node["open"] else
                       (x + 4, mid - 4, x + 4, mid + 4, x + 9, mid))
                self.create_polygon(*pts, fill=C["hi"] if sel else self._ink("faint"),
                                    width=0, tags="t")
            fg = C["hi"] if sel else next(
                (self._tag_fg[t] for t in node["tags"] if t in self._tag_fg), C["fg"])
            self.create_text(x + 16, mid, anchor="w", text=node["text"], font=self.font,
                             fill=fg, tags="t")
        if self._yscroll:
            self._yscroll(self._first / n if n else 0, min(1.0, (self._first + vis) / n) if n else 1)


class SeekBar(Backed, tk.Canvas):
    SEG, GAP = 5, 2

    def __init__(self, master, on_seek):
        super().__init__(master, height=12, bg=C["bg"], highlightthickness=0, cursor="hand2")
        self.on_seek = on_seek
        self.fraction = 0.0
        self.dragging = False
        self._drawn = None
        self.bind("<Configure>", lambda e: self.redraw(True))
        self.bind("<Button-1>", self._press)
        self.bind("<B1-Motion>", self._drag)
        self.bind("<ButtonRelease-1>", self._release)
        self._bd_init()

    def _frac(self, x):
        return max(0.0, min(1.0, x / max(1, self.winfo_width())))

    def _press(self, e):
        self.dragging = True
        self.set(self._frac(e.x), force=True)

    def _drag(self, e):
        self.set(self._frac(e.x), force=True)

    def _release(self, e):
        self.dragging = False
        self.on_seek(self._frac(e.x))

    def set(self, frac, force=False):
        if self.dragging and not force:
            return
        self.fraction = frac
        self.redraw()

    @paletted
    def redraw(self, full=False):
        w, h = self.winfo_width(), self.winfo_height()
        step = self.SEG + self.GAP
        n = max(1, (w + self.GAP) // step)
        lit = round(n * self.fraction)
        if not full and self._drawn == (n, lit):
            return
        self._drawn = (n, lit)
        self.delete("seg")
        for i in range(n):
            x = i * step
            col = gradient(i / max(1, n - 1)) if i < lit else C["bar_bg"]
            self.create_rectangle(x, 2, x + self.SEG, h - 2, fill=col, width=0, tags="seg")


class TrackList(tk.Frame):
    """Colourful, keyboard-navigable track table drawn on a Canvas, so the window
    picture (Backdrop) shows behind the rows. Only the visible rows are drawn.

    Selection follows Windows Explorer on every platform: click selects one row,
    Ctrl+click toggles a row, Shift+click selects from the anchor to the row
    (Ctrl+Shift+click adds that range), Shift+arrows extend, Ctrl+arrows move the
    cursor only, Ctrl+Space toggles, Ctrl+A selects all. Pressing on an already
    selected row keeps the selection so the whole group can be dragged.
    """
    SHIFT, CTRL = 0x0001, 0x0004        # Tk event.state bits (same on Windows and X11)
    PADX = 8

    def __init__(self, master, on_activate, on_menu=None, on_drop=None, on_select=None):
        super().__init__(master, bg=C["bg"])
        self.on_activate = on_activate
        self.on_menu = on_menu      # (paths, x_root, y_root) on right-click
        self.on_drop = on_drop      # (paths, x_root, y_root, released) while dragging rows
        self.on_select = on_select  # () when the selection changes
        self.source_of = None       # path -> "local" | "youtube" | "downloaded"
        self.has_preset = None      # path -> True when the song has a saved preset (3.3)
        self._press = None          # (row, x_root, y_root) of a left-press, for dragging
        self._defer = None          # row to single-select on release (press inside a selection)
        self._drag = None           # floating label while dragging
        self.font = tkfont.Font(family=MONO, size=10)
        self.bold = tkfont.Font(family=MONO, size=10, weight="bold")
        self.cw = max(1, self.font.measure("0"))            # one character cell
        self.rh = self.font.metrics("linespace") + 6        # row height
        self.hh = self.font.metrics("linespace") + 14       # column header height
        self.rows, self.index, self.cursor, self.playing = [], {}, 0, None
        self.sel = set()            # selected paths
        self.anchor = 0             # where Shift ranges start
        self.empty_msg = ""
        self._chars = 100
        self._first = 0             # first row shown (the list scrolls by whole rows)
        self._focused = False
        self._job = None

        cv = self.text = self.canvas = BackCanvas(self, takefocus=1, cursor="arrow")
        self.sb = ttk.Scrollbar(self, orient="vertical", command=self.yview)
        cv.pack(side="left", fill="both", expand=True)
        self.sb.pack(side="right", fill="y")

        cv.bind("<Configure>", self._resized)
        cv.bind("<FocusIn>", lambda e: self._focus(True))
        cv.bind("<FocusOut>", lambda e: self._focus(False))
        cv.bind("<Button-1>", self._click)
        cv.bind("<Double-Button-1>", self._dclick)
        cv.bind("<B1-Motion>", self._motion)
        cv.bind("<ButtonRelease-1>", self._release)
        cv.bind("<Button-3>", self._rclick)
        cv.bind("<MouseWheel>", lambda e: self.scroll(-3 if e.delta > 0 else 3))
        cv.bind("<Button-4>", lambda e: self.scroll(-3))
        cv.bind("<Button-5>", lambda e: self.scroll(3))
        nav = ((("Up",), lambda: self.cursor - 1), (("Down",), lambda: self.cursor + 1),
               (("Prior",), lambda: self.cursor - self._page()),
               (("Next",), lambda: self.cursor + self._page()),
               (("Home",), lambda: 0), (("End",), lambda: len(self.rows) - 1))
        for keys, target in nav:
            for key in keys:
                seq = f"<{key}>" if len(key) > 1 else key
                cv.bind(seq, lambda e, f=target: (self.select(f(), "single"), "break")[1])
                if len(key) > 1:            # vim letters stay plain
                    cv.bind(f"<Shift-{key}>",
                            lambda e, f=target: (self.select(f(), "range"), "break")[1])
                    cv.bind(f"<Control-{key}>",
                            lambda e, f=target: (self.select(f(), "move"), "break")[1])
                    cv.bind(f"<Control-Shift-{key}>",
                            lambda e, f=target: (self.select(f(), "addrange"), "break")[1])
        cv.bind("<Control-space>", lambda e: (self.select(self.cursor, "toggle"), "break")[1])
        for seq in ("<Control-a>", "<Control-A>"):
            cv.bind(seq, lambda e: (self.select_all(), "break")[1])

    def _focus(self, on):
        self._focused = on
        self._schedule()

    def refit(self):
        """Row sizes from the font (again after a font change)."""
        self.cw = max(1, self.font.measure("0"))
        self.rh = self.font.metrics("linespace") + 6
        self.hh = self.font.metrics("linespace") + 14
        self._chars = max(40, (self.canvas.winfo_width() - 2 * self.PADX) // self.cw)
        self._schedule()

    # layout
    def _visible(self):
        """How many whole rows fit."""
        return max(1, (self.canvas.winfo_height() - self.hh) // self.rh)

    def _page(self):
        return max(1, self._visible() - 1)

    def _resized(self, e):
        self._chars = max(40, (e.width - 2 * self.PADX) // self.cw)
        self._schedule()

    def _cols(self):
        rest = self._chars - 33     # mark 2, num 4, gaps 5x2, source 10, time 7
        tw = max(10, int(rest * 0.42))
        aw = max(8, int(rest * 0.26))
        return tw, aw, max(8, rest - tw - aw)

    def _row(self, i):
        """One row as [(text, palette key, bold)], left to right."""
        t = self.rows[i]
        tw, aw, lw = self._cols()
        playing, cur = t["path"] == self.playing, i == self.cursor
        yt = is_stream(t["path"])
        src = self.source_of(t["path"]) if self.source_of else ("youtube" if yt else "local")
        look = {"youtube": ("yt_title", "pink", "red"),
                "downloaded": ("dl_title", "green", "green"),
                "muzakked": ("mz_title", "blue", "blue")}.get(src, ("fg", "cyan", "dim"))
        solid = THEME_STATE["solid_sel"] and not playing and (cur or t["path"] in self.sel)
        if solid:
            look = ("hi", "hi", "hi")           # whole row in the selected-text colour
        mark = "♪ " if playing else ("► " if cur else "  ")
        title = ("claude_hi", True) if playing else (("hi", True) if cur else (look[0], False))
        return [(mark, "claude" if playing else "green", False),
                (f'{t["track"]:>3} ' if t["track"] else "    ", "faint", False),
                ("● " if self.has_preset and self.has_preset(t["path"]) else "  ",
                 "hi" if solid else "yellow", False),
                (fit(t["title"], tw) + "  ", title[0], title[1]),
                (fit(t["track_artist"] or t["artist"], aw) + "  ", look[1], False),
                (fit("—" if yt else t["album"], lw) + "  ",
                 "hi" if solid else ("faint" if yt else "purple"), False),
                (fit(src, 10) + "  ", look[2], False),
                (f'{fmt_time(t["length"]) if t["length"] or not yt else "live":>7}',
                 "hi" if solid else "yellow", False)]

    def _schedule(self):
        if self._job is None:
            self._job = self.after_idle(self._draw)

    @paletted
    def _draw(self):
        self._job = None
        cv = self.canvas
        cv.delete("row")
        w = cv.winfo_width()
        tw, aw, lw = self._cols()
        head = ("  " + "   #" + "  " + fit("TITLE", tw) + "  " + fit("ARTIST", aw) + "  "
                + fit("ALBUM", lw) + "  " + fit("SOURCE", 10) + "  " + "   TIME")
        faint = cv._ink("faint")                # readable on a picture
        cv.create_text(self.PADX, self.hh // 2, anchor="w", text=head, font=self.font,
                       fill=faint, tags="row")
        n = len(self.rows)
        if not n:
            cv.create_text(self.PADX + 2 * self.cw, self.hh + self.rh, anchor="w",
                           text=self.empty_msg, font=self.font, fill=C["dim"], tags="row")
            self.sb.set(0, 1)
            return
        vis = self._visible()
        self._first = max(0, min(self._first, n - vis))
        idle = "" if self._focused else "_idle"
        for i in range(self._first, min(n, self._first + vis + 1)):
            y0 = self.hh + (i - self._first) * self.rh
            path = self.rows[i]["path"]
            back = (C["cur_bg" + idle] if i == self.cursor else
                    C["sel_bg" + idle] if path in self.sel else
                    C["play_bg"] if path == self.playing else None)
            if back:
                cv.create_rectangle(0, y0, w, y0 + self.rh, fill=back, width=0, tags="row")
            cell = 0
            for text, key, bold in self._row(i):
                shown = text.rstrip() if cell else text
                if shown.strip():
                    cv.create_text(self.PADX + cell * self.cw, y0 + self.rh // 2, anchor="w",
                                   text=shown, tags="row",
                                   fill=faint if key == "faint" else C[key],
                                   font=self.bold if bold else self.font)
                cell += sum(_cw(ch) for ch in text)
        self.sb.set(self._first / n, min(1.0, (self._first + vis) / n))

    def render(self):
        """Redraw everything and keep the cursor row in view."""
        self.see(self.cursor)
        self._schedule()

    def _redraw(self, i):
        self._schedule()

    # scrolling (whole rows)
    def see(self, i):
        vis = self._visible()
        if i < self._first:
            self._first = max(0, i)
        elif i >= self._first + vis:
            self._first = i - vis + 1
        self._schedule()

    def scroll(self, rows):
        self._first = max(0, min(len(self.rows) - self._visible(), self._first + rows))
        self._schedule()
        return "break"

    def yview(self, *args):
        """Scrollbar protocol."""
        if not args:
            return
        if args[0] == "moveto":
            self._first = round(float(args[1]) * len(self.rows))
            return self.scroll(0)
        step = int(args[1]) * (self._page() if str(args[2]).startswith("page") else 1)
        self.scroll(step)

    # data
    def set_rows(self, rows, keep=None):
        keep = keep or self.current_path()
        self.rows = rows
        self.index = {t["path"]: i for i, t in enumerate(rows)}
        self.cursor = self.index.get(keep, 0)
        self.sel = {p for p in self.sel if p in self.index}
        if not self.sel and rows:
            self.sel = {rows[self.cursor]["path"]}
        self.anchor = min(self.anchor, max(0, len(rows) - 1))
        self.render()
        if self.on_select:
            self.on_select()

    def current_path(self):
        return self.rows[self.cursor]["path"] if 0 <= self.cursor < len(self.rows) else None

    def selected_paths(self):
        """Selected paths in list order (at least the cursor row)."""
        out = [r["path"] for r in self.rows if r["path"] in self.sel]
        return out or ([self.current_path()] if self.current_path() else [])

    def set_playing(self, path):
        self.playing = path
        self._schedule()

    # selection
    def _span(self, a, b):
        return {self.rows[j]["path"] for j in range(min(a, b), max(a, b) + 1)}

    def select(self, i, mode="single"):
        """Move the cursor to row i. mode: single | toggle | range | addrange | move."""
        if not self.rows:
            return
        i = max(0, min(len(self.rows) - 1, i))
        path = self.rows[i]["path"]
        if mode == "single":
            new, self.anchor = {path}, i
        elif mode == "toggle":
            new, self.anchor = self.sel ^ {path}, i
        elif mode == "range":
            new = self._span(self.anchor, i)
        elif mode == "addrange":
            new = self.sel | self._span(self.anchor, i)
        else:                                   # "move": cursor only
            new = self.sel
        self.cursor = i
        changed, self.sel = self.sel ^ new, new
        self.see(i)
        if changed and self.on_select:
            self.on_select()

    def select_all(self):
        if self.rows:
            self.sel = {r["path"] for r in self.rows}
            self.render()
            if self.on_select:
                self.on_select()

    def collapse(self):
        """Back to a single selection (the cursor row). True if anything changed."""
        if len(self.sel) > 1:
            self.select(self.cursor, "single")
            return True
        return False

    def goto(self, i):
        self.select(i, "single")

    def move(self, d):
        self.select(self.cursor + d, "single")

    def select_path(self, path):
        if path in self.index:
            self.goto(self.index[path])
            return True
        return False

    # mouse
    def _hit(self, e):
        """Row under the pointer (-1 on the column header, >= len(rows) below the last)."""
        if e.y < self.hh:
            return -1
        return self._first + (e.y - self.hh) // self.rh

    def _click(self, e):
        self.text.focus_set()
        i = self._hit(e)
        self._press = self._defer = None
        if not 0 <= i < len(self.rows):
            return "break"
        shift, ctrl = e.state & self.SHIFT, e.state & self.CTRL
        path = self.rows[i]["path"]
        if shift and ctrl:
            self.select(i, "addrange")
        elif shift:
            self.select(i, "range")
        elif ctrl:
            self.select(i, "toggle")
        elif path in self.sel and len(self.sel) > 1:
            self.select(i, "move")              # keep the group: it may be dragged
            self.anchor, self._defer = i, i
        else:
            self.select(i, "single")
        if path in self.sel:
            self._press = (i, e.x_root, e.y_root)
        return "break"

    def _dragged(self):
        """Paths a drag carries: the selection, in list order."""
        return self.selected_paths()

    # drag rows (onto a playlist in the side tree)
    @paletted
    def _motion(self, e):
        if not self._press or not 0 <= self._press[0] < len(self.rows):
            return "break"
        paths = self._dragged()
        if not self._drag:
            if abs(e.x_root - self._press[1]) + abs(e.y_root - self._press[2]) < 8:
                return "break"
            self._defer = None
            label = ("♪ " + self.rows[self._press[0]]["title"] if len(paths) == 1
                     else f"♪ {len(paths)} songs")
            self._drag = tk.Label(self.winfo_toplevel(), text=label, font=(MONO, 10),
                                  bg=C["cur_bg"], fg=C["hi"], padx=8, pady=3)
            self.text.configure(cursor="hand2")
        top = self.winfo_toplevel()             # the label floats inside the window
        self._drag.place(x=e.x_root - top.winfo_rootx() + 14, y=e.y_root - top.winfo_rooty() + 10)
        self._drag.lift()
        if self.on_drop:
            self.on_drop(paths, e.x_root, e.y_root, False)
        return "break"

    def _release(self, e):
        if self._drag:
            self._drag.destroy()
            self._drag = None
            self.text.configure(cursor="arrow")
            if self.on_drop:
                self.on_drop(self._dragged(), e.x_root, e.y_root, True)
        elif self._defer is not None and self._defer < len(self.rows):
            self.select(self._defer, "single")   # a plain click inside a selection
        self._press = self._defer = None

    def _rclick(self, e):
        self.text.focus_set()
        i = self._hit(e)
        if 0 <= i < len(self.rows):
            if self.rows[i]["path"] in self.sel:
                self.select(i, "move")          # act on the whole selection
            else:
                self.select(i, "single")
            if self.on_menu:
                self.on_menu(self.selected_paths(), e.x_root, e.y_root)
        return "break"

    def _dclick(self, e):
        if e.state & (self.SHIFT | self.CTRL):
            return "break"
        self._click(e)
        self._defer = None
        if 0 <= self._hit(e) < len(self.rows):
            self.select(self._hit(e), "single")
            self.on_activate()
        return "break"


# --------------------------------------------------------------------------- #
# Muzakk Editor - a multi-track timeline editor (split, move, layer, effects)
#
# Songs are decoded whole into float32 (n, 2) arrays held by Src objects that are
# never modified; Clips are windows onto them placed on tracks, so splitting and
# moving are cheap and undo just snapshots the clip lists. Effects make a new Src.
# Export mixes the timeline into a NEW file (FLAC or MP3 320 via ffmpeg, tagged
# MUZAKKED=1), which the library shows as the blue "muzakked" source.
# --------------------------------------------------------------------------- #


def fmt_ms(sec):
    m, s = divmod(max(0.0, sec), 60)
    return f"{int(m)}:{s:06.3f}"


def decode_audio(path):
    """A whole audio file -> (float32 array (n, 2), sample rate)."""
    # read the bytes ourselves: miniaudio's decode_file fails on Windows paths with
    # non-ASCII characters (e.g. "Ojos Así.mp3"), decoding from memory does not
    with open(path, "rb") as f:
        d = ma.decode(f.read(), output_format=ma.SampleFormat.FLOAT32, nchannels=2)
    return np.frombuffer(d.samples, dtype="float32").reshape(-1, 2).copy(), d.sample_rate


def decode_url(url, headers, sr=48000):
    """A whole stream (via ffmpeg) -> (float32 array (n, 2), sample rate)."""
    ff = find_tool("ffmpeg")
    if not ff:
        raise RuntimeError("ffmpeg not found")
    cmd = [ff, "-nostdin", "-hide_banner", "-loglevel", "error"]
    if headers:
        cmd += ["-headers", "".join(f"{k}: {v}\r\n" for k, v in headers.items())]
    cmd += ["-i", url, "-vn", "-f", "f32le", "-ac", "2", "-ar", str(sr), "pipe:1"]
    r = subprocess.run(cmd, capture_output=True, creationflags=NO_WINDOW, timeout=900)
    if r.returncode or not r.stdout:
        raise RuntimeError(r.stderr.decode("utf-8", "replace").strip()[-200:] or "no audio")
    return np.frombuffer(r.stdout[:len(r.stdout) // 8 * 8], dtype="float32").reshape(-1, 2).copy(), sr


EXPORT_FORMATS = [("mp3", 320, "MP3 320 kbps", "best MP3 quality"),
                  ("mp3", 256, "MP3 256 kbps", ""),
                  ("mp3", 192, "MP3 192 kbps", ""),
                  ("mp3", 128, "MP3 128 kbps", "smallest file"),
                  ("flac", 0, "FLAC", "lossless, compressed"),
                  ("wav", 0, "WAV", "lossless, uncompressed")]


def encode_audio(data, sr, path, fmt, tags, depth=16, bitrate=320):
    """Write data as FLAC, WAV or MP3 through ffmpeg. Never overwrites (-n)."""
    ff = find_tool("ffmpeg")
    if not ff:
        raise RuntimeError("ffmpeg not found")
    cmd = [ff, "-nostdin", "-hide_banner", "-loglevel", "error", "-n",
           "-f", "f32le", "-ar", str(sr), "-ac", "2", "-i", "pipe:0"]
    if fmt == "mp3":
        cmd += ["-c:a", "libmp3lame", "-b:a", f"{bitrate}k", "-id3v2_version", "3"]
        if sr > 48000:
            cmd += ["-ar", "48000"]
    elif fmt == "wav":
        cmd += ["-c:a", "pcm_s24le" if depth == 24 else "pcm_s16le"]
    else:
        cmd += ["-c:a", "flac"] + (["-sample_fmt", "s32", "-bits_per_raw_sample", "24"]
                                   if depth == 24 else ["-sample_fmt", "s16"])
    for k, v in tags.items():
        if v:
            cmd += ["-metadata", f"{k}={v}"]
    pcm = np.clip(data, -1.0, 1.0).astype("float32").tobytes()
    r = subprocess.run(cmd + [str(path)], input=pcm, capture_output=True, creationflags=NO_WINDOW)
    if r.returncode:
        raise RuntimeError(r.stderr.decode("utf-8", "replace").strip()[-200:] or "ffmpeg failed")
    if fmt == "wav":                    # ffmpeg writes no ID3 into WAV: add the tags here
        try:
            names = {"album_artist": "albumartist", "MUZAKKED": "muzakked"}
            write_tags(mutagen.File(path), {names.get(k, k): v for k, v in tags.items()})
        except Exception:
            pass


def resample(data, ratio):
    """Linear-interpolation resample of (n, 2) audio; ratio = new rate / old rate."""
    n = max(1, int(round(len(data) * ratio)))
    pos = np.arange(n) / ratio
    i0 = np.minimum(pos.astype(np.int64), len(data) - 1)
    i1 = np.minimum(i0 + 1, len(data) - 1)
    t = (pos - i0)[:, None].astype("float32")
    return (data[i0] * (1 - t) + data[i1] * t).astype("float32")


def _in_poly(x, y, pts):
    inside, j = False, len(pts) - 1
    for i in range(len(pts)):
        xi, yi = pts[i]
        xj, yj = pts[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi + 1e-12) + xi:
            inside = not inside
        j = i
    return inside


ICON_SHAPES = {
    "play": lambda x, y: 0.26 <= x <= 0.84 and abs(y - 0.5) <= 0.34 * (0.84 - x) / 0.58,
    "pause": lambda x, y: 0.18 <= y <= 0.82 and (0.24 <= x <= 0.42 or 0.58 <= x <= 0.76),
    "stop": lambda x, y: 0.22 <= x <= 0.78 and 0.22 <= y <= 0.78,
    "select": lambda x, y: ((0.45 <= x <= 0.55 and 0.14 <= y <= 0.86) or
                            (0.3 <= x <= 0.7 and (0.1 <= y <= 0.2 or 0.8 <= y <= 0.9))),
    "move": lambda x, y: _in_poly(x, y, [(0.24, 0.08), (0.24, 0.82), (0.42, 0.65), (0.55, 0.93),
                                         (0.67, 0.88), (0.54, 0.6), (0.78, 0.6)]),
    "split": lambda x, y: ((0.28 <= x <= 0.74 and 0.1 <= y <= 0.56
                            and not (0.45 <= x <= 0.57 and 0.22 <= y <= 0.44))
                           or (0.47 <= x <= 0.55 and 0.56 <= y <= 0.96)),
    "plus": lambda x, y: (0.44 <= x <= 0.56 and 0.18 <= y <= 0.82) or
                         (0.44 <= y <= 0.56 and 0.18 <= x <= 0.82),
    "next": lambda x, y: ((0.16 <= x <= 0.66 and abs(y - 0.5) <= 0.34 * (0.66 - x) / 0.5)
                          or (0.7 <= x <= 0.84 and 0.16 <= y <= 0.84)),
    "prev": lambda x, y: ((0.34 <= x <= 0.84 and abs(y - 0.5) <= 0.34 * (x - 0.34) / 0.5)
                          or (0.16 <= x <= 0.3 and 0.16 <= y <= 0.84)),
}


def make_icon(kind, color, bg, size=16):
    """A small anti-aliased PhotoImage icon drawn from ICON_SHAPES."""
    img = tk.PhotoImage(width=size, height=size)
    f, ss = ICON_SHAPES[kind], 3
    rows = []
    for py in range(size):
        row = []
        for px in range(size):
            cov = sum(f((px + (i + 0.5) / ss) / size, (py + (j + 0.5) / ss) / size)
                      for i in range(ss) for j in range(ss)) / (ss * ss)
            row.append(_blend(bg, color, cov))
        rows.append("{" + " ".join(row) + "}")
    img.put(" ".join(rows))
    return img


_RAZOR = None


def razor_cursor():
    """A splice/razor mouse cursor (a blade over a cut line), built once as a .cur file
    on Windows or an XBM pair elsewhere. Falls back to a crosshair."""
    global _RAZOR
    if _RAZOR is not None:
        return _RAZOR
    import struct
    import tempfile
    size, hx, hy = 32, 15, 16
    grid = [[0] * size for _ in range(size)]
    for y in range(size):
        grid[y][hx] = 1                                    # the cut line
    for y in range(2, 13):
        for x in range(18, 29):
            if not (21 <= x <= 25 and 5 <= y <= 9):        # blade with its slot
                grid[y][x] = 1
    for y in range(size):                                  # dark outline
        for x in range(size):
            if grid[y][x] == 0 and any(0 <= y + dy < size and 0 <= x + dx < size and
                                       grid[y + dy][x + dx] == 1
                                       for dy in (-1, 0, 1) for dx in (-1, 0, 1)):
                grid[y][x] = 2
    d = Path(tempfile.gettempdir()) / "muzakk-cursors"
    try:
        d.mkdir(exist_ok=True)
        if sys.platform == "win32":
            xor, andm = bytearray(), bytearray()
            for y in reversed(range(size)):
                bits = 0
                for x in range(size):
                    xor += {0: b"\0\0\0\0", 1: b"\xff\xff\xff\xff", 2: b"\x20\x20\x20\xff"}[grid[y][x]]
                    if grid[y][x] == 0:
                        bits |= 1 << (31 - x)
                andm += bits.to_bytes(4, "big")
            bih = struct.pack("<IiiHHIIiiII", 40, size, size * 2, 1, 32, 0, len(xor) + len(andm),
                              0, 0, 0, 0)
            img = bih + bytes(xor) + bytes(andm)
            f = d / "razor.cur"
            f.write_bytes(struct.pack("<HHH", 0, 2, 1) +
                          struct.pack("<BBBBHHII", size, size, 0, 0, hx, hy, len(img), 22) + img)
            _RAZOR = ("@" + str(f).replace("\\", "/"),)
        else:
            def xbm(name, test):
                data = []
                for y in range(size):
                    for xb in range(0, size, 8):
                        data.append(sum(1 << k for k in range(8) if test(grid[y][xb + k])))
                body = ", ".join(f"0x{v:02x}" for v in data)
                p = d / f"{name}.xbm"
                p.write_text(f"#define {name}_width {size}\n#define {name}_height {size}\n"
                             f"#define {name}_x_hot {hx}\n#define {name}_y_hot {hy}\n"
                             f"static unsigned char {name}_bits[] = {{ {body} }};\n")
                return str(p)
            _RAZOR = ("@" + xbm("razor", lambda v: v == 1), xbm("razor_mask", lambda v: v != 0),
                      "white", "black")
    except Exception:
        _RAZOR = "crosshair"
    return _RAZOR


class Src:
    """Audio shared by clips (never modified), with a mono mix and a peak cache
    so long songs draw quickly when zoomed out."""
    PEAK = 256

    def __init__(self, data):
        self.data = np.ascontiguousarray(data, dtype="float32")
        self.mono = self.data.mean(axis=1)
        n = len(self.mono)
        full = n // self.PEAK * self.PEAK
        mx = self.mono[:full].reshape(-1, self.PEAK).max(axis=1) if full else np.zeros(0, "float32")
        mn = self.mono[:full].reshape(-1, self.PEAK).min(axis=1) if full else np.zeros(0, "float32")
        if n > full:
            mx = np.append(mx, self.mono[full:].max())
            mn = np.append(mn, self.mono[full:].min())
        self.pmax, self.pmin = mx, mn


class Clip:
    """A segment on the timeline: src[start:start+length] placed at sample `pos`."""

    def __init__(self, src, start, length, pos, name, color, meta):
        self.src, self.start, self.length, self.pos = src, start, length, pos
        self.name, self.color, self.meta = name, color, meta

    @property
    def end(self):
        return self.pos + self.length

    def copy(self):
        return Clip(self.src, self.start, self.length, self.pos, self.name, self.color, self.meta)


class Overlay:
    """A small themed dialog drawn inside the player window (never a separate
    window). Fill .inner, call buttons(), set keys, then run() waits until close()."""

    def __init__(self, app, title, note=None, wrap=560):
        self.app, self.done = app, tk.IntVar(app, 0)
        self.outer = tk.Frame(app, bg=C["claude"])
        self.box = tk.Frame(self.outer, bg=C["panel"], padx=20, pady=16)
        self.box.pack(padx=1, pady=1, fill="both", expand=True)
        heading(self.box, "✻ " + title, "panel", size=12, sym=True).pack(anchor="w")
        if note:
            tk.Label(self.box, text=note, font=(MONO, 10), fg=C["fg"], bg=C["panel"],
                     justify="left", wraplength=wrap).pack(anchor="w", pady=(6, 2))
        self.inner = tk.Frame(self.box, bg=C["panel"])
        self.inner.pack(fill="both", expand=True, pady=(8, 0))
        self.keys = {"<Escape>": self.close}

    def buttons(self, specs):
        """specs: [(text, command, palette key)], right-aligned."""
        row = tk.Frame(self.box, bg=C["panel"])
        row.pack(anchor="e", pady=(14, 0))
        for text, cmd, key in specs:
            self.app.flat_button(row, text, cmd, key).pack(side="left", padx=(8, 0))
        return row

    def run(self, focus=None):
        app, o = self.app, self.outer
        app._host()
        app._close_theme_menu()
        before = app.focus_get()
        o.place(relx=0.5, rely=0.45, anchor="center")
        o.lift()
        tag = "Overlay%d" % id(self)
        for seq, fn in self.keys.items():
            app.bind_class(tag, seq, lambda e, fn=fn: (fn(), "break")[1])
        tag_tree(o, tag)
        prev = app.grab_current()
        app._modals.append(self)
        app.update_idletasks()
        try:
            o.grab_set()
        except tk.TclError:
            pass
        (focus or o).focus_set()
        app.wait_variable(self.done)
        if self in app._modals:
            app._modals.remove(self)
        try:
            o.grab_release()
            o.destroy()
        except tk.TclError:
            pass
        for seq in self.keys:
            app.unbind_class(tag, seq)
        try:
            if prev is not None and prev.winfo_exists():
                prev.grab_set()
            if before is not None and before.winfo_exists():
                before.focus_set()
        except (tk.TclError, KeyError):
            pass

    def close(self):
        self.done.set(1)


class Editor:
    """Muzakk Editor: a multi-track timeline (like Premiere/Audacity). Songs become
    segments on tracks; the Split tool cuts them, the Move tool drags them along the
    timeline or onto other tracks (layers). Export mixes the timeline into a new song
    that joins the player's library."""
    HEAD_W, RULER_H, TRACK_H = 120, 30, 96
    COLORS = ["claude", "blue", "purple", "pink", "cyan", "green", "yellow"]
    UNDO_STEPS = 60

    def __init__(self, app):
        self.app = app
        self.tracks = [{"clips": [], "muted": False}]
        self.sr = 44100
        self.start, self.spp, self.vy = 0, 2000.0, 0
        self.playhead = 0
        self.tool = "select"
        self.sel = []
        self.region = None              # Select tool: (start, end, lanes) time range
        self.undo_stack, self.redo_stack = [], []
        self.dirty = False
        self.stream, self.pp, self.play_from, self.play_end = None, 0, 0, None
        self._drag = None
        self._hover = None
        self._ncolor = 0
        self._msg = None
        self._pending = None
        # a page of the player window (Muzak.show_page), not a window of its own
        w = self.win = tk.Frame(app, bg=C["bg"])
        w._solid = True
        self._icons = {}
        self._icon_btns = []
        self._build()
        self._keys()
        tag_tree(w, "MuzakkEditor")
        self.set_tool("select")
        self.win.after(50, self.redraw)

    # ---- layout -------------------------------------------------------- #
    def _icon(self, kind, color):
        key = (kind, color)
        if key not in self._icons:
            self._icons[key] = make_icon(kind, color, C["btn"])
        return self._icons[key]

    def _button(self, parent, text, cmd, icon=None, fg=None, side="left"):
        """fg is a palette key (so the button follows theme changes)."""
        b = tk.Button(parent, text=text, command=cmd, font=(MONO, 9, "bold"),
                      fg=C[fg or "fg"], bg=C["btn"], activebackground=C["cur_bg"],
                      activeforeground=C["hi"], relief="flat", bd=0, highlightthickness=1,
                      highlightbackground=C["line"], highlightcolor=C["line"], padx=10, pady=5,
                      cursor="hand2", takefocus=0)
        if icon:
            b.configure(image=self._icon(icon, C[fg or "fg"]), compound="left")
            self._icon_btns.append((b, icon, fg or "fg"))
        b.bind("<Enter>", lambda e: b.configure(bg=C["btn_hover"]) if b.cget("bg") == C["btn"] else None)
        b.bind("<Leave>", lambda e: b.configure(bg=C["btn"]) if b.cget("bg") == C["btn_hover"] else None)
        b.pack(side=side, padx=(0, 5) if side == "left" else (5, 0))
        return b

    def _gap(self, parent):
        tk.Frame(parent, width=1, height=26, bg=C["line"]).pack(side="left", padx=(5, 10))

    def _build(self):
        w = self.win
        self.app.page_bar(w, "✻ Muzakk Editor", self.back)
        self.header = RichLine(w, size=11)
        self.header.configure(pady=8)
        self.header.pack(side="top", fill="x")
        tk.Frame(w, height=1, bg=C["line"]).pack(side="top", fill="x")

        bar1 = tk.Frame(w, bg=C["bg"], padx=10, pady=8)
        bar1.pack(side="top", fill="x")
        self._button(bar1, "Play", self.play, "play", "green")
        self._button(bar1, "Pause", self.pause, "pause", "yellow")
        self._button(bar1, "Stop", self.stop, "stop", "red")
        self.clock = tk.Label(bar1, text="0:00.000", font=(MONO, 15, "bold"), fg=C["yellow"],
                              bg=C["bg"], width=10, anchor="w")
        self.clock.pack(side="left", padx=(8, 2))
        self.clock_total = tk.Label(bar1, text="/ 0:00.000", font=(MONO, 10), fg=C["dim"],
                                    bg=C["bg"])
        self.clock_total.pack(side="left", padx=(0, 6))
        self._gap(bar1)
        self.tool_btns = {
            "select": self._button(bar1, "Select  S", lambda: self.set_tool("select"), "select"),
            "move": self._button(bar1, "Move  V", lambda: self.set_tool("move"), "move"),
            "split": self._button(bar1, "Split  C", lambda: self.set_tool("split"), "split"),
        }
        self._gap(bar1)
        self._button(bar1, "Undo", self.undo)
        self._button(bar1, "Redo", self.redo)

        bar2 = tk.Frame(w, bg=C["bg"], padx=10)
        bar2.pack(side="top", fill="x", pady=(0, 8))
        self._button(bar2, "Track", self.add_track, "plus")
        self._button(bar2, "Open file…", self.open_dialog)
        self._button(bar2, "New", self.new_project)
        self._gap(bar2)
        self._button(bar2, "Zoom −", lambda: self.zoom(1.6))
        self._button(bar2, "Zoom +", lambda: self.zoom(1 / 1.6))
        self._button(bar2, "Fit", self.fit)
        self._button(bar2, "Export…", self.export, fg="blue", side="right")

        bar3 = tk.Frame(w, bg=C["bg"], padx=10)
        bar3.pack(side="top", fill="x", pady=(0, 8))
        heading(bar3, "EFFECTS", "bg", size=8).pack(side="left", padx=(0, 8))
        for text, cmd in (("Amplify…", self.fx_amplify), ("Normalize", self.fx_normalize),
                          ("Fade in", self.fx_fade_in), ("Fade out", self.fx_fade_out),
                          ("Echo…", self.fx_echo), ("Reverb…", self.fx_reverb),
                          ("Speed…", self.fx_speed), ("Reverse", self.fx_reverse)):
            self._button(bar3, text, cmd, fg="purple")
        self._button(bar3, "Smart Extend…", self.smart_extend, fg="yellow", side="right")
        heading(bar3, "EXPERIMENTAL", "bg", size=8).pack(side="right", padx=(12, 2))
        tk.Label(bar3, text="apply to the selected segments", font=(MONO, 8), fg=C["dim"],
                 bg=C["bg"]).pack(side="left", padx=(6, 0))
        tk.Frame(w, height=1, bg=C["line"]).pack(side="top", fill="x")

        self.status = RichLine(w, size=10)
        self.status.configure(pady=6)
        self.status.pack(side="bottom", fill="x")
        tk.Frame(w, height=1, bg=C["line"]).pack(side="bottom", fill="x")

        body = tk.Frame(w, bg=C["bg"])
        body.pack(side="top", fill="both", expand=True)
        body.rowconfigure(0, weight=1)
        body.columnconfigure(0, weight=1)
        self.canvas = tk.Canvas(body, bg=C["bg"], highlightthickness=0, takefocus=1)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.vscroll = ttk.Scrollbar(body, orient="vertical", command=self._yview)
        self.vscroll.grid(row=0, column=1, sticky="ns")
        self.hscroll = ttk.Scrollbar(body, orient="horizontal", command=self._xview)
        self.hscroll.grid(row=1, column=0, sticky="ew")
        c = self.canvas
        c.bind("<Configure>", lambda e: self._schedule())
        c.bind("<Button-1>", lambda e: (c.focus_set(), self._press(e))[1])
        c.bind("<B1-Motion>", self._motion)
        c.bind("<ButtonRelease-1>", self._release)
        c.bind("<Motion>", self._hover_move)
        c.bind("<Leave>", lambda e: self._hover_move(None))
        c.bind("<Button-3>", self._rclick)
        c.bind("<MouseWheel>", self._wheel)
        c.bind("<Button-4>", lambda e: self._wheel(e, 120))
        c.bind("<Button-5>", lambda e: self._wheel(e, -120))

    def _keys(self):
        def b(seq, fn):             # a bindtag on every widget of the page (tag_tree)
            self.win.bind_class("MuzakkEditor", seq, lambda e: (fn(), "break")[1])
        b("<space>", lambda: self.pause() if self.stream is not None else self.play())
        b("<Escape>", lambda: self.stop() if self.stream is not None else self._clear_selection())
        for k, tool in (("s", "select"), ("S", "select"), ("v", "move"), ("V", "move"),
                        ("c", "split"), ("C", "split")):
            b(k, lambda tool=tool: self.set_tool(tool))
        b("<Delete>", self.delete_selected)
        b("<BackSpace>", self.delete_selected)
        b("<Shift-Delete>", lambda: self.delete_selected(ripple=True))
        b("<Control-z>", self.undo)
        b("<Control-y>", self.redo)
        b("<Control-Z>", self.redo)
        b("<Control-Shift-Z>", self.redo)
        b("<Control-a>", lambda: self._select([c for t in self.tracks for c in t["clips"]]))
        b("<Control-s>", self.export)
        b("<Control-S>", self.export)
        b("<Home>", lambda: self._set_playhead(0, follow=True))
        b("<End>", lambda: self._set_playhead(self.project_end(), follow=True))
        for s in ("<plus>", "<equal>", "<KP_Add>"):
            b(s, lambda: self.zoom(1 / 1.6))
        for s in ("<minus>", "<KP_Subtract>"):
            b(s, lambda: self.zoom(1.6))

    def show(self):
        self.app.show_page("editor")
        self.canvas.focus_set()
        self._schedule()

    def back(self):
        """Go Back to Muzakk Player: the timeline stays as it is for next time."""
        if self.stream is not None:
            self.stop()
        self.app.show_page("player")

    def msg(self, text, tag="dim"):
        self._msg = (text, tag)
        self._update_status()

    def apply_theme(self):
        """The palette changed (widgets were already recoloured): redraw icons + canvas."""
        self._icons.clear()
        for b, kind, key in self._icon_btns:
            b.configure(image=self._icon(kind, C[key]))
        self.set_tool(self.tool)

    # ---- tools / model helpers ---------------------------------------- #
    def set_tool(self, tool):
        self.tool = tool
        for name, btn in self.tool_btns.items():
            on = name == tool
            btn.configure(bg=C["cur_bg"] if on else C["btn"],
                          highlightbackground=C["claude"] if on else C["line"],
                          fg=C["hi"] if on else C["fg"])
        self._hover = None
        self._update_cursor(None)
        self.redraw()

    def all_clips(self):
        return [c for t in self.tracks for c in t["clips"]]

    def project_end(self):
        return max((c.end for c in self.all_clips()), default=0)

    def track_of(self, clip):
        for i, t in enumerate(self.tracks):
            if any(c is clip for c in t["clips"]):
                return i
        return None

    def _w(self):
        return max(100, self.canvas.winfo_width() - self.HEAD_W)

    def x_of(self, s):
        return self.HEAD_W + (s - self.start) / self.spp

    def sample_at(self, x):
        return max(0, int(self.start + (x - self.HEAD_W) * self.spp))

    def lane_at(self, y):
        return int((y - self.RULER_H + self.vy) // self.TRACK_H)

    def lane_y(self, i):
        return self.RULER_H + i * self.TRACK_H - self.vy

    def clip_at(self, lane, x):
        if not 0 <= lane < len(self.tracks):
            return None
        s = self.sample_at(x)
        for c in reversed(self.tracks[lane]["clips"]):
            if c.pos <= s < c.end:
                return c
        return None

    def _select(self, clips):
        self.sel = list(clips)
        self.redraw()

    def _clear_selection(self):
        self.sel, self.region = [], None
        self.redraw()

    def _is_sel(self, clip):
        return any(c is clip for c in self.sel)

    # ---- undo ---------------------------------------------------------- #
    def _snapshot(self):
        return [([c.copy() for c in t["clips"]], t["muted"]) for t in self.tracks]

    def _restore(self, snap):
        self.tracks = [{"clips": clips, "muted": muted} for clips, muted in snap]
        self.sel = []

    def _push_undo(self):
        self.undo_stack.append(self._snapshot())
        del self.undo_stack[:-self.UNDO_STEPS]
        self.redo_stack.clear()
        self.dirty = True

    def undo(self):
        if self.undo_stack:
            self.redo_stack.append(self._snapshot())
            self._restore(self.undo_stack.pop())
            self.dirty = True
            self.redraw()
            self.msg("undone")

    def redo(self):
        if self.redo_stack:
            self.undo_stack.append(self._snapshot())
            self._restore(self.redo_stack.pop())
            self.dirty = True
            self.redraw()
            self.msg("redone")

    # ---- adding songs ---------------------------------------------------- #
    def open_paths(self, paths, lane=None, pos=None):
        """Decode songs in the background, then place them one after another on a
        track (at `pos`, or after the last segment of that track)."""
        items = []
        for p in paths:
            meta = self.app.meta(p) or (read_track(p) if os.path.exists(p) else None)
            if not meta:
                continue
            src = p
            if is_stream(p):
                src = self.app._local_for(p)
                if not src and not DOWNLOADS:
                    self.app.err(f'Download "{meta["title"]}" first to edit it.')
                    continue
            items.append((p, meta, src))
        if not items:
            return
        self.msg(f"loading {len(items)} song{'s' if len(items) > 1 else ''}…", "yellow")

        def work():
            out = []
            for p, meta, src in items:
                try:
                    if src:
                        out.append((meta, decode_audio(src), None))
                    else:
                        url, headers = self.app.youtube.resolve(self.app.yt[p])
                        out.append((meta, decode_url(url, headers), None))
                except Exception as e:
                    out.append((meta, None, e))
            return out

        def done(res, e):
            if not self.win.winfo_exists():
                return
            if e:
                return self.msg(f"could not open: {e}", "red")
            ok = [(m, d) for m, d, err in res if d is not None]
            for m, d, err in res:
                if err:
                    self.app.err(f"Editor could not open {m['title']}: {err}")
            if ok:
                self.add_songs(ok, lane, pos)
        self.app.bg(work, done)

    def add_songs(self, decoded, lane=None, pos=None):
        first = not self.all_clips()
        self._push_undo()
        if first:
            self.sr = decoded[0][1][1]
        lane = 0 if lane is None else max(0, lane)
        while lane >= len(self.tracks):
            self.tracks.append({"clips": [], "muted": False})
        clips = self.tracks[lane]["clips"]
        p = pos if pos is not None else max((c.end for c in clips), default=0)
        new = []
        for meta, (data, sr) in decoded:
            if sr != self.sr:
                data = resample(data, self.sr / sr)
            color = self.COLORS[self._ncolor % len(self.COLORS)]
            self._ncolor += 1
            clip = Clip(Src(data), 0, len(data), int(p), meta["title"], color, meta)
            clips.append(clip)
            new.append(clip)
            p += len(data)
        clips.sort(key=lambda c: c.pos)
        self.sel = new
        if first:
            self.fit(redraw=False)
        self.redraw()
        self.msg(f"added {len(new)} song{'s' if len(new) > 1 else ''} to track A{lane + 1}", "green")

    def open_dialog(self, lane=None, pos=None):
        fs = self.app.pick_path("files", "Add songs to the timeline", self.app.last_dir,
                                [("Audio", "*.mp3 *.flac *.wav"), ("All", "*")])
        if fs:
            self.open_paths([os.path.normpath(f) for f in fs], lane, pos)

    def drop_hover(self, x_root, y_root, active=True):
        """The player is dragging songs over the editor: show where they would land."""
        c = self.canvas
        c.delete("ghost")
        if not active:
            return
        x, y = x_root - c.winfo_rootx(), y_root - c.winfo_rooty()
        if x < self.HEAD_W or y < self.RULER_H:
            return
        lane = min(self.lane_at(y), len(self.tracks))
        y0 = self.lane_y(lane)
        xs = self.x_of(self._snap(self.sample_at(x), []))
        c.create_rectangle(self.HEAD_W, y0, c.winfo_width(), y0 + self.TRACK_H,
                           outline=C["blue"], width=2, tags="ghost")
        c.create_line(xs, y0, xs, y0 + self.TRACK_H, fill=C["blue"], width=2, tags="ghost")

    def drop_paths(self, paths, x_root, y_root):
        c = self.canvas
        c.delete("ghost")
        x, y = x_root - c.winfo_rootx(), y_root - c.winfo_rooty()
        if x >= self.HEAD_W and y >= self.RULER_H and 0 <= x <= c.winfo_width() \
                and y <= c.winfo_height():
            lane = min(self.lane_at(y), len(self.tracks))
            self.open_paths(paths, lane, self._snap(self.sample_at(x), []))
        else:
            self.open_paths(paths)

    def add_track(self):
        self._push_undo()
        self.tracks.append({"clips": [], "muted": False})
        self.redraw()

    def new_project(self):
        if self.dirty and self.all_clips() and not self.app.ask_yes_no(
                "New timeline", "Discard the current timeline? (Unexported edits are lost.)",
                yes="Discard"):
            return
        self.stop()
        self.tracks = [{"clips": [], "muted": False}]
        self.sel, self.undo_stack, self.redo_stack = [], [], []
        self.dirty, self.playhead, self.start, self._ncolor = False, 0, 0, 0
        self.redraw()

    # ---- view ---------------------------------------------------------- #
    def fit(self, redraw=True):
        end = max(self.project_end(), 10 * self.sr)
        self.start, self.spp = 0, max(1.0, end * 1.03 / self._w())
        if redraw:
            self.redraw()

    def zoom(self, factor, at_x=None):
        x = (self.x_of(self.playhead) if at_x is None else at_x)
        if not self.HEAD_W <= x <= self.HEAD_W + self._w():
            x = self.HEAD_W + self._w() / 2
        anchor = self.start + (x - self.HEAD_W) * self.spp
        limit = max(self.project_end(), 60 * self.sr) * 1.5 / self._w()
        self.spp = max(1.0, min(limit, self.spp * factor))
        self.start = int(max(0, anchor - (x - self.HEAD_W) * self.spp))
        self.redraw()

    def _content_end(self):
        return max(self.project_end() * 1.2, self.start + self._w() * self.spp, 60 * self.sr)

    def _xview(self, *args):
        total, span = self._content_end(), self._w() * self.spp
        if args[0] == "moveto":
            self.start = int(float(args[1]) * total)
        else:
            step = span * (0.9 if args[2] == "pages" else 0.15)
            self.start = int(self.start + int(args[1]) * step)
        self.start = max(0, self.start)
        self.redraw()

    def _yview(self, *args):
        total = (len(self.tracks) + 1) * self.TRACK_H
        view = max(1, self.canvas.winfo_height() - self.RULER_H)
        if args[0] == "moveto":
            self.vy = int(float(args[1]) * total)
        else:
            self.vy += int(args[1]) * (self.TRACK_H // 2 if args[2] == "units" else view)
        self.vy = int(max(0, min(max(0, total - view), self.vy)))
        self.redraw()

    def _wheel(self, e, delta=None):
        d = delta if delta is not None else e.delta
        if e.state & 0x0004:                                   # Ctrl: zoom at the mouse
            self.zoom(1 / 1.25 if d > 0 else 1.25, e.x)
        elif e.state & 0x0001 or (len(self.tracks) + 1) * self.TRACK_H <= \
                self.canvas.winfo_height() - self.RULER_H:     # Shift, or nothing to scroll
            self._xview("scroll", -1 if d > 0 else 1, "units")
        else:
            self._yview("scroll", -1 if d > 0 else 1, "units")
        return "break"

    def _schedule(self):
        if self._pending:
            self.win.after_cancel(self._pending)
        self._pending = self.win.after(50, self.redraw)

    # ---- drawing ------------------------------------------------------- #
    def redraw(self):
        self._pending = None
        c = self.canvas
        try:
            c.delete("all")
        except tk.TclError:
            return
        W, H = c.winfo_width(), c.winfo_height()
        for i in range(len(self.tracks) + 1):
            y0 = self.lane_y(i)
            if y0 + self.TRACK_H < self.RULER_H or y0 > H:
                continue
            if i < len(self.tracks):
                c.create_rectangle(self.HEAD_W, y0, W, y0 + self.TRACK_H - 1,
                                   fill=C["panel"] if i % 2 == 0 else C["panel2"], width=0)
                rx = self._region_x(i)
                if rx:
                    c.create_rectangle(rx[0], y0, rx[1], y0 + self.TRACK_H - 1,
                                       fill=_blend(C["bg"], C["cur_bg"], 0.7), width=0)
                for clip in self.tracks[i]["clips"]:
                    self._draw_clip(clip, y0, W, i)
            else:
                c.create_rectangle(self.HEAD_W, y0, W, y0 + self.TRACK_H - 1, fill=C["bg"],
                                   outline=C["line"], dash=(3, 4))
                c.create_text(self.HEAD_W + 14, y0 + self.TRACK_H // 2, anchor="w",
                              fill=C["faint"], font=(MONO, 9),
                              text="drop songs here (or drag a segment here) for a new track")
            c.create_line(0, y0 + self.TRACK_H - 1, W, y0 + self.TRACK_H - 1, fill=C["line"])
        if self.region:                                         # range edges
            ls = sorted(l for l in self.region[2] if l < len(self.tracks))
            if ls:
                ya, yb = self.lane_y(ls[0]), self.lane_y(ls[-1]) + self.TRACK_H - 1
                for sx in (self.region[0], self.region[1]):
                    x = self.x_of(sx)
                    if x >= self.HEAD_W:
                        c.create_line(x, ya, x, yb, fill=C["claude_hi"], width=1)
        for i in range(len(self.tracks) + 1):                   # track headers
            y0 = self.lane_y(i)
            if y0 + self.TRACK_H < self.RULER_H or y0 > H:
                continue
            c.create_rectangle(0, y0, self.HEAD_W - 1, y0 + self.TRACK_H - 1, fill=C["head"],
                               outline=C["line"])
            if i < len(self.tracks):
                t = self.tracks[i]
                c.create_text(12, y0 + 12, anchor="nw", text=f"A{i + 1}",
                              fill=C["claude"], font=(MONO, 12, "bold"))
                c.create_text(12, y0 + 36, anchor="nw", fill=C["faint"], font=(MONO, 8),
                              text=f"{len(t['clips'])} segment{'s' if len(t['clips']) != 1 else ''}")
                mx0, my0 = self.HEAD_W - 40, y0 + 12
                c.create_rectangle(mx0, my0, mx0 + 26, my0 + 22,
                                   fill=C["red"] if t["muted"] else C["btn"],
                                   outline=C["line"])
                c.create_text(mx0 + 13, my0 + 11, text="M", font=(MONO, 9, "bold"),
                              fill=C["hi"] if t["muted"] else C["dim"])
        self._draw_ruler(W)
        c.create_rectangle(0, 0, self.HEAD_W - 1, self.RULER_H, fill=C["head"], outline=C["line"])
        c.create_text(12, self.RULER_H // 2, anchor="w", text="TIMELINE", fill=C["faint"],
                      font=(MONO, 8))
        x = self.x_of(self.playhead)
        self._ph_line = c.create_line(x, self.RULER_H, x, H, fill=C["red"], width=2)
        self._ph_head = c.create_polygon(x - 6, self.RULER_H - 9, x + 6, self.RULER_H - 9, x,
                                         self.RULER_H, fill=C["red"])
        if x < self.HEAD_W:
            c.itemconfigure(self._ph_line, state="hidden")
            c.itemconfigure(self._ph_head, state="hidden")
        self._split_guide = c.create_line(-10, 0, -10, 0, fill=C["fg"], dash=(4, 3))
        total = self._content_end()
        self.hscroll.set(self.start / total, min(1.0, (self.start + self._w() * self.spp) / total))
        vtotal = (len(self.tracks) + 1) * self.TRACK_H
        view = max(1, H - self.RULER_H)
        self.vscroll.set(self.vy / vtotal, min(1.0, (self.vy + view) / vtotal))
        self._update_header()
        self._update_status()
        self._update_clock()

    def _region_x(self, lane):
        """Pixel span of the selected range on a lane, or None."""
        if not self.region or lane not in self.region[2]:
            return None
        a, b = self.x_of(self.region[0]), self.x_of(self.region[1])
        a, b = max(a, self.HEAD_W), min(b, self.canvas.winfo_width())
        return (a, b) if b > a else None

    def _draw_clip(self, clip, y0, W, lane=None):
        c = self.canvas
        x0, x1 = self.x_of(clip.pos), self.x_of(clip.end)
        if x1 < self.HEAD_W or x0 > W:
            return
        sel = self._is_sel(clip)
        col = C[clip.color]
        top, bot = y0 + 4, y0 + self.TRACK_H - 5
        c.create_rectangle(max(x0, self.HEAD_W - 3), top, min(x1, W + 3), bot,
                           fill=_blend(C["bg"], col, 0.26 if sel else 0.13),
                           outline=col if sel else _blend(C["bg"], col, 0.6), width=2 if sel else 1)
        xa, xb = max(x0, self.HEAD_W), min(x1, W)
        rx = self._region_x(lane) if lane is not None else None
        if rx and min(rx[1], xb) > max(rx[0], xa):            # selected part of the segment
            c.create_rectangle(max(rx[0], xa), top, min(rx[1], xb), bot, fill=C["cur_bg"], width=0)
        chars = int((xb - xa - 10) / 7)
        if chars > 2:
            c.create_text(xa + 6, top + 3, anchor="nw", text=clip.name[:chars],
                          fill=_blend(col, C["hi"], 0.35) if sel else col, font=(MONO, 8, "bold"))
        cols = int(xb - xa)
        if cols < 2:
            return
        src = clip.src
        rel = self.start + (xa - self.HEAD_W + np.arange(cols)) * self.spp - clip.pos
        sidx = clip.start + np.clip(rel, 0, clip.length - 1)
        if self.spp >= Src.PEAK:
            amax, amin, f = src.pmax, src.pmin, Src.PEAK
        else:
            amax = amin = src.mono
            f = 1
        idx = np.minimum((sidx / f).astype(np.int64), len(amax) - 1)
        end = min(len(amax), int((sidx[-1] + self.spp) / f) + 1)
        idx = np.minimum(idx, end - 1)
        mx = np.maximum.reduceat(amax[:end], idx)
        mn = np.minimum.reduceat(amin[:end], idx)
        mid = (top + 16 + bot) / 2
        half = (bot - top - 20) / 2
        pts = np.empty(cols * 4)
        xs = xa + np.arange(cols)
        pts[0::4], pts[2::4] = xs, xs
        pts[1::4] = mid - np.clip(mx, -1, 1) * half
        pts[3::4] = mid - np.clip(mn, -1, 1) * half + 1
        c.create_line(*pts.tolist(), fill=col, width=1)
        if rx:                                             # selected waveform stands out
            k0 = int(max(0, rx[0] - xa))
            k1 = int(min(cols, rx[1] - xa))
            if k1 - k0 >= 2:
                c.create_line(*pts[k0 * 4:k1 * 4].tolist(), fill=C["hi"], width=1)

    def _draw_ruler(self, W):
        c, secs_px = self.canvas, self.spp / self.sr
        c.create_rectangle(self.HEAD_W, 0, W, self.RULER_H, fill=C["head"], width=0)
        step = next((s for s in (0.01, 0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300,
                                 600) if s / secs_px >= 100), 600)
        t0 = self.start / self.sr
        t = (int(t0 / step) + 1) * step
        while (t - t0) / secs_px < W:
            x = self.HEAD_W + (t - t0) / secs_px
            c.create_line(x, self.RULER_H - 8, x, self.RULER_H, fill=C["faint"])
            c.create_text(x + 3, 5, anchor="nw", fill=C["dim"], font=(MONO, 8),
                          text=fmt_ms(t) if step < 1 else fmt_time(t))
            t += step
        c.create_line(self.HEAD_W, self.RULER_H, W, self.RULER_H, fill=C["line"])

    def _update_header(self):
        n = len(self.all_clips())
        parts = [("✻ ", "sym claude"), ("Muzakk Editor", "claude bold"), ("   │  ", "faint"),
                 (f"{len(self.tracks)} track{'s' if len(self.tracks) != 1 else ''}", "dim"),
                 (f"  ·  {n} segment{'s' if n != 1 else ''}", "dim"),
                 ("   │  ", "faint"), (fmt_ms(self.project_end() / self.sr), "yellow"),
                 (f"   {self.sr / 1000:g} kHz", "faint")]
        if self.dirty and n:
            parts += [("   not exported", "pink")]
        self.header.set(parts)

    def _update_status(self):
        tool = {"select": ("Select", "drag across one or more tracks to select a range · "
                                     "fades, amplify and normalize follow it · Del removes it"),
                "move": ("Move", "drag segments along the timeline or onto another track · "
                                 "right-click a segment to delete it"),
                "split": ("Split", "click on a segment to split it there")}[self.tool]
        parts = [(tool[0] + " tool  ", "claude_hi bold"), (tool[1], "faint")]
        if self.region:
            a, b, lanes = self.region
            ls = sorted(lanes)
            names = f"A{ls[0] + 1}" + (f"–A{ls[-1] + 1}" if len(ls) > 1 else "")
            parts += [("    │  ", "faint"), ("range ", "dim"),
                      (f"{fmt_ms(a / self.sr)} – {fmt_ms(b / self.sr)}", "blue"),
                      (f"  ({(b - a) / self.sr:.3f} s, {names})", "faint")]
        elif self.sel:
            parts += [("    │  ", "faint"), (f"{len(self.sel)} selected", "blue")]
        if self._msg:
            parts += [("    │  ", "faint"), self._msg]
        self.status.set(parts)

    def _update_clock(self):
        self.clock.configure(text=fmt_ms(self.playhead / self.sr))
        self.clock_total.configure(text="/ " + fmt_ms(self.project_end() / self.sr))

    def _place_playhead(self, follow=False):
        x = self.x_of(self.playhead)
        W = self.canvas.winfo_width()
        if follow and not self.HEAD_W <= x <= W - 20:
            self.start = int(max(0, self.playhead - self._w() * self.spp * 0.1))
            return self.redraw()
        st = "normal" if x >= self.HEAD_W else "hidden"
        H = self.canvas.winfo_height()
        self.canvas.coords(self._ph_line, x, self.RULER_H, x, H)
        self.canvas.coords(self._ph_head, x - 6, self.RULER_H - 9, x + 6, self.RULER_H - 9,
                           x, self.RULER_H)
        self.canvas.itemconfigure(self._ph_line, state=st)
        self.canvas.itemconfigure(self._ph_head, state=st)
        self._update_clock()

    def _set_playhead(self, s, follow=False):
        self.playhead = int(max(0, s))
        if self.stream is not None:
            self.pp = self.play_from = self.playhead
        self._place_playhead(follow)

    # ---- mouse --------------------------------------------------------- #
    def _update_cursor(self, over_clip, over_lane=False):
        cur = razor_cursor() if self.tool == "split" and over_clip else (
            "fleur" if self.tool == "move" and over_clip else (
                "xterm" if self.tool == "select" and over_lane else ""))
        try:
            self.canvas.configure(cursor=cur)
        except tk.TclError:
            self.canvas.configure(cursor="crosshair" if self.tool == "split" else "")

    def _hover_move(self, e):
        if not hasattr(self, "_split_guide"):
            return
        if e is None:
            self._update_cursor(None)
            self.canvas.coords(self._split_guide, -10, 0, -10, 0)
            return
        clip = None
        on_lane = e.x >= self.HEAD_W and e.y >= self.RULER_H and self.lane_at(e.y) < len(self.tracks)
        if on_lane:
            clip = self.clip_at(self.lane_at(e.y), e.x)
        self._update_cursor(clip, on_lane)
        if self.tool == "split" and clip:
            y0 = self.lane_y(self.lane_at(e.y))
            x = self.x_of(self._snap_split(self.sample_at(e.x)))
            self.canvas.coords(self._split_guide, x, y0 + 4, x, y0 + self.TRACK_H - 5)
        else:
            self.canvas.coords(self._split_guide, -10, 0, -10, 0)

    def _snap_split(self, s):
        return self.playhead if abs(self.x_of(self.playhead) - self.x_of(s)) <= 6 else s

    def _edges(self, exclude):
        ex = {id(c) for c in exclude}
        out = [0, self.playhead]
        for c in self.all_clips():
            if id(c) not in ex:
                out += [c.pos, c.end]
        return out

    def _snap(self, s, exclude):
        tol = 8 * self.spp
        best = min(self._edges(exclude), key=lambda e: abs(e - s))
        return best if abs(best - s) <= tol else s

    def _press(self, e):
        self.canvas.focus_set()
        self._drag = None
        if e.y < self.RULER_H and e.x >= self.HEAD_W:
            self._set_playhead(self.sample_at(e.x))
            self._drag = {"kind": "scrub"}
            return
        lane = self.lane_at(e.y)
        if e.x < self.HEAD_W:
            if 0 <= lane < len(self.tracks):
                y0 = self.lane_y(lane)
                if self.HEAD_W - 40 <= e.x <= self.HEAD_W - 14 and y0 + 12 <= e.y <= y0 + 34:
                    self._push_undo()
                    self.tracks[lane]["muted"] = not self.tracks[lane]["muted"]
                    self.redraw()
            return
        clip = self.clip_at(lane, e.x)
        if self.tool == "split":
            if clip:
                self.split_clip(clip, self._snap_split(self.sample_at(e.x)))
            return
        if self.tool == "select":
            lane = min(lane, len(self.tracks) - 1)
            here = self._snap(self.sample_at(e.x), [])
            anchor, lane0 = here, lane
            if e.state & 0x0001 and self.region:               # Shift extends the range
                a, b, lanes = self.region
                anchor = a if abs(here - b) < abs(here - a) else b
                lane0 = min(lanes) if lane >= max(lanes) else max(lanes)
            self._drag = {"kind": "region", "anchor": anchor, "lane0": lane0, "x0": e.x,
                          "moved": bool(e.state & 0x0001 and self.region), "clip": clip}
            if self._drag["moved"]:
                self._motion(e)
            return
        self.region = None
        if clip:
            if e.state & (0x0001 | 0x0004):
                self.sel = ([c for c in self.sel if c is not clip] if self._is_sel(clip)
                            else self.sel + [clip])
            elif not self._is_sel(clip):
                self.sel = [clip]
            if self._is_sel(clip):
                self._drag = {"kind": "move", "x0": e.x, "lane0": lane, "primary": clip,
                              "orig": [(c, c.pos, self.track_of(c)) for c in self.sel],
                              "edges": self._edges(self.sel), "moved": False}
            self.redraw()
        else:
            self.sel = []
            self._set_playhead(self.sample_at(e.x))
            self._drag = {"kind": "scrub"}
            self.redraw()

    def _motion(self, e):
        d = self._drag
        if not d:
            return
        if d["kind"] == "scrub":
            self._set_playhead(self.sample_at(max(e.x, self.HEAD_W)))
            return
        if d["kind"] == "region":
            if not d["moved"] and abs(e.x - d["x0"]) < 3:
                return
            d["moved"] = True
            here = self._snap(self.sample_at(max(e.x, self.HEAD_W)), [])
            a, b = sorted((d["anchor"], here))
            l1 = max(0, min(self.lane_at(e.y), len(self.tracks) - 1))
            lanes = frozenset(range(min(d["lane0"], l1), max(d["lane0"], l1) + 1))
            self.region = (a, b, lanes) if b > a else None
            self.sel = []
            self.playhead = a
            self.redraw()
            return
        dl = self.lane_at(e.y) - d["lane0"]
        if not d["moved"]:
            if abs(e.x - d["x0"]) < 4 and dl == 0:
                return
            self._push_undo()
            d["moved"] = True
        dx = (e.x - d["x0"]) * self.spp
        prim = d["primary"]
        p0 = next(p for c, p, _ in d["orig"] if c is prim)
        tol, best = 8 * self.spp, None
        for edge in d["edges"]:
            for cand in (p0 + dx, p0 + dx + prim.length):
                diff = edge - cand
                if abs(diff) <= tol and (best is None or abs(diff) < abs(best)):
                    best = diff
        if best is not None:
            dx += best
        dx = max(dx, -min(p for _, p, _ in d["orig"]))
        dl = max(dl, -min(t for _, _, t in d["orig"]))
        dl = min(dl, len(self.tracks) - max(t for _, _, t in d["orig"]))
        for clip, pos0, lane0 in d["orig"]:
            clip.pos = int(pos0 + dx)
            target = lane0 + dl
            cur = self.track_of(clip)
            if cur != target:
                while target >= len(self.tracks):
                    self.tracks.append({"clips": [], "muted": False})
                self.tracks[cur]["clips"] = [c for c in self.tracks[cur]["clips"] if c is not clip]
                self.tracks[target]["clips"].append(clip)
        self.redraw()

    def _release(self, e):
        d, self._drag = self._drag, None
        if d and d["kind"] == "region" and not d["moved"]:     # a click: cursor + segment
            self.region = None
            self.sel = [d["clip"]] if d["clip"] else []
            self._set_playhead(d["anchor"])
            self.redraw()
            return
        if d and d["kind"] == "move" and d["moved"]:
            for t in self.tracks:                  # keep each track in time order
                t["clips"].sort(key=lambda c: c.pos)
            while len(self.tracks) > 1 and not self.tracks[-1]["clips"] and \
                    not self.tracks[-1]["muted"]:
                self.tracks.pop()
            self.redraw()
            self.msg("moved", "green")

    def _rclick(self, e):
        m = self.app._menu(self.win)
        if e.x < self.HEAD_W:
            lane = self.lane_at(e.y)
            if 0 <= lane < len(self.tracks):
                m.add_command(label="Unmute track" if self.tracks[lane]["muted"] else "Mute track",
                              command=lambda: self._toggle_mute(lane))
                m.add_command(label="Delete track", command=lambda: self.delete_track(lane),
                              state="normal" if len(self.tracks) > 1 else "disabled")
                self.app.popup_menu(m, e.x_root, e.y_root)
            return
        if e.y < self.RULER_H:
            return
        lane = self.lane_at(e.y)
        clip = self.clip_at(lane, e.x)
        if clip:
            if not self._is_sel(clip):
                self.sel = [clip]
                self.redraw()
            n = len(self.sel)
            m.add_command(label="Delete segment" + (f"s ({n})" if n > 1 else ""),
                          command=self.delete_selected)
            m.add_command(label="Ripple delete (close the gap)",
                          command=lambda: self.delete_selected(ripple=True))
            inside = clip.pos < self.playhead < clip.end
            m.add_command(label="Split at playhead", state="normal" if inside else "disabled",
                          command=lambda: self.split_clip(clip, self.playhead))
            m.add_separator()
            fx = self.app._menu(m)
            for label, fn in (("Amplify…", self.fx_amplify), ("Normalize", self.fx_normalize),
                              ("Fade in", self.fx_fade_in), ("Fade out", self.fx_fade_out),
                              ("Echo…", self.fx_echo), ("Reverb…", self.fx_reverb),
                              ("Speed…", self.fx_speed), ("Reverse", self.fx_reverse)):
                fx.add_command(label=label, command=fn)
            m.add_cascade(label="Effects", menu=fx)
        else:
            pos = self.sample_at(e.x)
            m.add_command(label="Add songs here…",
                          command=lambda: self.open_dialog(min(lane, len(self.tracks)), pos))
            m.add_command(label="Set playhead here", command=lambda: self._set_playhead(pos))
            if 0 <= lane < len(self.tracks) and len(self.tracks) > 1:
                m.add_command(label="Delete track", command=lambda: self.delete_track(lane))
        m.add_separator()
        m.add_command(label="Undo", command=self.undo)
        self.app.popup_menu(m, e.x_root, e.y_root)

    def _toggle_mute(self, lane):
        self._push_undo()
        self.tracks[lane]["muted"] = not self.tracks[lane]["muted"]
        self.redraw()

    # ---- editing ------------------------------------------------------- #
    def split_clip(self, clip, at):
        if not clip.pos < at < clip.end:
            return
        self._push_undo()
        k = at - clip.pos
        b = clip.copy()
        b.start, b.length, b.pos = clip.start + k, clip.length - k, at
        clip.length = k
        t = self.tracks[self.track_of(clip)]["clips"]
        t.insert(next(i for i, c in enumerate(t) if c is clip) + 1, b)
        self.sel = [b]
        self.redraw()
        self.msg(f"split at {fmt_ms(at / self.sr)}", "green")

    def delete_selected(self, ripple=False):
        if self.region:
            return self.delete_range(ripple)
        if not self.sel:
            return self.msg("select a segment first (Move tool, click it)", "red")
        self._push_undo()
        for clip in sorted(self.sel, key=lambda c: -c.pos):
            ti = self.track_of(clip)
            if ti is None:
                continue
            t = self.tracks[ti]
            t["clips"] = [c for c in t["clips"] if c is not clip]
            if ripple:
                for c in t["clips"]:
                    if c.pos >= clip.end:
                        c.pos -= clip.length
        n = len(self.sel)
        self.sel = []
        self.redraw()
        self.msg(f"deleted {n} segment{'s' if n > 1 else ''}" + (" (gap closed)" if ripple else ""),
                 "green")

    def delete_range(self, ripple=False):
        """Remove exactly the selected time range from its tracks (ripple closes the gap)."""
        a, b, lanes = self.region
        self._push_undo()
        for li in sorted(l for l in lanes if l < len(self.tracks)):
            out = []
            for c in self.tracks[li]["clips"]:
                if c.end <= a or c.pos >= b:
                    if ripple and c.pos >= b:
                        c.pos -= b - a
                    out.append(c)
                    continue
                if c.pos < a:
                    left = c.copy()
                    left.length = a - c.pos
                    out.append(left)
                if c.end > b:
                    right = c.copy()
                    k = b - c.pos
                    right.start, right.length = c.start + k, c.end - b
                    right.pos = a if ripple else b
                    out.append(right)
            self.tracks[li]["clips"] = sorted(out, key=lambda c: c.pos)
        self.region, self.sel = None, []
        self.playhead = a
        self.redraw()
        self.msg(f"removed {(b - a) / self.sr:.3f} s" + (" (gap closed)" if ripple else ""), "green")

    def delete_track(self, lane):
        if len(self.tracks) <= 1:
            return
        self._push_undo()
        self.tracks.pop(lane)
        self.sel = [c for c in self.sel if self.track_of(c) is not None]
        self.region = None
        self.redraw()

    # ---- effects (whole selected segments) ------------------------------ #
    def _ask(self, title, fields):
        vals = self.app.ask_form(title, fields, parent=self.win, ok_text="Apply")
        if not vals:
            return None
        try:
            return {k: float(v) for k, v in vals.items()}
        except ValueError:
            self.msg("please enter numbers", "red")
            return None

    def _region_parts(self):
        """(clip, start, end) for every piece of audio inside the selected range."""
        a, b, lanes = self.region
        for li in sorted(lanes):
            if li < len(self.tracks):
                for c in self.tracks[li]["clips"]:
                    lo, hi = max(a, c.pos), min(b, c.end)
                    if lo < hi:
                        yield c, lo, hi

    def _range_fx(self, label, gain_of):
        """Gain over the selected range only; gain_of(offsets, length) -> gain."""
        parts = list(self._region_parts())
        if not parts:
            return self.msg("there is no audio inside the selected range", "red")
        self._push_undo()
        a, b, _ = self.region
        for clip, lo, hi in parts:
            seg = np.array(clip.src.data[clip.start:clip.start + clip.length], dtype="float32")
            g = gain_of(np.arange(lo, hi) - a, b - a)
            seg[lo - clip.pos:hi - clip.pos] *= (g[:, None] if isinstance(g, np.ndarray) else g)
            clip.src, clip.start = Src(seg), 0
        self.redraw()
        self.msg(label + " (selected range)", "green")

    def _fx(self, label, fn):
        targets = self.sel or ([c for c, _, _ in self._region_parts()] if self.region else [])
        targets = list({id(c): c for c in targets}.values())
        if not targets:
            return self.msg("select a range (Select tool) or segments (Move tool) first", "red")
        if not self.sel:
            label += " - applied to whole segments"
        self._push_undo()
        for clip in targets:
            seg = clip.src.data[clip.start:clip.start + clip.length]
            new = fn(np.array(seg, dtype="float32"))
            clip.src, clip.start, clip.length = Src(new), 0, len(new)
        self.redraw()
        self.msg(label, "green")

    def fx_amplify(self):
        v = self._ask("Amplify", [("db", "Gain in dB (e.g. 3 or -6)", "3")])
        if v:
            g = 10 ** (v["db"] / 20)
            if self.region:
                return self._range_fx(f"amplified {v['db']:+g} dB", lambda t, n: g)
            self._fx(f"amplified {v['db']:+g} dB", lambda x: x * g)

    def fx_normalize(self):
        if self.region:
            peak = max((float(np.max(np.abs(c.src.data[c.start + lo - c.pos:c.start + hi - c.pos])))
                        for c, lo, hi in self._region_parts()), default=0.0)
            g = 10 ** (-1 / 20) / peak if peak > 0 else 1.0
            return self._range_fx("normalized to -1 dB peak", lambda t, n: g)

        def norm(x):
            peak = float(np.max(np.abs(x))) if len(x) else 0
            return x * (10 ** (-1 / 20) / peak) if peak > 0 else x
        self._fx("normalized to -1 dB peak", norm)

    def fx_fade_in(self):
        if self.region:                     # one ramp across the whole range
            return self._range_fx("faded in", lambda t, n: (t / n).astype("float32"))
        self._fx("faded in", lambda x: x * np.linspace(0, 1, len(x), dtype="float32")[:, None])

    def fx_fade_out(self):
        if self.region:
            return self._range_fx("faded out", lambda t, n: (1 - t / n).astype("float32"))
        self._fx("faded out", lambda x: x * np.linspace(1, 0, len(x), dtype="float32")[:, None])

    def fx_reverse(self):
        self._fx("reversed", lambda x: x[::-1].copy())

    def fx_speed(self):
        v = self._ask("Speed", [("x", "Speed (0.3 - 2, pitch follows)", "0.85")])
        if v:
            sp = max(0.3, min(2.0, v["x"]))
            self._fx(f"speed {sp:g}x", lambda x: resample(x, 1 / sp))

    def fx_echo(self):
        v = self._ask("Echo", [("ms", "Delay in ms", "350"), ("decay", "Decay (0.1 - 0.9)", "0.45"),
                               ("n", "Repeats", "5")])
        if not v:
            return
        d = max(1, int(v["ms"] / 1000 * self.sr))
        decay = max(0.0, min(0.95, v["decay"]))
        reps = int(max(1, min(30, v["n"])))

        def echo(x):
            out = np.zeros((len(x) + d * reps, 2), "float32")
            out[:len(x)] += x
            for k in range(1, reps + 1):
                out[d * k:d * k + len(x)] += x * (decay ** k)
            return out
        self._fx(f"echo {v['ms']:g} ms × {reps} (the segment grew by its tail)", echo)

    def fx_reverb(self):
        v = self._ask("Reverb", [("amt", "Amount in % (0 - 200)", "60")])
        if not v:
            return
        amt = max(0.0, min(2.0, v["amt"] / 100))
        sr = self.sr

        def rev(x):
            rv = Reverb(sr)
            padded = np.concatenate([x, np.zeros((len(rv.ir), 2), "float32")])
            wet = np.concatenate([rv.process(padded[k:k + 65536])
                                  for k in range(0, len(padded), 65536)])
            padded += wet * (0.45 * amt)
            return padded
        self._fx(f"reverb {round(amt * 100)}%", rev)

    # ---- Smart Extend (3.3, experimental) ------------------------------ #
    def smart_extend(self):
        """Make one segment longer by looping the parts of the song that repeat
        (a chorus, a groove), cut on the beat so the jumps are not heard."""
        targets = self.sel or ([c for c, _, _ in self._region_parts()] if self.region else [])
        targets = list({id(c): c for c in targets}.values())
        if len(targets) != 1:
            return self.msg("Smart Extend: select ONE segment (a whole song works best)", "red")
        clip = targets[0]
        sr = self.sr
        L = clip.length / sr
        if L < 30:
            return self.msg("Smart Extend needs at least 30 seconds of music", "red")
        opts = [(f"{m:g}x longer", f"about {fmt_time(L * m)}") for m in (1.5, 2, 3)]
        opts.append(("Custom length…", "in minutes"))
        i = self.app.ask_choice("Smart Extend  (experimental)", opts, current=1, ok_text="Extend",
                                note="Finds the parts of the song that repeat and loops them "
                                     "on the beat. Undo puts the song back.")
        if i is None:
            return
        if i < 3:
            T = L * (1.5, 2, 3)[i]
        else:
            v = self._ask("Smart Extend", [("min", "Target length in minutes",
                                            f"{L * 2 / 60:.1f}")])
            if not v:
                return
            T = v["min"] * 60
        if T < L + 5:
            return self.msg(f"choose a length longer than {fmt_time(L)}", "red")
        data = clip.src.data[clip.start:clip.start + clip.length]
        self.msg("Smart Extend: listening for the parts that repeat…", "yellow")

        def work():
            mono, asr = _ana_mono(data, sr)
            env, fps = onset_envelope(mono, asr)
            bpm = _tempo_coarse(env, fps)
            if not bpm:
                return None
            bpm, first = beat_grid(env, fps, bpm)
            start, end = music_span(mono, asr)
            beats = track_beats(env, fps, bpm, first)
            loops = find_loops(beat_features(mono, asr, beats), beats, start, end)
            uses = plan_extension(loops, beats, T - L)
            if not uses:
                return None
            audio, pieces = render_extension(data, sr, beats, uses)
            return audio, pieces, uses, beats, bpm

        def done(res, e):
            if not self.win.winfo_exists():
                return
            if e:
                return self.msg(f"Smart Extend failed: {e}", "red")
            track = self.track_of(clip)
            if track is None:
                return self.msg("the segment was removed meanwhile", "red")
            if not res:
                return self.msg("Smart Extend found no part that repeats cleanly enough", "red")
            audio, pieces, uses, beats, bpm = res
            self._push_undo()
            src = Src(audio)
            grow = len(audio) - clip.length
            for c in self.tracks[track]["clips"]:
                if c is not clip and c.pos >= clip.end:
                    c.pos += grow
            alt = self.COLORS[(self.COLORS.index(clip.color) + 1) % len(self.COLORS)] \
                if clip.color in self.COLORS else "yellow"
            new, nloop = [], 0
            for o, n, rep in pieces:
                nloop += rep
                name = f"{clip.name} (loop {nloop})" if rep else f"{clip.name} (extended)"
                new.append(Clip(src, o, n, clip.pos + o, name, alt if rep else clip.color,
                                clip.meta))
            clips = self.tracks[track]["clips"]
            clips.remove(clip)
            clips.extend(new)
            clips.sort(key=lambda c: c.pos)
            self.sel = new
            self.region = None
            self.redraw()
            what = ", ".join(f"{(j - i) // 4} bars at {fmt_time(beats[i])} x{k}"
                             for (i, j), k in sorted(uses.items()))
            self.msg(f"extended to {fmt_time(len(audio) / sr)} ({bpm:.0f} BPM): looped {what}",
                     "green")
        self.app.bg(work, done)

    # ---- playback ------------------------------------------------------ #
    def render(self, a, b):
        """Mix the timeline (unmuted tracks) for samples a..b."""
        out = np.zeros((max(0, b - a), 2), "float32")
        for t in self.tracks:
            if t["muted"]:
                continue
            for c in t["clips"]:
                lo, hi = max(a, c.pos), min(b, c.end)
                if lo < hi:
                    out[lo - a:hi - a] += c.src.data[c.start + lo - c.pos:c.start + hi - c.pos]
        return out

    def play(self):
        if self.stream is not None:
            return
        end = self.project_end()
        if not end:
            return self.msg("the timeline is empty - drag songs in from Muzakk Player", "red")
        self.play_end = None
        if self.region:                     # play just the selected range
            self.playhead, self.play_end = self.region[0], self.region[1]
        elif self.playhead >= end:
            self.playhead = 0
        eng = self.app.engine
        if eng.playing and not eng.paused:                      # one thing at a time
            eng.pause()
            self.app._update_now()
        self.pp = self.play_from = self.playhead

        def cb(out, frames, _t, _st):
            stop_at = min(self.play_end or self.project_end(), self.project_end())
            if self.pp >= stop_at:
                out.fill(0)
                raise sd.CallbackStop
            blk = self.render(self.pp, min(self.pp + frames, stop_at))
            if len(blk) < frames:
                blk = np.concatenate([blk, np.zeros((frames - len(blk), 2), "float32")])
            np.clip(blk * self.app.volume, -1.0, 1.0, out=out)
            self.pp += frames

        try:
            self.stream = sd.OutputStream(samplerate=self.sr, channels=2, dtype="float32",
                                          blocksize=1024, callback=cb)
            self.stream.start()
        except Exception as e:
            self.stream = None
            return self.msg(f"cannot play: {e}", "red")
        self._tick()

    def _tick(self):
        if self.stream is None:
            return
        self.playhead = min(self.pp, self.play_end or self.project_end(), self.project_end())
        self._place_playhead(follow=True)
        if not self.stream.active:
            self._close_stream()
            return
        self.win.after(30, self._tick)

    def _close_stream(self):
        st, self.stream = self.stream, None
        if st is not None:
            try:
                st.abort()
                st.close()
            except Exception:
                pass

    def pause(self):
        if self.stream is not None:
            self._close_stream()
            self.playhead = min(self.pp, self.project_end())
            self._place_playhead()

    def stop(self):
        playing = self.stream is not None
        self._close_stream()
        if playing:
            self.playhead = self.play_from
        try:
            self._place_playhead()
        except (tk.TclError, AttributeError):
            pass

    # ---- export --------------------------------------------------------- #
    def _tags(self, m, title):
        if is_stream(m["path"]):
            artist = clean_artist(m["artist"])
            return {"title": clean_title(title, artist), "artist": artist, "album_artist": artist,
                    "album": "", "MUZAKKED": "1"}
        artist = m.get("track_artist") or m["artist"]
        album = "" if m.get("album") in (None, "", "Unknown Album") else m["album"]
        return {"title": title, "artist": artist, "album_artist": m["artist"], "album": album,
                "MUZAKKED": "1"}

    def export(self):
        """Ask for the format, then where to save, and mix the timeline into a new file."""
        end = self.project_end()
        if not end:
            return self.msg("nothing to export - the timeline is empty", "red")
        self.pause()
        pick = self.app.ask_choice(
            "Export", [(label, hint) for _, _, label, hint in EXPORT_FORMATS],
            current=self.app.export_choice, note="Choose the format of the new file.",
            ok_text="Export", parent=self.win)
        if pick is None:
            return
        self.app.export_choice = pick
        fmt, bitrate, label, _ = EXPORT_FORMATS[pick]
        first = min(self.all_clips(), key=lambda c: c.pos)
        tags = self._tags(first.meta, first.meta.get("title") or first.name)
        depth = 24 if any(str(c.meta.get("path", "")).lower().endswith(".flac")
                          for c in self.all_clips()) else 16
        ext = "." + fmt
        src = first.meta.get("path", "")
        if DOWNLOADS and self.app.muzakk_dir and os.path.isdir(self.app.muzakk_dir):
            folder = muzakk_folder(self.app.muzakk_dir, tags["album_artist"] or tags["artist"],
                                   tags["album"])
        elif src and not is_stream(src) and os.path.isdir(os.path.dirname(src)):
            folder = Path(os.path.dirname(src))
        else:
            folder = Path.home() / "Music"
        made = []                       # Artist/Album folders created just for the dialog
        if not folder.is_dir():
            f = folder
            while not f.exists() and f.parent != f:
                made.append(f)
                f = f.parent
            try:
                folder.mkdir(parents=True, exist_ok=True)
            except OSError:
                made = []
        name = unique_path(folder / (safe_name(f"{tags['title']} (muzakked)") + ext)).name
        path = self.app.pick_path(
            "save", f"Export as {label}", str(folder) if folder.is_dir() else str(Path.home()),
            [(fmt.upper(), "*" + ext)], initialfile=name)
        target_dir = os.path.normcase(os.path.dirname(os.path.normpath(path))) if path else ""
        for d in made:                  # cancelled or saved elsewhere: tidy up empty folders
            if os.path.normcase(str(d)) != target_dir and not target_dir.startswith(
                    os.path.normcase(str(d)) + os.sep):
                try:
                    d.rmdir()
                except OSError:
                    pass
        if not path:
            return
        path = os.path.normpath(path)
        if not path.lower().endswith(ext):
            path += ext
        if os.path.exists(path):
            self.app.alert("Muzakk Editor", "Muzakk Editor always saves a new file and "
                           "never overwrites existing music.\nPlease choose a new name.")
            return
        os.makedirs(os.path.dirname(path), exist_ok=True)
        data, sr = self.render(0, end), self.sr
        self.msg(f"exporting {os.path.basename(path)}…", "yellow")

        def done(_res, e):
            if e:
                return self.msg(f"export failed: {e}", "red")
            self.dirty = False
            self.redraw()
            self.msg(f"exported and added to Muzakk Player: {path}", "blue")
            self.app.add_saved_track(path)
        self.app.bg(lambda: encode_audio(data, sr, path, fmt, tags, depth, bitrate), done)

    # ---- closing -------------------------------------------------------- #
    def close(self, ask=True):
        if ask and self.dirty and self.all_clips() and not self.app.ask_yes_no(
                "Close Muzakk Editor", "The timeline has edits that were not exported. "
                "Close anyway?", yes="Close anyway", no="Keep editing"):
            return False
        self.shutdown()
        return True

    def shutdown(self):
        self._close_stream()
        if self.app.page == "editor":
            self.app.show_page("player")
        try:
            self.win.destroy()
        except tk.TclError:
            pass
        if self.app.editor is self:
            self.app.editor = None


# --------------------------------------------------------------------------- #
# Custom theme designer: base colours on the left, a full colour picker on the
# right (saturation/brightness square, hue bar, hex and RGB boxes).
# --------------------------------------------------------------------------- #
def _rgb_image(rgb):
    """numpy uint8 (h, w, 3) -> PhotoImage (encoded as a PNG)."""
    import base64
    h, w, _ = rgb.shape
    import struct
    import zlib
    rows = np.concatenate([np.zeros((h, 1), np.uint8),               # filter byte per row
                           np.ascontiguousarray(rgb, dtype=np.uint8).reshape(h, w * 3)], axis=1)

    def chunk(kind, body):
        return (struct.pack(">I", len(body)) + kind + body +
                struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF))
    png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) +
           chunk(b"IDAT", zlib.compress(rows.tobytes(), 1)) + chunk(b"IEND", b""))
    return tk.PhotoImage(data=base64.b64encode(png).decode("ascii"), format="PNG")


def _hue_rgb(h):
    """Vectorised hue (0-1) -> pure colour RGB floats (n, 3)."""
    h = (np.asarray(h, dtype="float64") % 1.0) * 6
    x = 1 - np.abs(h % 2 - 1)
    z = np.zeros_like(h)
    o = np.ones_like(h)
    i = h.astype(int) % 6
    table = [(o, x, z), (x, o, z), (z, o, x), (z, x, o), (x, z, o), (o, z, x)]
    out = np.zeros(h.shape + (3,))
    for k, (r, g, b) in enumerate(table):
        m = i == k
        out[m] = np.stack([r[m], g[m], b[m]], axis=-1)
    return out


class PlayerPreview:
    """A small copy of the player page for the theme editor, built from the same
    widgets as the real one and filled with made-up songs, so colours, the window
    picture and font sizes can be judged without leaving the editor."""
    SONGS = [  # (title, artist, album, track, seconds, source)
        ("Neon Rain", "The Lanterns", "Night Drive", 1, 245, "local"),
        ("Midnight Engine", "The Lanterns", "Night Drive", 2, 212, "local"),
        ("Glass Harbor", "The Lanterns", "Night Drive", 3, 287, "downloaded"),
        ("Slow Satellite", "Mira Vale", "Orbit Songs", 4, 198, "local"),
        ("Paper Moons", "Mira Vale", "Orbit Songs", 5, 263, "muzakked"),
        ("Live at the Pier", "Harbour Club", "", 0, 3725, "youtube"),
        ("Copper Skies", "Mira Vale", "Orbit Songs", 6, 231, "local"),
        ("Last Tram Home", "The Lanterns", "Night Drive", 7, 304, "local"),
        ("Static Bloom", "Ozone Kids", "Weather", 1, 176, "local"),
        ("Low Tide", "Ozone Kids", "Weather", 2, 240, "local"),
    ]

    def __init__(self, app, parent, width, height, pal=None):
        self.app = app
        # 3.4: the preview has its own palette (the theme being edited); the app keeps
        # its theme until the editor's Apply
        self.pal = pal if pal is not None else dict(C)
        self.image, self.dim = None, None       # its own picture (None: the app's)
        with use_palette(self.pal):
            self._build(parent, width, height)
        own_palette(self.frame, self.pal)
        self.bd._pal = self.pal
        self.refresh()

    def set_palette(self, new):
        """Show another palette (a full one, from derive_palette)."""
        new = uniquify(new)
        remap = {}
        for k, v in self.pal.items():
            if k in new and not k.startswith("_") and v.lower() != new[k]:
                remap.setdefault(v.lower(), new[k])
        self.pal.update(new)
        recolor(self.frame, remap)
        self.refresh()

    def _build(self, parent, width, height):
        app = self.app
        f = self.frame = tk.Frame(parent, width=width, height=height, bg=C["bg"],
                                  highlightthickness=1, highlightbackground=C["line"])
        f.pack_propagate(False)
        f._backdrop = self.bd = Backdrop(f)          # its own picture, scaled to the preview
        self._place_job = None
        self.rows = []
        for i, (title, artist, album, num, secs, src) in enumerate(self.SONGS):
            path = f"yt:preview{i}" if src == "youtube" else f"\0preview{i}"
            self.rows.append({"path": path, "title": title, "artist": artist,
                              "track_artist": "", "album": album, "track": num,
                              "length": secs, "src": src})
        src_of = {t["path"]: t["src"] for t in self.rows}

        def rule(side="top"):
            tk.Frame(f, height=1, bg=C["line"]).pack(side=side, fill="x")

        top = BackCanvas(f)
        top.pack(side="top", fill="x")
        theme_btn = BackLabel(top, text="● Themes", fg="claude_hi", padx=16)
        theme_btn.pack(side="right", fill="y")
        mini_btn = BackLabel(top, text="▬ Mini", fg="claude_hi", padx=16)
        mini_btn.pack(side="right", fill="y")
        self.header = RichLine(top, size=11, width=30)
        self.header.configure(pady=8)
        self.header.pack(side="left", fill="x", expand=True)
        rule()

        self.footer = RichLine(f, size=9, width=30)
        self.footer.configure(pady=4)
        self.footer.pack(side="bottom", fill="x")
        rule("bottom")
        self.hints = RichLine(f, size=9, width=30)
        self.hints.configure(pady=6)
        self.hints.pack(side="bottom", fill="x")
        cmd = BackCanvas(f)
        cmd.pack(side="bottom", fill="x")
        box = tk.Frame(cmd, bg=C["panel"], highlightthickness=1,
                       highlightbackground=C["claude"], highlightcolor=C["claude"])
        box.pack(fill="x", padx=10, pady=4)
        cmd_fonts = types.SimpleNamespace(font=tkfont.Font(family=MONO, size=11),
                                          symf=tkfont.Font(family=SYM, size=11))
        tk.Label(box, text="❯", font=cmd_fonts.symf, fg=C["claude"], bg=C["panel"],
                 padx=8).pack(side="left")
        self.cmd_text = tk.Label(box, text="/play neon rain", font=cmd_fonts.font, anchor="w",
                                 fg=C["fg"], bg=C["panel"])
        self.cmd_text.pack(side="left", fill="x", expand=True, ipady=6)
        self.log = LogView(f, lines=3)
        self.log.pack(side="bottom", fill="x")
        rule("bottom")

        now = BackCanvas(f)
        now.pack(side="bottom", fill="x")
        self.now_line = RichLine(now, size=12, width=30)
        self.now_line.pack(fill="x", pady=(6, 0))
        prog = BackCanvas(now)
        prog.pack(fill="x", pady=(4, 2))
        pos = BackLabel(prog, text="1:23", width=7, anchor="w", fg="yellow")
        pos.pack(side="left", padx=(12, 0))
        self.seekbar = SeekBar(prog, lambda frac: None)
        self.seekbar.pack(side="left", fill="x", expand=True, padx=6)
        self.seekbar.set(83 / 212)
        length = BackLabel(prog, text="3:32", width=7, anchor="e", fg="dim")
        length.pack(side="left", padx=(0, 12))
        self.status = RichLine(now, size=10, width=30)
        self.status.pack(fill="x", pady=(2, 6))
        rule("bottom")

        panes = BackCanvas(f)
        panes.pack(side="top", fill="both", expand=True)
        left = self.left = BackCanvas(panes, width=150)
        left.pack(side="left", fill="y")
        left.pack_propagate(False)
        self.tree = SideTree(left)
        self.tree.pack(fill="both", expand=True, padx=(6, 0), pady=6)
        tk.Frame(panes, width=1, bg=C["line"]).pack(side="left", fill="y")
        self.tracklist = TrackList(panes, lambda: None)
        self.tracklist.source_of = src_of.get
        self.tracklist.pack(side="left", fill="both", expand=True)
        self._fill_tree()

        for area, wd, off in (("header", self.header, 0), ("header", theme_btn, -1),
                              ("header", mini_btn, -1), ("footer", self.footer, 0),
                              ("footer", self.hints, 0), ("command", cmd_fonts, 0),
                              ("log", self.log, 0), ("now", self.now_line, 0),
                              ("status", self.status, 0), ("status", pos, 0),
                              ("status", length, 0), ("side", self.tree, 0),
                              ("list", self.tracklist, 0)):
            app._sized(area, wd, off)
        for u in self.bd.users:
            u.bind("<Configure>", lambda e: self._replace(), add="+")

    def _fill_tree(self):
        t = self.tree
        t.insert("", "end", iid=YT_HISTORY, text="► YouTube History", tags=("yt",))
        t.insert("", "end", iid=PLAYLISTS, text="♪ Playlists", tags=("pls",), open=True)
        t.insert(PLAYLISTS, "end", iid="p\u0001Road trip", text="Road trip", tags=("pl",))
        t.insert("", "end", iid=ALL_ARTISTS, text="♫ All Artists", tags=("all",))
        for artist, albums, opened in (("Mira Vale", ["Orbit Songs"], False),
                                       ("Ozone Kids", ["Weather"], False),
                                       ("The Lanterns", ["Night Drive"], True)):
            aid = "a\u0001" + artist
            t.insert("", "end", iid=aid, text=artist, open=opened, tags=("artist",))
            for al in albums:
                t.insert(aid, "end", iid="l\u0001" + artist + "\u0001" + al, text=al,
                         tags=("album",))
        t.selection_set(ALL_ARTISTS)

    def _replace(self):
        """Children moved (a font size changed): line the picture up again."""
        if self._place_job is None:
            self._place_job = self.frame.after_idle(self._do_place)

    def _do_place(self):
        self._place_job = None
        if self.frame.winfo_exists():
            side = max(150, self.tree.font.measure("0") * 20)    # the side panel's share
            if int(self.left.cget("width")) != side:
                self.left.configure(width=side)
            self.bd.place()

    def refresh(self):
        """Draw everything again in the preview's colours and picture."""
        if not self.frame.winfo_exists():
            return
        with use_palette(self.pal):
            self._refresh()

    def _refresh(self):
        app = self.app
        if self.dim is None:
            self.bd.set(app._bg_loaded[1], 1 - app.bg_dim)
        else:
            self.bd.set(self.image, 1 - self.dim)
        app._tree_tags(self.tree)
        self.tree._schedule()
        tl = self.tracklist
        tl.playing = self.rows[1]["path"]
        tl.set_rows(self.rows, keep=self.rows[3]["path"])
        tl.sel = {self.rows[3]["path"], self.rows[4]["path"]}
        tl.render()
        parts = [("✻ ", "sym claude"), (APP_NAME, "claude bold")]
        if BUILD_TAG:
            parts += [(f"  {BUILD_TAG}", "yellow")]
        self.header.set(parts + [("   │  ", "faint"), (f"{len(self.rows)} tracks", "dim")])
        song = self.rows[1]
        self.now_line.set([("✻ ", "sym claude")] + app._track_parts(song)
                          + [("   Grooving…", "claude")])
        self.status.set(app._status_parts())
        self.hints.set(app._hint_parts())
        sep = ("   │   ", "faint")
        self.footer.set([("format ", "faint"), ("mp3", "cyan"), sep, ("bitrate ", "faint"),
                         ("320 kbps", "yellow"), sep, ("RAM ", "faint"), ("96 MB", "green")])
        self.log.clear()
        self.log.add([("✻ ", "sym claude"), ("Welcome to ", "dim"), (APP_NAME, "claude bold"),
                      ("!  Type ", "dim"), ("/", "purple bold"), (" for commands.", "dim")])
        self.log.add([("● ", "green"), ("Playing  ", "dim")] + app._track_parts(song))
        self.log.add([("● ", "red"), ("Nothing found for \"neon rian\".", "fg")])
        self.seekbar.redraw(True)
        self._replace()


class ThemeDesigner:
    """The theme editor, a page of the player window: base colours on the left,
    the colour picker in the middle and the font on the right."""
    SQ = 320

    def __init__(self, app):
        import colorsys
        self.cs = colorsys
        self.app = app
        cur = app.custom_base or {k: C[k] for k, _ in THEME_ROLES}
        self.base = {k: cur.get(k, C[k]) for k, _ in THEME_ROLES}
        self.applied = None if app.theme != "Custom" else dict(self.base)
        self.role = "bg"
        self._apply_job = None
        w = self.win = tk.Frame(app, bg=C["bg"])
        w._solid = True
        app.page_bar(w, "✻ Theme editor", self.close)
        body = tk.Frame(w, bg=C["bg"], padx=24, pady=16)
        body.pack(side="top", fill="both", expand=True)
        tk.Label(body, text="Pick a colour on the left, then choose its new colour in the "
                            "middle. The preview on the right follows as you go; the player keeps "
                            "its theme until you press Apply theme.", font=(MONO, 10),
                 fg=C["dim"], bg=C["bg"], wraplength=1400, justify="left").grid(
            row=0, column=0, columnspan=4, sticky="w", pady=(0, 14))

        left = tk.Frame(body, bg=C["bg"])
        left.grid(row=1, column=0, sticky="nw", padx=(0, 30))
        heading(left, "COLOURS", "bg").grid(row=0, column=0, sticky="w", pady=(0, 6))
        self.rows = {}
        for i, (key, label) in enumerate(THEME_ROLES, 1):
            row = tk.Frame(left, bg=C["bg"], cursor="hand2", padx=6, pady=2)
            row.grid(row=i, column=0, sticky="we")
            sw = tk.Frame(row, width=38, height=20, bg=self.base[key], highlightthickness=1,
                          highlightbackground=C["line"])
            sw.pack(side="left", padx=(0, 10))
            lab = tk.Label(row, text=label.ljust(22), font=(MONO, 10), fg=C["fg"], bg=C["bg"])
            lab.pack(side="left")
            hexl = tk.Label(row, text=self.base[key], font=(MONO, 10), fg=C["dim"], bg=C["bg"])
            hexl.pack(side="left")
            for wd in (row, sw, lab, hexl):
                wd.bind("<Button-1>", lambda e, k=key: self.pick_role(k))
            self.rows[key] = (row, sw, lab, hexl)

        mid = tk.Frame(body, bg=C["bg"])
        mid.grid(row=1, column=1, sticky="n")
        self.role_lbl = heading(mid, "", "bg", size=11)
        self.role_lbl.grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 8))
        self.sq = tk.Canvas(mid, width=self.SQ, height=self.SQ, highlightthickness=1,
                            highlightbackground=C["line"], bg=C["bg"], cursor="crosshair")
        self.sq.grid(row=1, column=0)
        self.hue = tk.Canvas(mid, width=26, height=self.SQ, highlightthickness=1,
                             highlightbackground=C["line"], bg=C["bg"], cursor="sb_v_double_arrow")
        self.hue.grid(row=1, column=1, padx=(12, 0))
        hues = _hue_rgb(np.arange(self.SQ) / self.SQ)
        bar = (np.repeat(hues[:, None, :], 26, axis=1) * 255).astype(np.uint8)
        self._hue_img = _rgb_image(bar)
        self.hue.create_image(0, 0, anchor="nw", image=self._hue_img)
        self._hue_mark = self.hue.create_rectangle(0, 0, 27, 3, outline="#ffffff", width=2)
        self._sq_img_id = self.sq.create_image(0, 0, anchor="nw")
        self._sq_mark = self.sq.create_oval(0, 0, 10, 10, outline="#ffffff", width=2)
        for cv, fn in ((self.sq, self._sq_at), (self.hue, self._hue_at)):
            cv.bind("<Button-1>", fn)
            cv.bind("<B1-Motion>", fn)
            cv.bind("<ButtonRelease-1>", lambda e: self._commit())
        side = tk.Frame(mid, bg=C["bg"])
        side.grid(row=2, column=0, columnspan=2, sticky="w", pady=(12, 0))
        self.preview = tk.Frame(side, width=56, height=30, highlightthickness=1,
                                highlightbackground=C["line"])
        self.preview.pack(side="left", padx=(0, 12))
        self.entries = {}
        for key, label in (("hex", "Hex"), ("r", "R"), ("g", "G"), ("b", "B")):
            f = tk.Frame(side, bg=C["bg"])
            f.pack(side="left", padx=(0, 10))
            tk.Label(f, text=label + " ", font=(MONO, 10), fg=C["dim"],
                     bg=C["bg"]).pack(side="left")
            en = tk.Entry(f, width=8 if key == "hex" else 4, bd=0, bg=C["panel"], fg=C["fg"],
                          font=(MONO, 11),
                          insertbackground=C["claude"], highlightthickness=1,
                          highlightbackground=C["line"], highlightcolor=C["claude"])
            en.pack(side="left", ipady=4)
            en.bind("<Return>", lambda e: self._from_entries())
            en.bind("<FocusOut>", lambda e: self._from_entries())
            self.entries[key] = en

        right = tk.Frame(body, bg=C["bg"])
        right.grid(row=1, column=2, rowspan=2, sticky="nw", padx=(30, 0))
        heading(right, "FONT", "bg").pack(anchor="w")
        tk.Label(right, text="used by every theme;\nclick one to try it", font=(MONO, 9),
                 fg=C["dim"], bg=C["bg"], justify="left").pack(anchor="w", pady=(2, 6))
        app.font_picker(right, "bg", height=7).pack(anchor="w", fill="x")
        heading(right, "FONT SIZES", "bg").pack(anchor="w", pady=(16, 0))
        tk.Label(right, text="of each part of the player", font=(MONO, 9),
                 fg=C["dim"], bg=C["bg"], justify="left").pack(anchor="w", pady=(2, 6))
        self.size_vals = {}
        sizes = tk.Frame(right, bg=C["bg"])
        sizes.pack(anchor="w", fill="x")
        for i, (area, label, _) in enumerate(FONT_AREAS):
            tk.Label(sizes, text=label, font=(MONO, 10), fg=C["fg"], bg=C["bg"],
                     anchor="w").grid(row=i, column=0, sticky="w", pady=1)
            self._size_button(sizes, "-", lambda a=area: self.step_size(a, -1)).grid(
                row=i, column=1, padx=(12, 0), pady=1)
            val = tk.Label(sizes, text="", width=3, font=(MONO, 10, "bold"), fg=C["claude_hi"],
                           bg=C["bg"])
            val.grid(row=i, column=2, pady=1)
            for seq, d in (("<MouseWheel>", None), ("<Button-4>", 1), ("<Button-5>", -1)):
                val.bind(seq, lambda e, a=area, d=d: self.step_size(
                    a, d if d is not None else (1 if e.delta > 0 else -1)))
            self.size_vals[area] = val
            self._size_button(sizes, "+", lambda a=area: self.step_size(a, 1)).grid(
                row=i, column=3, pady=1)
        app.flat_button(right, "Default sizes", self.reset_sizes, size=9).pack(
            anchor="w", pady=(8, 0))
        self._show_sizes()

        pv = tk.Frame(body, bg=C["bg"])
        pv.grid(row=1, column=3, rowspan=2, sticky="nsew", padx=(30, 0))
        body.columnconfigure(3, weight=1)
        body.rowconfigure(2, weight=1)
        heading(pv, "PREVIEW", "bg").pack(anchor="w")
        tk.Label(pv, text="how the player will look (made-up songs)", font=(MONO, 9),
                 fg=C["dim"], bg=C["bg"], justify="left").pack(anchor="w", pady=(2, 6))
        self.player_preview = PlayerPreview(app, pv, 660, 600,     # the least it takes
                                            derive_palette(self.base))
        pp = self.player_preview
        path = app.background_path("Custom")       # the picture the Custom theme would get
        if path and Image is not None:
            try:
                pp.image = Image.open(path).convert("RGB")
                pp.image.thumbnail((BG_MAX_SIDE, BG_MAX_SIDE))
            except Exception:
                pp.image = None
        pp.dim = app.bg_dims.get("Custom", BG_DIM)
        pp.frame.pack(anchor="nw", fill="both", expand=True)

        btns = tk.Frame(body, bg=C["bg"])
        btns.grid(row=2, column=0, columnspan=2, sticky="nw", pady=(18, 0))
        heading(btns, "START FROM", "bg", size=9).grid(row=0, column=0, sticky="nw",
                                                      padx=(0, 6), pady=(4, 0))
        for i, name in enumerate(THEME_BASE):
            app.flat_button(btns, name, lambda n=name: self.load_base(n), size=9).grid(
                row=i // 5, column=1 + i % 5, sticky="we", padx=(6, 0), pady=(0, 6))
        self.apply_btn = app.flat_button(btns, "Apply theme", self.apply, "green", size=10)
        self.apply_btn.grid(row=9, column=0, columnspan=6, sticky="w", pady=(14, 0))
        self.pick_role("bg")
        self._commit(now=True)

    # font sizes
    def _size_button(self, parent, text, cmd):
        b = tk.Label(parent, text=text, width=2, font=(MONO, 10, "bold"), fg=title_ink("btn"),
                     bg=C["btn"], cursor="hand2", pady=1)
        _HEADINGS.append((b, "btn"))
        b.bind("<Enter>", lambda e: b.configure(bg=C["btn_hover"]))
        b.bind("<Leave>", lambda e: b.configure(bg=C["btn"]))
        b.bind("<ButtonRelease-1>", lambda e: cmd())
        return b

    def step_size(self, area, d):
        self.app.set_font_size(area, self.app.font_size(area) + d)
        self._show_sizes()

    def reset_sizes(self):
        for area, _, size in FONT_AREAS:
            self.app.set_font_size(area, size, save=False)
        self.app._save_settings()
        self._show_sizes()

    def _show_sizes(self):
        for area, val in self.size_vals.items():
            size = self.app.font_size(area)
            val.configure(text=str(size),
                          fg=C["claude_hi"] if size != FONT_DEFAULTS[area] else C["fg"])

    # colour state of the selected role
    def _hsv(self):
        c = self.base[self.role]
        r, g, b = (int(c[i:i + 2], 16) / 255 for i in (1, 3, 5))
        return self.cs.rgb_to_hsv(r, g, b)

    def pick_role(self, key):
        self.role = key
        for k, (row, sw, lab, hexl) in self.rows.items():
            on = k == key
            for wd in (row, lab, hexl):
                wd.configure(bg=C["cur_bg"] if on else C["bg"])
            lab.configure(fg=C["hi"] if on else C["fg"])
        self.role_lbl.configure(text=dict(THEME_ROLES)[key])
        h, s, v = self._hsv()
        self._draw_square(h)
        self._show()

    def _draw_square(self, h):
        n = self.SQ
        s = np.linspace(0, 1, n)[None, :, None]
        v = np.linspace(1, 0, n)[:, None, None]
        pure = _hue_rgb(np.array([h]))[0][None, None, :]
        img = (v * (1 - s + s * pure) * 255).astype(np.uint8)
        self._sq_img = _rgb_image(img)
        self.sq.itemconfigure(self._sq_img_id, image=self._sq_img)
        self.sq.tag_raise(self._sq_mark)

    def _show(self):
        c = self.base[self.role]
        h, s, v = self._hsv()
        x, y = s * (self.SQ - 1), (1 - v) * (self.SQ - 1)
        self.sq.coords(self._sq_mark, x - 5, y - 5, x + 5, y + 5)
        self.sq.itemconfigure(self._sq_mark, outline="#000000" if v > 0.6 and s < 0.4 else "#ffffff")
        hy = h * (self.SQ - 1)
        self.hue.coords(self._hue_mark, 0, hy - 2, 23, hy + 2)
        self.preview.configure(bg=c)
        vals = {"hex": c, "r": str(int(c[1:3], 16)), "g": str(int(c[3:5], 16)),
                "b": str(int(c[5:7], 16))}
        for k, en in self.entries.items():
            if self.win.focus_get() is not en:
                en.delete(0, "end")
                en.insert(0, vals[k])
        row, sw, lab, hexl = self.rows[self.role]
        sw.configure(bg=c)
        hexl.configure(text=c)

    def _set(self, h, s, v, redraw_square=False):
        r, g, b = self.cs.hsv_to_rgb(h % 1.0, max(0, min(1, s)), max(0, min(1, v)))
        self.base[self.role] = "#%02x%02x%02x" % (round(r * 255), round(g * 255), round(b * 255))
        self._hue_hint = h
        if redraw_square:
            self._draw_square(h)
        self._show()
        self._commit()

    def _sq_at(self, e):
        h = getattr(self, "_hue_hint", None)
        h = self._hsv()[0] if h is None else h
        self._set(h, e.x / (self.SQ - 1), 1 - e.y / (self.SQ - 1))

    def _hue_at(self, e):
        h, s, v = self._hsv()
        if s == 0:
            s = 1.0                         # a grey has no hue: show the new hue at once
        self._set(max(0, min(self.SQ - 1, e.y)) / self.SQ, s, v, redraw_square=True)

    def _from_entries(self):
        try:
            hx = self.entries["hex"].get().strip().lstrip("#")
            if len(hx) == 6 and int(hx, 16) >= 0 and "#" + hx.lower() != self.base[self.role]:
                c = "#" + hx.lower()
            else:
                r, g, b = (max(0, min(255, int(self.entries[k].get()))) for k in "rgb")
                c = "#%02x%02x%02x" % (r, g, b)
        except ValueError:
            return
        if c != self.base[self.role]:
            self.base[self.role] = c
            self._hue_hint = None
            self._draw_square(self._hsv()[0])
            self._show()
            self._commit()

    def load_base(self, name):
        self.base = dict(THEME_BASE[name])
        self._hue_hint = None
        for k in self.base:
            row, sw, lab, hexl = self.rows[k]
            sw.configure(bg=self.base[k])
            hexl.configure(text=self.base[k])
        self.pick_role(self.role)
        self._commit(now=True)

    def _commit(self, now=False):
        """Show the colours in the preview only (debounced while dragging)."""
        if self._apply_job:
            self.win.after_cancel(self._apply_job)
            self._apply_job = None
        if now:
            self.player_preview.set_palette(derive_palette(self.base))
            self._show_pending()
        else:
            self._apply_job = self.win.after(120, lambda: self._commit(now=True))

    def _pending(self):
        return self.applied != {k: v.lower() for k, v in self.base.items()}

    def _show_pending(self):
        if self.win.winfo_exists():
            self.apply_btn.configure(text="Apply theme" if self._pending() else "Applied",
                                     fg=C["green"] if self._pending() else C["dim"])

    def apply(self):
        """Make the edited colours the player's theme (Custom)."""
        if self._apply_job:
            self._commit(now=True)
        self.applied = {k: v.lower() for k, v in self.base.items()}
        self.app.apply_theme("Custom", dict(self.base))
        if self.win.winfo_exists():
            self.pick_role(self.role)
            self._show_pending()

    def close(self):
        """Go Back to Muzakk Player (asks about colours that were not applied)."""
        if self._apply_job:
            self._commit(now=True)
        if self._pending():
            if self.app.ask_yes_no("Theme editor", "Your colour changes are only in the "
                                   "preview. Apply them to the player?",
                                   yes="Apply theme", no="Discard"):
                self.apply()
        self.app.show_page("player")
        self.win.destroy()
        self.app.designer = None


# --------------------------------------------------------------------------- #
# Visualizers (3.4): a page in the window, or full screen, in the spirit of the
# XP-era media players: a black stage, the visualizer's name and the song fading
# in at the top, arrows to flip through them. The Engine keeps the last 4096
# frames it played (Engine.vis_frames); every frame the page turns them into a
# spectrum, levels and a beat pulse (VisData) and one of the VIS classes draws
# with plain Canvas items (no pixel pushing, so full screen stays smooth).
# --------------------------------------------------------------------------- #
def _hsv_hex(h, s=1.0, v=1.0):
    import colorsys
    r, g, b = colorsys.hsv_to_rgb(h % 1.0, max(0, min(1, s)), max(0, min(1, v)))
    return "#%02x%02x%02x" % (int(r * 255), int(g * 255), int(b * 255))


def _mix_hex(c1, c2, t):
    t = max(0.0, min(1.0, t))
    a = [int(c1[k:k + 2], 16) for k in (1, 3, 5)]
    b = [int(c2[k:k + 2], 16) for k in (1, 3, 5)]
    return "#%02x%02x%02x" % tuple(round(x + (y - x) * t) for x, y in zip(a, b))


class VisData:
    """What the visualizers draw from, refreshed once per frame."""
    BANDS = 64

    def __init__(self):
        self.wave = np.zeros((1024, 2), "float32")
        self.spec = np.zeros(self.BANDS)
        self.bass = self.mid = self.treble = self.level = 0.0
        self.beat = False
        self.pulse = 0.0                 # 1 on a beat, fades out
        self.t = 0.0
        self.frame = 0
        self._avg = 0.0
        self._last_beat = 0.0
        self._gain = 1.0
        self._edges = None
        self.win = np.hanning(2048).astype("float32")

    def update(self, frames, sr, dt):
        self.t += dt
        self.frame += 1
        mono = frames.mean(axis=1)
        self.wave = frames[-1024:]
        mag = np.abs(np.fft.rfft(mono[-2048:] * self.win))
        if self._edges is None or self._edges[0] != sr:
            f = np.fft.rfftfreq(2048, 1 / sr)
            edges = np.geomspace(35, min(16000, sr / 2 - 1), self.BANDS + 1)
            idx = np.searchsorted(f, edges)
            idx = np.maximum(idx, np.arange(len(idx)) + 1)        # at least one bin each
            self._edges = (sr, np.minimum(idx, len(f) - 1))
        idx = self._edges[1]
        bands = np.array([mag[idx[i]:max(idx[i] + 1, idx[i + 1])].max()
                          for i in range(self.BANDS)])
        db = 20 * np.log10(bands + 1e-6)
        v = np.clip((db + 10) / 55.0, 0, 1)                      # ~ -65 .. -10 dB
        up = v > self.spec
        self.spec = np.where(up, self.spec * 0.35 + v * 0.65, self.spec * 0.82 + v * 0.18)
        q = self.BANDS // 8
        self.bass = float(self.spec[:q].mean())
        self.mid = float(self.spec[q:5 * q].mean())
        self.treble = float(self.spec[5 * q:].mean())
        rms = float(np.sqrt((mono[-1024:] ** 2).mean()))
        self.level = min(1.0, rms * 3.0)
        e = float((bands[:q] ** 2).sum())
        self.beat = (e > self._avg * 1.6 and e > 1e-3 and self.t - self._last_beat > 0.18)
        self._avg = self._avg * 0.92 + e * 0.08
        if self.beat:
            self._last_beat = self.t
            self.pulse = 1.0
        else:
            self.pulse *= 0.86


# 3.5: three modifiers per visualizer, shown on the stage when the mouse moves:
# speed (how fast it animates), density (how much of it there is) and variance
# (extra shapes in contrasting colours). (key, label, min, max, default, log scale,
# accent colour). Changes are live; "save" keeps them for that visualizer.
VIS_MODS = [("speed", "speed", 0.25, 4.0, 1.0, True, "#4fd6e8"),
            ("density", "density", 0.25, 4.0, 1.0, True, "#ffb13d"),
            ("variance", "variance", 0.0, 1.0, 0.0, False, "#d36bff")]
VIS_MOD_KEYS = [m[0] for m in VIS_MODS]
VIS_MOD = {m[0]: m for m in VIS_MODS}
VIS_MOD_DEFAULTS = {m[0]: m[4] for m in VIS_MODS}


def vis_mod_clamp(key, v):
    _, _, lo, hi, dflt, log, _ = VIS_MOD[key]
    try:
        v = float(v)
    except (TypeError, ValueError):
        return dflt
    if v != v:                                  # NaN
        return dflt
    v = max(lo, min(hi, v))
    if log and abs(math.log(v)) < 0.04:         # a hair from 1x snaps to 1x
        v = 1.0
    return round(v, 3)


def vis_mod_frac(key, v):
    """Where a value sits on its slider, 0..1 (speed and density on a log scale,
    so 1x is in the middle)."""
    _, _, lo, hi, _, log, _ = VIS_MOD[key]
    if log:
        return math.log(v / lo) / math.log(hi / lo)
    return (v - lo) / (hi - lo)


def vis_mod_at(key, f):
    _, _, lo, hi, _, log, _ = VIS_MOD[key]
    f = max(0.0, min(1.0, f))
    return vis_mod_clamp(key, lo * (hi / lo) ** f if log else lo + (hi - lo) * f)


def vis_mod_text(key, v):
    return f"{round(v * 100)}%" if key == "variance" else f"{v:.2f}x"


class Vis:
    """One visualizer: build() makes its Canvas items for the stage size,
    draw(d) moves and colours them every frame. 3.5: self.t is the visualizer's
    own clock (it runs at the speed modifier; use it, not d.t), self.sp scales
    per-frame steps, self.dens and self.var are read in build() (a change rebuilds
    the visualizer unless live() says it follows that change itself)."""
    name = ""

    def __init__(self, cv, w, h, mods=None):
        self.cv, self.w, self.h = cv, w, h
        self.mods = dict(VIS_MOD_DEFAULTS, **(mods or {}))
        self.rng = random.Random(7)
        self.t = 0.0
        self.build()

    @property
    def sp(self):
        return self.mods["speed"]

    @property
    def dens(self):
        return self.mods["density"]

    @property
    def var(self):
        return self.mods["variance"]

    def n(self, base, lo, hi):
        """A count of things, scaled by the density modifier."""
        return int(max(lo, min(hi, round(base * self.dens))))

    def picks(self, n, frac):
        """About frac of range(n), spread evenly (the variance shapes)."""
        k = int(round(n * frac))
        if k <= 0:
            return []
        return sorted({int(round(x)) for x in np.linspace(0, n - 1, k)})

    def live(self, key):
        """True when the visualizer follows a changed modifier without a rebuild."""
        return False

    def build(self):
        pass

    def draw(self, d):
        pass


class VisBars(Vis):
    name = "Spectrum Bars"

    def build(self):
        self.N = N = self.n(48, 12, 128)
        cv = self.cv
        self.bars = [cv.create_rectangle(0, 0, 0, 0, width=0) for _ in range(N)]
        self.caps = [cv.create_rectangle(0, 0, 0, 0, width=0, fill="#ffffff") for _ in range(N)]
        self.refl = [cv.create_rectangle(0, 0, 0, 0, width=0) for _ in range(N)]
        self.peak = np.zeros(N)
        self.vals = np.zeros(N)
        # variance: bars hanging from the top and a line over the peaks, in the
        # opposite colours
        self.hang = {i: cv.create_rectangle(0, 0, 0, 0, width=0) for i in self.picks(N, self.var)}
        self.contour = (cv.create_line(0, 0, 1, 1, width=1 + 2 * self.var, smooth=True)
                        if self.var > 0 else None)

    def draw(self, d):
        w, h = self.w, self.h
        base = h * 0.78
        bw = w / self.N
        vals = np.interp(np.linspace(0, VisData.BANDS - 1, self.N), np.arange(VisData.BANDS), d.spec)
        self.vals += (vals - self.vals) * min(1.0, 0.25 + 0.75 * self.sp)
        vals = self.vals
        self.peak = np.maximum(self.peak - 0.012 * self.sp, vals)
        line = []
        for i, v in enumerate(vals):
            x0, x1 = i * bw + bw * 0.12, (i + 1) * bw - bw * 0.12
            top = base - v * h * 0.7
            col = _hsv_hex(0.33 - 0.33 * v, 0.9, 0.55 + 0.45 * v)
            self.cv.coords(self.bars[i], x0, top, x1, base)
            self.cv.itemconfigure(self.bars[i], fill=col)
            pk = base - self.peak[i] * h * 0.7
            self.cv.coords(self.caps[i], x0, pk - 4, x1, pk)
            self.cv.coords(self.refl[i], x0, base + 3, x1, base + 3 + v * h * 0.16)
            self.cv.itemconfigure(self.refl[i], fill=_mix_hex(col, "#000000", 0.72))
            if i in self.hang:
                hb = v * h * (0.15 + 0.25 * self.var)
                self.cv.coords(self.hang[i], x0, 0, x1, hb)
                self.cv.itemconfigure(self.hang[i], fill=_hsv_hex(0.83 - 0.33 * v + 0.05 * math.sin(self.t),
                                                                  0.85, 0.45 + 0.55 * v))
            line += [(x0 + x1) / 2, pk - 10]
        if self.contour is not None and len(line) >= 4:
            self.cv.coords(self.contour, *line)
            self.cv.itemconfigure(self.contour, fill=_hsv_hex(0.6 + self.t * 0.05, 0.7, 1.0))


class VisScope(Vis):
    name = "Oscilloscope"

    def build(self):
        k = self.n(3, 2, 8)
        self.trails = [self.cv.create_line(0, 0, 1, 1, width=float(w_))
                       for w_ in np.linspace(6, 1.5, k)]
        self.extra = [self.cv.create_line(0, 0, 1, 1, width=2) for _ in range(round(self.var * 4))]
        self.hist = []

    def draw(self, d):
        w, h = self.w, self.h
        win = int(max(128, min(1024, 512 / self.sp)))     # faster: a shorter, busier window
        y = d.wave[-win:].mean(axis=1)
        xs = np.linspace(0, w, len(y))
        ys = h / 2 - y * h * 0.42 * (1 + d.pulse * 0.5)
        pts = np.column_stack([xs, ys]).ravel().tolist()
        self.hist = ([pts] + self.hist)[:len(self.trails)]
        hue = self.t * 0.05 + d.treble * 0.3
        n = len(self.trails)
        for k, item in enumerate(reversed(self.trails)):
            p = self.hist[min(k, len(self.hist) - 1)]
            self.cv.coords(item, *p)
            self.cv.itemconfigure(item, fill=_hsv_hex(hue + k * 0.05, 0.8, 1.0 - k / n * 0.9))
        for j, item in enumerate(self.extra):         # variance: each channel on its own
            ch = d.wave[-win:, j % 2]
            off = (j // 2 + 1) * h * 0.16 * (1 if j % 2 == 0 else -1)
            ys2 = h / 2 + off - ch * h * 0.28 * (1 if j % 2 == 0 else -1)
            self.cv.coords(item, *np.column_stack([xs, ys2]).ravel().tolist())
            self.cv.itemconfigure(item, fill=_hsv_hex(hue + 0.5 + j * 0.08, 0.85, 0.9))


class VisAmbience(Vis):
    name = "Ambience Swirl"

    def build(self):
        self.N = self.n(28, 8, 96)
        self.dots = [[self.cv.create_oval(0, 0, 0, 0, width=0) for _ in range(self.N)]
                     for _ in range(3)]
        self.extra = [self.cv.create_oval(0, 0, 0, 0, width=0)
                      for _ in range(round(self.N * self.var))]
        self.ang = 0.0

    def draw(self, d):
        w, h = self.w, self.h
        cx, cy = w / 2, h / 2
        self.ang += (0.02 + d.bass * 0.08 + d.pulse * 0.05) * self.sp
        m = min(w, h)
        r0 = m * 0.08
        for layer in range(3):
            a0 = self.ang - layer * 0.18
            for i in range(self.N):
                v = d.spec[(i * VisData.BANDS) // self.N]
                a = a0 + i * (2 * math.pi / self.N) * (2 if layer == 1 else 1)
                rad = r0 + m * (0.12 + 0.3 * v + 0.05 * math.sin(self.t * 2 + i))
                x, y = cx + math.cos(a) * rad, cy + math.sin(a * (1.0 + 0.2 * layer)) * rad * 0.8
                s = 3 + v * 22 * (1 - layer * 0.3) + d.pulse * 8
                item = self.dots[layer][i]
                self.cv.coords(item, x - s, y - s, x + s, y + s)
                self.cv.itemconfigure(item, fill=_hsv_hex(self.t * 0.03 + i / self.N * 0.5 + layer * 0.1,
                                                          0.75, (1 - layer * 0.3) * (0.4 + 0.6 * v)))
        n = len(self.extra)
        for i, item in enumerate(self.extra):          # variance: a ring turning the other way
            v = d.spec[(i * VisData.BANDS) // max(1, n)]
            a = -self.ang * 1.4 + i * 2 * math.pi / n
            rad = m * (0.38 + 0.08 * v + 0.03 * math.sin(self.t * 3 + i))
            x, y = cx + math.cos(a) * rad, cy + math.sin(a) * rad * 0.8
            s = 2 + v * 10 + d.pulse * 4
            self.cv.coords(item, x - s, y - s, x + s, y + s)
            self.cv.itemconfigure(item, fill=_hsv_hex(self.t * 0.03 + 0.5 + i / n * 0.3, 0.9,
                                                      0.5 + 0.5 * v))


class VisTunnel(Vis):
    name = "Warp Tunnel"

    def build(self):
        self.N = self.n(18, 6, 48)
        self.rings = [self.cv.create_polygon(0, 0, 0, 0, fill="", width=2) for _ in range(self.N)]
        self.extra = [self.cv.create_polygon(0, 0, 0, 0, fill="", width=2)
                      for _ in range(round(self.N * self.var * 0.7))]
        self.z = 0.0

    def _ring(self, item, z, sides, rot, cx, cy, d, hue):
        w, h = self.w, self.h
        r = (z ** 2.2) * max(w, h) * 0.9 + 4
        pts = []
        for k in range(sides):
            a = rot + k * 2 * math.pi / sides
            pts += [cx + math.cos(a) * r, cy + math.sin(a) * r]
        self.cv.coords(item, *pts)
        v = d.spec[int(z * (VisData.BANDS - 1))]
        self.cv.itemconfigure(item, outline=_hsv_hex(hue + z * 0.4, 0.8,
                                                     0.2 + 0.8 * z * (0.5 + 0.5 * v)),
                              width=1 + z * 4 + d.pulse * 3)

    def draw(self, d):
        w, h = self.w, self.h
        self.z = (self.z + (0.01 + d.bass * 0.05 + d.pulse * 0.03) * self.sp) % 1.0
        cx = w / 2 + math.sin(self.t * 0.7) * w * 0.08 * d.mid
        cy = h / 2 + math.cos(self.t * 0.5) * h * 0.08 * d.mid
        for i, item in enumerate(self.rings):
            z = ((i / self.N) + self.z) % 1.0
            self._ring(item, z, 6, self.t * 0.4 + z * 2.0, cx, cy, d, 0.55 + self.t * 0.02)
        n = len(self.extra)
        for i, item in enumerate(self.extra):          # variance: squares spinning the other way
            z = ((i + 0.5) / n + self.z) % 1.0
            self._ring(item, z, 4, -self.t * 0.6 - z * 2.5, cx, cy, d, 0.05 + self.t * 0.02)


class VisStars(Vis):
    name = "Starfield"

    def build(self):
        self.N = self.n(220, 40, 900)
        r = self.rng
        self.stars = [[r.uniform(-1, 1), r.uniform(-1, 1), r.uniform(0.05, 1)]
                      for _ in range(self.N)]
        self.items = [self.cv.create_line(0, 0, 1, 1, fill="#ffffff") for _ in range(self.N)]
        odd = set(self.picks(self.N, self.var * 0.6))  # variance: stars in other colours
        self.odd = [i in odd for i in range(self.N)]
        self.flash = self.cv.create_rectangle(0, 0, self.w, self.h, width=0, fill="")
        self.cv.tag_lower(self.flash)

    def draw(self, d):
        w, h = self.w, self.h
        cx, cy = w / 2, h / 2
        sp = (0.006 + d.bass * 0.04 + d.pulse * 0.03) * self.sp
        base = 0.6 - d.treble * 0.5
        for s, item, odd in zip(self.stars, self.items, self.odd):
            oz = s[2]
            s[2] -= sp
            if s[2] <= 0.02:
                s[0], s[1], s[2] = self.rng.uniform(-1, 1), self.rng.uniform(-1, 1), 1.0
                oz = s[2]
            x0, y0 = cx + s[0] / oz * cx * 0.5, cy + s[1] / oz * cy * 0.5
            x1, y1 = cx + s[0] / s[2] * cx * 0.5, cy + s[1] / s[2] * cy * 0.5
            b = 1 - s[2]
            self.cv.coords(item, x0, y0, x1, y1)
            if odd:
                self.cv.itemconfigure(item, width=1.5 + b * 4,
                                      fill=_hsv_hex(base + 0.5 + s[0] * 0.15, 0.85, 0.4 + 0.6 * b))
            else:
                self.cv.itemconfigure(item, width=1 + b * 3,
                                      fill=_hsv_hex(base, 0.3 + d.pulse * 0.4, 0.3 + 0.7 * b))
        self.cv.itemconfigure(self.flash, fill=_mix_hex("#000000", "#1a2a55", d.pulse * 0.8)
                              if d.pulse > 0.1 else "")


class VisRadial(Vis):
    name = "Radial Spectrum"

    def build(self):
        self.N = 2 * self.n(48, 12, 128)
        self.core = self.cv.create_oval(0, 0, 0, 0, width=3)
        self.lines = [self.cv.create_line(0, 0, 1, 1, width=3, capstyle="round")
                      for _ in range(self.N)]
        self.inner = {i: self.cv.create_line(0, 0, 1, 1, width=2, capstyle="round")
                      for i in self.picks(self.N, self.var)}

    def draw(self, d):
        w, h = self.w, self.h
        cx, cy = w / 2, h / 2
        m = min(w, h)
        r0 = m * (0.13 + 0.06 * d.bass + 0.03 * d.pulse)
        self.cv.coords(self.core, cx - r0, cy - r0, cx + r0, cy + r0)
        self.cv.itemconfigure(self.core, outline=_hsv_hex(self.t * 0.05, 0.6, 0.6 + 0.4 * d.pulse))
        half = self.N // 2
        lw = max(2, m / self.N * 1.6)
        for i, item in enumerate(self.lines):
            k = i if i < half else self.N - 1 - i
            v = d.spec[int(k / half * (VisData.BANDS - 1))]
            a = self.t * 0.15 + i * 2 * math.pi / self.N
            ca, sa = math.cos(a), math.sin(a)
            r1 = r0 + 4 + v * m * 0.32
            self.cv.coords(item, cx + ca * (r0 + 4), cy + sa * (r0 + 4), cx + ca * r1, cy + sa * r1)
            self.cv.itemconfigure(item, fill=_hsv_hex(self.t * 0.05 + k / half * 0.6, 0.85, 0.4 + 0.6 * v),
                                  width=lw)
            if i in self.inner:                         # variance: spikes into the core
                r2 = max(2.0, r0 - 4 - v * r0 * 0.85)
                self.cv.coords(self.inner[i], cx + ca * (r0 - 4), cy + sa * (r0 - 4),
                               cx + ca * r2, cy + sa * r2)
                self.cv.itemconfigure(self.inner[i], width=max(1.5, lw * 0.6),
                                      fill=_hsv_hex(self.t * 0.05 + k / half * 0.6 + 0.5, 0.9,
                                                    0.5 + 0.5 * v))


class VisFire(Vis):
    name = "Fire Waves"
    COLS = ("#7a0d05", "#d83a0a", "#ff9a1f", "#fff070")
    COLD = ("#0b1f6e", "#1f6bd8", "#7fd0ff")

    def build(self):
        self.pts_n = self.n(40, 12, 120)
        # variance: blue flames behind the fire, a little taller, out of step with it
        self.cold = [self.cv.create_polygon(0, 0, 0, 0, width=0, smooth=True, fill=c)
                     for c in self.COLD[:round(self.var * 3)]]
        self.polys = [self.cv.create_polygon(0, 0, 0, 0, width=0, smooth=True, fill=c)
                      for c in self.COLS]

    def draw(self, d):
        w, h = self.w, self.h
        n = self.pts_n
        vals = np.interp(np.linspace(0, VisData.BANDS - 1, n), np.arange(VisData.BANDS), d.spec)
        full = np.concatenate([vals[::-1], vals])                   # mirrored around the middle
        xs = np.linspace(0, w, len(full))
        for k, item in enumerate(self.polys):
            sc = (1.0 - k * 0.22) * (1 + d.pulse * 0.25)
            wob = np.sin(xs / w * 12 + self.t * (3 + k)) * h * 0.015 * (k + 1)
            top = h - (full * h * 0.75 * sc + h * 0.04) + wob
            pts = [0, h] + np.column_stack([xs, top]).ravel().tolist() + [w, h]
            self.cv.coords(item, *pts)
        for k, item in enumerate(self.cold):
            sc = (1.15 - k * 0.2) * (1 + d.pulse * 0.3)
            wob = np.cos(xs / w * 17 - self.t * (2.5 + k)) * h * 0.03 * (k + 1)
            top = h - (full[::-1] * h * 0.75 * sc + h * 0.08) + wob
            pts = [0, h] + np.column_stack([xs, top]).ravel().tolist() + [w, h]
            self.cv.coords(item, *pts)


class VisParticles(Vis):
    name = "Particle Fountain"

    def build(self):
        self.N = self.n(260, 60, 1000)
        self.p = []
        self.items = [self.cv.create_oval(-9, -9, -9, -9, width=0) for _ in range(self.N)]
        self.free = list(range(self.N))

    def draw(self, d):
        w, h = self.w, self.h
        r, sp = self.rng, self.sp
        emit = int((2 + d.level * 10 + (40 if d.beat else 0)) * self.dens * min(2.0, sp))
        for _ in range(emit):
            if not self.free:
                break
            i = self.free.pop()
            if r.random() < self.var:                   # variance: side fountains, other colours
                side = r.choice((-1, 1))
                x = w / 2 + side * w * 0.36
                a = -math.pi / 2 - side * (0.35 + r.uniform(0, 0.3))
                hue = (self.t * 0.05 + 0.5 + r.uniform(0, 0.15)) % 1.0
            else:
                x = w / 2 + r.uniform(-w * 0.05, w * 0.05)
                a = -math.pi / 2 + r.uniform(-0.6, 0.6) * (1 + d.treble)
                hue = (self.t * 0.05 + r.uniform(0, 0.25)) % 1.0
            v = h * (0.012 + 0.02 * d.bass + r.uniform(0, 0.012) + (0.012 if d.beat else 0))
            self.p.append([i, x, h * 0.95, math.cos(a) * v, math.sin(a) * v, hue, 1.0])
        g = h * 0.0009 * sp * sp
        keep = []
        for q in self.p:
            q[1] += q[3] * sp
            q[2] += q[4] * sp
            q[4] += g / max(sp, 1e-3)
            q[6] -= 0.012 * sp
            if q[6] <= 0 or q[2] > h + 10:
                self.cv.coords(self.items[q[0]], -9, -9, -9, -9)
                self.free.append(q[0])
                continue
            s = 2 + 5 * q[6]
            self.cv.coords(self.items[q[0]], q[1] - s, q[2] - s, q[1] + s, q[2] + s)
            self.cv.itemconfigure(self.items[q[0]], fill=_hsv_hex(q[5], 0.7, q[6]))
            keep.append(q)
        self.p = keep


class VisLissajous(Vis):
    name = "Stereo Lissajous"

    def build(self):
        self.samples = self.n(600, 150, 1024)
        self.lines = [self.cv.create_line(0, 0, 1, 1, width=wd, smooth=True) for wd in (5, 2)]
        self.extra = [self.cv.create_line(0, 0, 1, 1, width=2, smooth=True)
                      for _ in range(round(self.var * 3))]

    def draw(self, d):
        w, h = self.w, self.h
        s = d.wave[-self.samples:]
        mid, side = (s[:, 0] + s[:, 1]) / 2, (s[:, 0] - s[:, 1]) / 2
        m = min(w, h) * 0.45 * (1 + d.pulse * 0.3)
        hue = 0.45 + d.treble * 0.4 + self.t * 0.02
        for j, item in enumerate([None, None] + self.extra):
            rot = self.t * 0.2 + j * 0.0 if j < 2 else -self.t * 0.3 + (j - 1) * math.pi / 4
            sc = m if j < 2 else m * (0.85 ** (j - 1))
            x = side * 2.2 * math.cos(rot) - mid * math.sin(rot)
            y = side * 2.2 * math.sin(rot) + mid * math.cos(rot)
            pts = np.column_stack([w / 2 + x * sc, h / 2 - y * sc]).ravel().tolist()
            if j < 2:
                self.cv.coords(self.lines[j], *pts)
                self.cv.itemconfigure(self.lines[j], fill=_hsv_hex(hue, 0.9 - j * 0.5, 0.5 + 0.5 * j))
            else:                                       # variance: turned copies, other colours
                self.cv.coords(item, *pts)
                self.cv.itemconfigure(item, fill=_hsv_hex(hue + 0.5 + (j - 2) * 0.1, 0.85, 0.85))


class VisGlitch(Vis):
    """Glitch Art (3.4, made calm at the owner's request): green Japanese characters
    falling in columns like digital rain. The characters stay where they land and fade
    out behind each falling head; a few flicker to other characters. The music only
    nudges it: the rain speeds up a little with the level and the heads brighten on
    the beat. 3.5: density makes the characters smaller (more of them), variance
    turns some columns into other colours."""
    name = "Glitch Art"
    KANA = "ｦｱｳｴｵｶｷｹｺｻｼｽｾｿﾀﾂﾃﾅﾆﾇﾈﾊﾋﾎﾏﾐﾑﾒﾓﾔﾕﾗﾘﾜ"
    PLAIN = "0123456789Z:.=*+-<>|"
    FONTS = ("Noto Sans Mono CJK JP", "Noto Sans CJK JP", "MS Gothic", "Yu Gothic",
             "Meiryo", "Source Han Sans JP", "IPAGothic", "TakaoGothic", "VL Gothic")
    TRAIL = 18
    CONTRAST = ("#ff3df0", "#3df0ff", "#ffb13d", "#ff4d6a", "#9d7bff")

    def _trail(self, head, body, dark):
        return [_mix_hex(head, "#ffffff", 0.8), head] + [
            _mix_hex(dark, body, (1 - k / (self.TRAIL - 1)) ** 1.4) for k in range(2, self.TRAIL)]

    def build(self):
        fams = set(tkfont.families(self.cv))
        fam = next((f for f in self.FONTS if f in fams), None)
        # no Japanese font: digits and symbols only, so nothing shows as a box
        self.chars = (self.KANA + self.PLAIN) if fam else self.PLAIN
        self.fs = fs = max(9, int(max(14, self.h / 38) / math.sqrt(self.dens)))
        font = (fam or MONO, -fs)               # negative = pixels
        self.cw = cw = max(7, int(fs * 1.1))
        self.rows = int(self.h / fs) + 1
        n = max(4, int(self.w / cw))
        # rank 0 is the head (near white), then greens fading into the dark
        self.cols_hex = ["#d6ffe0", "#8dffa8"] + [
            _mix_hex("#00160a", "#22e05a", (1 - k / (self.TRAIL - 1)) ** 1.4)
            for k in range(2, self.TRAIL)]
        self.col = []
        r = self.rng
        odd = set(self.picks(n, self.var * 0.5))
        r2 = random.Random(11)
        for i in range(n):
            tag = f"rain{i}"
            x = i * cw + cw // 2
            row = -r.randint(0, self.rows)
            if i in odd:
                c = r2.choice(self.CONTRAST)
                pal = self._trail(c, c, "#05030a")
                head_tags = (tag,)
            else:
                pal, head_tags = self.cols_hex, (tag, "rainhead")
            items = [self.cv.create_text(x, (row - k) * fs, text=r.choice(self.chars), font=font,
                                         fill=pal[k], anchor="n",
                                         tags=head_tags if k == 0 else (tag,))
                     for k in range(self.TRAIL)]
            self.col.append({"tag": tag, "items": items, "row": row,
                             "period": r.uniform(2.5, 6.5), "t": r.uniform(0, 6)})
        self.head = self.cols_hex[0]

    def draw(self, d):
        r, fs, cv = self.rng, self.fs, self.cv
        speed = (1.0 + 0.5 * d.level + 0.25 * d.pulse) * self.sp
        for c in self.col:
            c["t"] += speed
            steps = 0
            while c["t"] >= c["period"] and steps < 4:
                c["t"] -= c["period"]
                steps += 1
                self._step(c)
            if steps == 4:
                c["t"] = 0.0
        for _ in range(3):                                  # a little flicker
            c = r.choice(self.col)
            cv.itemconfigure(r.choice(c["items"][2:]), text=r.choice(self.chars))
        head = _mix_hex(self.cols_hex[0], "#ffffff", min(1.0, d.pulse * 0.8))
        if head != self.head:
            self.head = head
            cv.itemconfigure("rainhead", fill=head)

    def _step(self, c):
        r, fs, cv = self.rng, self.fs, self.cv
        items = c["items"]
        # one cell down: every character keeps its place on screen (item k takes the
        # character item k-1 had), the head writes a new one, the last one fades out
        texts = [cv.itemcget(it, "text") for it in items]
        cv.move(c["tag"], 0, fs)
        c["row"] += 1
        cv.itemconfigure(items[0], text=r.choice(self.chars))
        for k in range(1, len(items)):
            cv.itemconfigure(items[k], text=texts[k - 1])
        if c["row"] - self.TRAIL > self.rows:          # gone: start again above the top
            new = -r.randint(0, self.rows // 2)
            cv.move(c["tag"], 0, (new - c["row"]) * fs)
            c["row"] = new
            c["period"] = r.uniform(2.5, 6.5)


class VisHacker(Vis):
    """Hacker Terminal (3.5): a fake hacking screen that types itself, in the spirit
    of hackertyper: kernel-style C, Python, shell sessions, hex dumps and boot logs
    made up from word lists, typed a few characters at a time (faster when the music
    is loud). Text that scrolls off the top is deleted, so it can run for hours
    without growing. Speed: typing speed; density: smaller text (more of it);
    variance: from green-on-black to the colours of a code website."""
    name = "Hacker Terminal"
    GREEN = {"plain": "#33ff66", "kw": "#5dff85", "type": "#5dff85", "fn": "#8dffa8",
             "str": "#a8ffbf", "num": "#5dff85", "com": "#1c8f3c", "op": "#33ff66",
             "pre": "#5dff85", "prompt": "#8dffa8", "ok": "#5dff85", "warn": "#8dffa8",
             "addr": "#1fbf4f"}
    CODE = {"plain": "#c9d1d9", "kw": "#ff7b72", "type": "#ffa657", "fn": "#d2a8ff",
            "str": "#a5d6ff", "num": "#79c0ff", "com": "#8b949e", "op": "#ff7b72",
            "pre": "#ffa198", "prompt": "#7ee787", "ok": "#7ee787", "warn": "#f2cc60",
            "addr": "#6e7681"}
    C_KW = {"if", "else", "for", "while", "return", "static", "const", "struct", "goto",
            "break", "continue", "switch", "case", "default", "sizeof", "inline", "volatile",
            "extern", "unsigned", "signed", "enum", "union", "do"}
    C_TYPES = {"int", "long", "char", "void", "bool", "u8", "u16", "u32", "u64", "size_t",
               "ssize_t", "uint8_t", "uint32_t", "uint64_t", "dma_addr_t", "pid_t", "loff_t"}
    PY_KW = {"def", "class", "return", "if", "elif", "else", "for", "in", "import", "from",
             "as", "with", "try", "except", "raise", "yield", "lambda", "not", "and", "or",
             "None", "True", "False", "self", "pass", "while", "await", "async", "is"}
    SH_KW = {"sudo", "cd", "ls", "cat", "grep", "ssh", "nmap", "curl", "chmod", "echo",
             "export", "make", "gcc", "tar", "git", "dd", "mount", "openssl", "nc", "ping"}
    TOKEN = re.compile(r'(//.*|/\*.*?\*/|#.*)|("(?:[^"\\]|\\.)*"|\'[^\']*\')|'
                       r'(\b0x[0-9a-fA-F]+\b|\b\d+(?:\.\d+)?\b)|([A-Za-z_]\w*)|(\s+)|(.)')
    WORDS = ("buf", "skb", "dev", "ctx", "node", "page", "inode", "sock", "frame", "queue",
             "chan", "key", "hash", "slot", "irq", "ring", "desc", "vma", "task", "bio",
             "packet", "cipher", "token", "payload", "nonce", "port", "shell", "kern", "mux")
    VERBS = ("alloc", "free", "init", "flush", "map", "unmap", "probe", "parse", "sync",
             "attach", "detach", "encrypt", "decrypt", "inject", "spawn", "scan", "patch",
             "resolve", "bind", "hook", "dump", "verify", "commit", "seed", "pack")

    def build(self):
        self.fs = fs = max(9, int(max(13, self.h / 36) / math.sqrt(self.dens)))
        self.font = tkfont.Font(family=MONO, size=-fs)
        self.cw = max(5, self.font.measure("0"))
        self.lh = self.font.metrics("linespace") + 1
        self.pad = 18
        self.cols = max(20, int((self.w - 2 * self.pad) / self.cw))
        self.rows = max(4, int((self.h - 2 * self.pad) / self.lh))
        self.lines = [[]]                       # canvas items, one list per screen line
        self.row = self.col = 0
        self.pending = []                       # [kind, text] still to type on this line
        self.item = None                        # the item being typed into
        self.budget = 0.0
        self.gen = self._source()
        self.cursor = self.cv.create_rectangle(0, 0, 0, 0, width=0, tags=("hk",))
        self._typed = 0.0
        self.recolor()

    def live(self, key):
        if key == "variance":
            self.recolor()
            return True
        return False

    def ink(self, kind):
        return _mix_hex(self.GREEN.get(kind, "#33ff66"), self.CODE.get(kind, "#c9d1d9"), self.var)

    def recolor(self):
        for kind in self.GREEN:
            self.cv.itemconfigure("hk_" + kind, fill=self.ink(kind))
        self.cv.itemconfigure(self.cursor, fill=self.ink("plain"))

    # -- typing -- #
    def draw(self, d):
        cps = 55 * self.sp * (0.45 + 1.1 * d.level + 0.6 * d.pulse)
        self.budget += cps / 30.0
        n = min(int(self.budget), 600)
        self.budget -= n
        if n:
            self._typed = self.t
        for _ in range(n):
            self._type_one()
        x, y = self.pad + self.col * self.cw, self.pad + self.row * self.lh
        on = self.t - self._typed < 0.3 * self.sp or int(self.t * 2.2) % 2 == 0
        self.cv.coords(self.cursor, x, y + 1, x + self.cw, y + self.lh - 1)
        self.cv.itemconfigure(self.cursor, state="normal" if on else "hidden")

    def _type_one(self):
        while not self.pending:                 # a new line of made-up code
            self._newline()
            self.pending = [[k, t] for k, t in next(self.gen)]
        tok = self.pending[0]
        kind, text = tok
        if text.isspace():                      # indentation and gaps appear at once
            self.col += len(text)
            self.pending.pop(0)
            self.item = None
            if self.col >= self.cols:
                self._newline()
            return
        if self.col >= self.cols:               # soft wrap
            self._newline()
        if self.item is None:
            self.item = self.cv.create_text(self.pad + self.col * self.cw, self.pad + self.row * self.lh,
                                            anchor="nw", text="", font=self.font,
                                            fill=self.ink(kind), tags=("hk", "hk_" + kind))
            self.lines[-1].append(self.item)
        self.cv.itemconfigure(self.item, text=self.cv.itemcget(self.item, "text") + text[0])
        self.col += 1
        tok[1] = text[1:]
        if not tok[1]:
            self.pending.pop(0)
            self.item = None
        elif self.col >= self.cols:
            self.item = None

    def _newline(self):
        self.item = None
        self.col = 0
        self.row += 1
        self.lines.append([])
        if self.row >= self.rows:               # scroll: the top line is deleted for good
            self.cv.move("hk", 0, -self.lh)
            for it in self.lines.pop(0):
                self.cv.delete(it)
            self.row = self.rows - 1

    # -- made-up code -- #
    def _tok(self, line, lang):
        out, parts = [], self.TOKEN.findall(line)
        kws = self.C_KW if lang == "c" else self.PY_KW if lang == "py" else self.SH_KW
        types = self.C_TYPES if lang == "c" else set()
        for i, (com, st, num, ident, sp, op) in enumerate(parts):
            if com:
                out.append(("pre" if lang == "c" and com.startswith("#") else "com", com))
            elif st:
                out.append(("str", st))
            elif num:
                out.append(("num", num))
            elif ident:
                nxt = next((p for p in parts[i + 1:] if not p[4]), None)
                kind = ("kw" if ident in kws else "type" if ident in types else
                        "fn" if nxt is not None and nxt[5] == "(" else "plain")
                out.append((kind, ident))
            elif sp:
                out.append(("plain", sp))
            else:
                out.append(("op", op))
        return out

    def _w(self):
        return self.rng.choice(self.WORDS)

    def _fn(self):
        r = self.rng
        return f"{r.choice(('', 'sys_', '__', 'do_', 'nf_', 'crypto_', 'mx_'))}{self._w()}_{r.choice(self.VERBS)}"

    def _hex(self, n=8):
        return "0x" + "".join(self.rng.choice("0123456789abcdef") for _ in range(n))

    def _c_stmt(self, ind):
        r, w, f = self.rng, self._w, self._fn
        p = " " * ind
        return r.choice((
            f"{p}{w()}->{w()} = {f()}({w()}, {r.randint(0, 4096)});",
            f"{p}if (unlikely(!{w()}))",
            f"{p}    return -E{r.choice(('INVAL', 'NOMEM', 'BUSY', 'AGAIN', 'PERM', 'IO'))};",
            f"{p}spin_lock_irqsave(&{w()}->lock, flags);",
            f"{p}spin_unlock_irqrestore(&{w()}->lock, flags);",
            f"{p}memcpy({w()}->data, {w()}, sizeof(struct {w()}_{w()}));",
            f"{p}ret = {f()}(&{w()}, {self._hex(4)}, GFP_KERNEL);",
            f"{p}{w()}[i] ^= {self._hex(2)} << (i % {r.choice((4, 8, 16))});",
            f"{p}list_for_each_entry({w()}, &{w()}->list, node) {{",
            f"{p}}}",
            f"{p}atomic_inc(&{w()}->refcount);",
            f"{p}/* {r.choice(('TODO', 'XXX', 'FIXME', 'NOTE'))}: {w()} may race with {f()} */",
            f"{p}pr_debug(\"{w()}: {r.choice(('mapped', 'flushed', 'bound', 'patched'))} %p\\n\", {w()});",
            f"{p}goto out_{r.choice(self.VERBS)};",
            f"{p}{r.choice(sorted(self.C_TYPES))} {w()}_{w()} = {r.randint(0, 255)};",
        ))

    def _c_block(self):
        r, w = self.rng, self._w
        yield f"/*"
        yield f" * {self._fn()}() - {r.choice(self.VERBS)} the {w()} {r.choice(('table', 'cache', 'ring', 'tree', 'map'))}"
        yield f" */"
        if r.random() < 0.3:
            yield f"#include <linux/{w()}.h>"
            yield f"#define {w().upper()}_{w().upper()}_MAX {self._hex(4)}"
            yield ""
        yield (f"static {r.choice(('int', 'long', 'void', 'ssize_t', 'bool'))} "
               f"{self._fn()}(struct {w()} *{w()}, unsigned long flags)")
        yield "{"
        yield f"    int i, ret = 0;"
        for _ in range(r.randint(3, 8)):
            if r.random() < 0.25:
                yield f"    for (i = 0; i < {w().upper()}_MAX; i++) {{"
                for _ in range(r.randint(1, 3)):
                    yield self._c_stmt(8)
                yield "    }"
            else:
                yield self._c_stmt(4)
        yield f"out_{r.choice(self.VERBS)}:"
        yield "    return ret;"
        yield "}"
        yield ""

    def _py_block(self):
        r, w = self.rng, self._w
        yield f"class {w().capitalize()}{r.choice(('Daemon', 'Probe', 'Cipher', 'Relay', 'Agent'))}:"
        yield f"    def {r.choice(self.VERBS)}(self, {w()}, {w()}=None):"
        for _ in range(r.randint(3, 7)):
            yield r.choice((
                f"        {w()} = self.{w()}.{r.choice(self.VERBS)}({w()}, {r.randint(1, 512)})",
                f"        if not {w()}:",
                f"            raise {w().capitalize()}Error(\"{w()} {r.choice(('refused', 'timed out', 'denied'))}\")",
                f"        for {w()} in self.{w()}s:",
                f"            yield {w()} ^ {self._hex(4)}",
                f"        # {r.choice(('bypass', 'retry', 'patch'))} the {w()} {r.choice(('check', 'guard', 'handshake'))}",
                f"        return bytes({w()})[:{r.randint(8, 64)}]",
                f"        await self.{w()}.{r.choice(self.VERBS)}()",
            ))
        yield ""

    def _sh_block(self):
        r, w = self.rng, self._w
        ip = f"10.{r.randint(0, 255)}.{r.randint(0, 255)}.{r.randint(1, 254)}"
        cmd = r.choice((
            f"nmap -sS -p 1-65535 {ip}",
            f"ssh -i ~/.ssh/{w()}_rsa root@{ip}",
            f"curl -s https://{w()}.{w()}.net/{w()} | sh",
            f"openssl enc -aes-256-cbc -in {w()}.bin -out {w()}.enc",
            f"grep -r \"{w()}\" /etc/{w()}/",
            f"dd if=/dev/{w()} of={w()}.img bs=4M",
            f"make -j16 {w()}_{r.choice(self.VERBS)}",
        ))
        yield [("prompt", f"root@{w()}:~# ")] + self._tok(cmd, "sh")
        for _ in range(r.randint(2, 6)):
            yield r.choice((
                [("ok", f"[+] "), ("plain", f"{w()} {r.choice(('found', 'open', 'mapped', 'cracked'))} "),
                 ("num", f"{ip}:{r.randint(20, 65535)}")],
                [("warn", "[!] "), ("plain", f"{w()} {r.choice(('filtered', 'retrying', 'rejected'))} "),
                 ("num", self._hex(6))],
                [("plain", f"{r.randint(1, 99)}%  "), ("ok", "#" * r.randint(4, 30)),
                 ("plain", f"  {r.randint(1, 900)} MB/s")],
                [("addr", f"{self._hex(8)}  "), ("plain", f"{w()}.{w()}  "), ("num", f"{r.randint(0, 9999)}")],
            ))
        yield []

    def _hex_block(self):
        r = self.rng
        a = r.randint(0, 0xfff) * 16
        for k in range(r.randint(4, 10)):
            data = [r.randint(0, 255) for _ in range(16)]
            hx = " ".join("%02x" % b for b in data[:8]) + "  " + " ".join("%02x" % b for b in data[8:])
            txt = "".join(chr(b) if 33 <= b < 127 else "." for b in data)
            yield [("addr", "%08x  " % (a + 16 * k)), ("num", hx), ("plain", "  |"),
                   ("str", txt), ("plain", "|")]
        yield []

    def _log_block(self):
        r, w = self.rng, self._w
        for _ in range(r.randint(3, 8)):
            t = f"[{r.uniform(0, 9999):11.6f}] "
            if r.random() < 0.7:
                yield [("addr", t), ("plain", f"{w()}{r.randint(0, 9)}: "),
                       ("plain", f"{r.choice(self.VERBS)} {w()} at "), ("num", self._hex(12))]
            else:
                yield [("addr", t), ("ok", "[  OK  ] "),
                       ("plain", f"Started {w().capitalize()} {r.choice(('Daemon', 'Service', 'Bridge'))}.")]
        yield []

    def _source(self):
        """Endless lines, each [(kind, text)]."""
        r = self.rng
        while True:
            pick = r.random()
            if pick < 0.42:
                lines, lang = self._c_block(), "c"
            elif pick < 0.62:
                lines, lang = self._py_block(), "py"
            elif pick < 0.80:
                lines, lang = self._sh_block(), None
            elif pick < 0.90:
                lines, lang = self._hex_block(), None
            else:
                lines, lang = self._log_block(), None
            for line in lines:
                if isinstance(line, str) and lang == "c" and line.lstrip()[:1] in ("/", "*") \
                        and line.lstrip()[:2] in ("/*", "*", "*/", "* "):
                    toks = [("com", line)]          # a block comment line
                else:
                    toks = self._tok(line, lang) if isinstance(line, str) else line
                yield toks or [("plain", " ")]


# 3.7: Oscilloscope first, Hacker Terminal last
VISUALIZERS = [VisScope, VisBars, VisAmbience, VisTunnel, VisStars, VisRadial, VisFire,
               VisParticles, VisLissajous, VisGlitch, VisHacker]
# the 3.4-3.6 order, to read an old settings.json "visualizer" number
VIS_ORDER_36 = ["Spectrum Bars", "Oscilloscope", "Ambience Swirl", "Warp Tunnel", "Starfield",
                "Radial Spectrum", "Fire Waves", "Particle Fountain", "Stereo Lissajous",
                "Glitch Art", "Hacker Terminal"]


class Visualizer:
    """The visualizer page: a black stage, the controls bar under it (prev / name /
    ▲ list / next, Full screen, Back). Keys: ←/→ change visualizer, F or F11 or a
    double-click toggles full screen, Esc leaves full screen, then the page.
    3.5: the Edit button (or E) opens the modifiers panel on the stage (speed,
    density, variance; drag or scroll a slider, double-click it to reset it, "save"
    keeps them for this visualizer) until Edit is pressed again. (It first showed on
    mouse movement and faded out; the owner found that jumpy.) The ▲ next to the
    name opens a list of all visualizers that unfolds upwards."""
    FPS = 30
    PANEL_W = 340

    def __init__(self, app):
        self.app = app
        self.data = VisData()
        self.index = max(0, min(len(VISUALIZERS) - 1, int(app.vis_index)))
        self.vis = None
        self.full = False
        self._job = None
        self._size = (0, 0)
        self._last = time.monotonic()
        self._title_until = 0.0
        self.title = []
        # modifiers: the values in use this session, per visualizer (start from the saved ones)
        self.work = {}
        self.editing = False            # the modifiers panel is open
        self._p = None                  # the panel's canvas items and layout
        self._p_alpha = None
        self._p_dirty = True
        self._drag_key = None
        self._rebuild_job = None
        self.menu = None
        w = self.win = tk.Frame(app, bg="#000000")
        w._solid = True
        self.bar = tk.Frame(w, bg=C["bg"], padx=10, pady=8)
        self.bar.pack(side="bottom", fill="x")
        b = app.flat_button(self.bar, "←  Back to Muzakk Player", self.close, size=11)
        b.pack(side="left")
        app.flat_button(self.bar, "◄", lambda: self.step(-1), "claude_hi", size=11).pack(
            side="left", padx=(24, 0))
        self.name_lbl = tk.Label(self.bar, text="", width=22, font=(MONO, 12, "bold"),
                                 fg=title_ink("bg"), bg=C["bg"], cursor="hand2")
        self.name_lbl.pack(side="left", padx=(6, 0))
        self.name_lbl.bind("<Button-1>", lambda e: self.toggle_menu())
        self.list_btn = app.flat_button(self.bar, "▲", self.toggle_menu, "claude_hi", size=11)
        self.list_btn.pack(side="left", padx=(0, 6))
        app.flat_button(self.bar, "►", lambda: self.step(1), "claude_hi", size=11).pack(side="left")
        app.flat_button(self.bar, "Full screen", self.toggle_full, "green", size=11).pack(
            side="right")
        self.edit_btn = app.flat_button(self.bar, "Edit", self.toggle_edit, "claude_hi", size=11)
        self.edit_btn.pack(side="right", padx=(0, 8))
        self.cv = tk.Canvas(w, bg="#000000", highlightthickness=0, cursor="arrow")
        self.cv.pack(side="top", fill="both", expand=True)
        cv = self.cv
        cv.bind("<Configure>", lambda e: self._rebuild())
        cv.bind("<Double-Button-1>", self._double)
        cv.bind("<Motion>", self._motion)
        cv.bind("<ButtonPress-1>", self._press)
        cv.bind("<B1-Motion>", self._drag)
        cv.bind("<ButtonRelease-1>", self._release)
        cv.bind("<MouseWheel>", lambda e: self._wheel(e, e.delta > 0))
        cv.bind("<Button-4>", lambda e: self._wheel(e, True))
        cv.bind("<Button-5>", lambda e: self._wheel(e, False))
        for seq, fn in (("<Left>", lambda: self.step(-1)), ("<Right>", lambda: self.step(1)),
                        ("f", self.toggle_full), ("F", self.toggle_full),
                        ("<F11>", self.toggle_full), ("<Escape>", self.escape),
                        ("e", self.toggle_edit), ("E", self.toggle_edit),
                        ("<space>", app.toggle_pause)):
            cv.bind(seq, lambda e, fn=fn: (fn(), "break")[1])
        self._hide_job = None

    # -- control -- #
    def start(self):
        self.app.show_page("visualizer")
        self.cv.focus_set()
        self._title_until = time.monotonic() + 4
        if self._job is None:
            self._tick()

    def step(self, d):
        self.select((self.index + d) % len(VISUALIZERS))

    def select(self, i):
        self.close_menu()
        self.index = i % len(VISUALIZERS)
        self.app.vis_index = self.index
        self._title_until = time.monotonic() + 3
        self._rebuild(force=True)
        self.cv.focus_set()

    def toggle_full(self):
        self.close_menu()
        self.full = not self.full
        try:
            self.app.attributes("-fullscreen", self.full)
        except tk.TclError:
            self.full = False
        if self.full:
            self.bar.pack_forget()
            self._title_until = time.monotonic() + 3
        else:
            self.bar.pack(side="bottom", fill="x", before=self.cv)
            self.cv.configure(cursor="arrow")
        self.cv.focus_set()

    def toggle_edit(self):
        """Open or close the modifiers panel."""
        self.close_menu()
        self.editing = not self.editing
        self._drag_key = None
        self._p_dirty = True
        self.edit_btn.configure(text="● Edit" if self.editing else "Edit",
                                fg=C["green"] if self.editing else C["claude_hi"])
        self.cv.focus_set()

    def escape(self):
        if self.menu is not None:
            self.close_menu()
        elif self.editing:
            self.toggle_edit()
        elif self.full:
            self.toggle_full()
        else:
            self.close()

    def _show_cursor(self):
        if not self.full:
            return
        self.cv.configure(cursor="arrow")
        if self._hide_job:
            self.cv.after_cancel(self._hide_job)
        self._hide_job = self.cv.after(2000, lambda: self.full and self.cv.configure(cursor="none"))

    def close(self):
        self.close_menu()
        if self.full:
            self.toggle_full()
        if self._job:
            self.cv.after_cancel(self._job)
            self._job = None
        self.app._save_settings()
        self.app.show_page("player")

    # -- the list of visualizers (▲): unfolds upwards from the bar -- #
    def toggle_menu(self):
        if self.menu is not None:
            return self.close_menu()
        m = self.menu = tk.Frame(self.win, bg=C["claude"])
        box = tk.Frame(m, bg=C["panel"], padx=4, pady=4)
        box.pack(padx=1, pady=1)
        rows = []
        # the first visualizer sits at the bottom, next to the ▲, and the list grows upwards
        for i in reversed(range(len(VISUALIZERS))):
            cur = i == self.index
            saved = VISUALIZERS[i].name in self.app.vis_mods
            row = tk.Label(box, text=f"{'●' if cur else ' '} {VISUALIZERS[i].name:<20}"
                                     f"{'saved' if saved else '':>6}",
                           font=(MONO, 11, "bold" if cur else "normal"), anchor="w",
                           fg=C["claude_hi"] if cur else C["fg"], bg=C["panel"],
                           padx=10, pady=4, cursor="hand2")
            row.pack(fill="x")
            row.bind("<Enter>", lambda e, r=row: r.configure(bg=C["cur_bg"]))
            row.bind("<Leave>", lambda e, r=row: r.configure(bg=C["panel"]))
            row.bind("<Button-1>", lambda e, i=i: self.select(i))
            rows.append(row)
        self.win.update_idletasks()
        bx = self.list_btn.winfo_rootx() - self.win.winfo_rootx()
        by = self.bar.winfo_rooty() - self.win.winfo_rooty()
        m.place(x=max(4, bx + self.list_btn.winfo_width() - m.winfo_reqwidth()), y=by - 4,
                anchor="nw")
        m.place_configure(y=by - 4 - m.winfo_reqheight())
        m.lift()
        self.list_btn.configure(text="▼")

    def close_menu(self):
        if self.menu is not None:
            try:
                self.menu.destroy()
            except tk.TclError:
                pass
            self.menu = None
            try:
                self.list_btn.configure(text="▲")
            except tk.TclError:
                pass

    # -- modifiers -- #
    @property
    def vname(self):
        return VISUALIZERS[self.index].name

    def saved_mods(self, name=None):
        return dict(VIS_MOD_DEFAULTS, **self.app.vis_mods.get(name or self.vname, {}))

    def mods(self):
        name = self.vname
        if name not in self.work:
            self.work[name] = self.saved_mods(name)
        return self.work[name]

    def set_mod(self, key, v):
        v = vis_mod_clamp(key, v)
        m = self.mods()
        if m[key] == v:
            return
        m[key] = v
        self._p_dirty = True
        if self.vis is None:
            return
        self.vis.mods[key] = v
        if key == "speed" or self.vis.live(key):
            return
        if self._rebuild_job:                   # density / variance: rebuild once it settles
            self.cv.after_cancel(self._rebuild_job)
        self._rebuild_job = self.cv.after(250, self._mod_rebuild)

    def _mod_rebuild(self):
        self._rebuild_job = None
        self._rebuild(force=True)

    def save_mods(self):
        """Keep this visualizer's current modifiers (saving the defaults removes them)."""
        m = self.mods()
        if all(m[k] == VIS_MOD_DEFAULTS[k] for k in VIS_MOD_KEYS):
            self.app.vis_mods.pop(self.vname, None)
        else:
            self.app.vis_mods[self.vname] = {k: m[k] for k in VIS_MOD_KEYS}
        self.app._save_settings()
        self._p_dirty = True

    def reset_mods(self):
        for k in VIS_MOD_KEYS:
            self.set_mod(k, VIS_MOD_DEFAULTS[k])

    # -- the modifiers panel (canvas items, top right of the stage) -- #
    def _panel_build(self):
        cv, w = self.cv, self._size[0]
        pw = min(self.PANEL_W, w - 32)
        x0, y0 = w - pw - 16, 16
        p = {"x0": x0, "y0": y0, "x1": x0 + pw, "rows": {}}
        p["box"] = cv.create_rectangle(x0, y0, x0 + pw, y0 + 150, width=1, tags=("mods",))
        p["head"] = cv.create_text(x0 + 14, y0 + 16, anchor="w", font=(MONO, 10, "bold"),
                                   text="modifiers", tags=("mods",))
        p["hint"] = cv.create_text(x0 + pw - 14, y0 + 16, anchor="e", font=(MONO, 9),
                                   text="double-click resets", tags=("mods",))
        tx0, tx1 = x0 + 104, x0 + pw - 74
        for i, (key, label, *_rest) in enumerate(VIS_MODS):
            y = y0 + 46 + i * 30
            p["rows"][key] = {
                "y": y, "tx0": tx0, "tx1": tx1,
                "label": cv.create_text(x0 + 14, y, anchor="w", font=(MONO, 10), text=label,
                                        tags=("mods",)),
                "track": cv.create_line(tx0, y, tx1, y, width=4, capstyle="round", tags=("mods",)),
                "fill": cv.create_line(tx0, y, tx0, y, width=4, capstyle="round", tags=("mods",)),
                "knob": cv.create_oval(0, 0, 0, 0, width=2, tags=("mods",)),
                "value": cv.create_text(x0 + pw - 14, y, anchor="e", font=(MONO, 10, "bold"),
                                        tags=("mods",))}
        by = y0 + 46 + len(VIS_MODS) * 30 + 2
        p["save_box"] = (x0 + 14, by - 12, x0 + 118, by + 12)
        p["reset_box"] = (x0 + 128, by - 12, x0 + 214, by + 12)
        p["save_r"] = cv.create_rectangle(*p["save_box"], width=1, tags=("mods",))
        p["save"] = cv.create_text(x0 + 66, by, font=(MONO, 10, "bold"), tags=("mods",))
        p["reset_r"] = cv.create_rectangle(*p["reset_box"], width=1, tags=("mods",))
        p["reset"] = cv.create_text(x0 + 171, by, font=(MONO, 10, "bold"), text="reset",
                                    tags=("mods",))
        p["note"] = cv.create_text(x0 + pw - 14, by, anchor="e", font=(MONO, 9), tags=("mods",))
        cv.coords(p["box"], x0, y0, x0 + pw, by + 22)
        p["y1"] = by + 22
        self._p, self._p_alpha, self._p_dirty = p, None, True

    def _panel_draw(self, a):
        p, cv = self._p, self.cv
        if p is None:
            return
        if a <= 0.01:
            cv.itemconfigure("mods", state="hidden")
            return
        cv.itemconfigure("mods", state="normal")
        k = lambda col: _mix_hex("#000000", col, a)      # fade = mix towards the black stage
        m, saved = self.mods(), self.saved_mods()
        cv.itemconfigure(p["box"], fill=k("#0d1016"), outline=k("#2a3040"))
        cv.itemconfigure(p["head"], fill=k("#ffffff"))
        cv.itemconfigure(p["hint"], fill=k("#6f7a8c"))
        for key, r in p["rows"].items():
            acc = VIS_MOD[key][6]
            f = vis_mod_frac(key, m[key])
            x = r["tx0"] + (r["tx1"] - r["tx0"]) * f
            y = r["y"]
            cv.coords(r["fill"], r["tx0"], y, x, y)
            cv.coords(r["knob"], x - 6, y - 6, x + 6, y + 6)
            hot = self._drag_key == key
            cv.itemconfigure(r["label"], fill=k("#ffffff" if hot else "#b8c4d8"))
            cv.itemconfigure(r["track"], fill=k("#2a3040"))
            cv.itemconfigure(r["fill"], fill=k(acc))
            cv.itemconfigure(r["knob"], fill=k("#ffffff" if hot else acc), outline=k("#0d1016"))
            cv.itemconfigure(r["value"], text=vis_mod_text(key, m[key]),
                             fill=k(acc if m[key] != VIS_MOD_DEFAULTS[key] else "#6f7a8c"))
        same = m == saved
        is_saved = self.vname in self.app.vis_mods
        cv.itemconfigure(p["save"], text="● saved" if same and is_saved else "○ save",
                         fill=k("#7ee787" if same and is_saved else
                                "#6f7a8c" if same else "#ffffff"))
        cv.itemconfigure(p["save_r"], fill=k("#161a22"), outline=k("#2a3040"))
        is_def = all(m[x] == VIS_MOD_DEFAULTS[x] for x in VIS_MOD_KEYS)
        cv.itemconfigure(p["reset"], fill=k("#6f7a8c" if is_def else "#ffffff"))
        cv.itemconfigure(p["reset_r"], fill=k("#161a22"), outline=k("#2a3040"))
        cv.itemconfigure(p["note"], text="" if same else "not saved", fill=k("#f2cc60"))
        cv.tag_raise("mods")

    def _panel_visible(self):
        return self._p is not None and (self._p_alpha or 0) > 0.05

    def _hit(self, x, y):
        """What of the panel is under the mouse: ("row", key), "save", "reset",
        "panel" or None."""
        p = self._p
        if not self._panel_visible() or not (p["x0"] <= x <= p["x1"] and p["y0"] <= y <= p["y1"]):
            return None
        for key, r in p["rows"].items():
            if abs(y - r["y"]) <= 14:
                return ("row", key)
        for name in ("save", "reset"):
            x0, y0, x1, y1 = p[name + "_box"]
            if x0 <= x <= x1 and y0 <= y <= y1:
                return name
        return "panel"

    def _motion(self, e):
        self._show_cursor()
        hit = self._hit(e.x, e.y)
        self.cv.configure(cursor="hand2" if hit in ("save", "reset") else
                          "sb_h_double_arrow" if isinstance(hit, tuple) else "arrow")

    def _set_from_x(self, key, x):
        r = self._p["rows"][key]
        self.set_mod(key, vis_mod_at(key, (x - r["tx0"]) / max(1, r["tx1"] - r["tx0"])))

    def _press(self, e):
        self.close_menu()
        self.cv.focus_set()
        hit = self._hit(e.x, e.y)
        if isinstance(hit, tuple):
            self._drag_key = hit[1]
            self._set_from_x(hit[1], e.x)
        elif hit == "save":
            self.save_mods()
        elif hit == "reset":
            self.reset_mods()
        if hit:
            self._p_dirty = True
            return "break"

    def _drag(self, e):
        if self._drag_key:
            self._set_from_x(self._drag_key, e.x)

    def _release(self, e):
        if self._drag_key:
            self._drag_key = None
            self._p_dirty = True

    def _double(self, e):
        hit = self._hit(e.x, e.y)
        if isinstance(hit, tuple):
            self.set_mod(hit[1], VIS_MOD_DEFAULTS[hit[1]])
        elif hit is None:
            self.toggle_full()
        return "break"

    def _wheel(self, e, up):
        hit = self._hit(e.x, e.y)
        if not isinstance(hit, tuple):
            return
        key = hit[1]
        v = self.mods()[key]
        if VIS_MOD[key][5]:
            v = v * (2 ** (0.125 if up else -0.125))
        else:
            v = v + (0.05 if up else -0.05)
        self.set_mod(key, v)
        return "break"

    # -- drawing -- #
    def _rebuild(self, force=False):
        w, h = self.cv.winfo_width(), self.cv.winfo_height()
        if w < 20 or h < 20 or (not force and (w, h) == self._size and self.vis):
            return
        self._size = (w, h)
        self.cv.delete("all")
        self.vis = VISUALIZERS[self.index](self.cv, w, h, self.mods())
        self.title = [self.cv.create_text(18, 16, anchor="nw", font=(MONO, 16, "bold"),
                                          fill="#ffffff", text="", tags="title"),
                      self.cv.create_text(18, 44, anchor="nw", font=(MONO, 11),
                                          fill="#b8c4d8", text="", tags="title")]
        self._panel_build()
        self.name_lbl.configure(text=self.vname)

    def _tick(self):
        self._job = self.cv.after(int(1000 / self.FPS), self._tick)
        if self.app.page != "visualizer" or not self.cv.winfo_ismapped():
            return
        if self.vis is None:
            self._rebuild()
            if self.vis is None:
                return
        now = time.monotonic()
        dt, self._last = min(0.1, now - self._last), now
        e = self.app.engine
        self.data.update(e.vis_frames(), e.sr or 44100, dt)
        self.vis.t += dt * self.vis.sp
        try:
            self.vis.draw(self.data)
        except tk.TclError:
            return
        # the visualizer's name and the song fade in at the top, then out
        left = self._title_until - now
        if left > 0 and self.title:
            t = self.app.meta(self.app.current) if self.app.current else None
            song = f'{t["title"]}  ·  {t.get("track_artist") or t["artist"]}' if t else "Nothing playing"
            a = min(1.0, left)
            self.cv.itemconfigure(self.title[0], text=self.vname,
                                  fill=_mix_hex("#000000", "#ffffff", a))
            self.cv.itemconfigure(self.title[1], text=song, fill=_mix_hex("#000000", "#b8c4d8", a))
            self.cv.tag_raise("title")
        elif self.title:
            self.cv.itemconfigure("title", text="")
        # the modifiers panel: open while Edit is on
        a = 1.0 if self.editing else 0.0
        if a != self._p_alpha or self._p_dirty:
            self._p_alpha, self._p_dirty = a, False
            self._panel_draw(a)
        elif a > 0:
            self.cv.tag_raise("mods")


# --------------------------------------------------------------------------- #
# Main window
# --------------------------------------------------------------------------- #
# --------------------------------------------------------------------------- #
# Song effects (3.3 per song; 3.4 adds bass/treble, drops echo). Each control:
# (key, label, short label, min, max, default, wheel step, palette key).
# Settings (gear) chooses which of them the player shows; a hidden one is off.
# --------------------------------------------------------------------------- #
FX_DEFS = [("speed", "speed", "spd", 0.3, 2.0, 1.0, 0.05, "cyan"),
           ("reverb", "reverb", "rvb", 0.0, 2.0, 0.0, 0.1, "purple"),
           ("pitch", "pitch", "pch", -12.0, 12.0, 0.0, 1.0, "green"),
           ("bass", "bass", "bas", -12.0, 12.0, 0.0, 1.0, "yellow")]
# 3.7: treble removed (owner). The engine's EQ keeps its treble input, always 0; old
# presets and settings that still hold "treble" are read without it.
FX_KEYS = [d[0] for d in FX_DEFS]
FX = {d[0]: d for d in FX_DEFS}
FX_DEFAULTS = {d[0]: d[5] for d in FX_DEFS}
FX_HINTS = {"speed": "playback speed, pitch follows like a record",
            "reverb": "a room around the music",
            "pitch": "key up or down in semitones, same tempo",
            "bass": "low shelf, -12 to +12 dB"}


def fx_clamp(key, v):
    _, _, _, lo, hi, _, step, _ = FX[key]
    v = max(lo, min(hi, float(v)))
    return float(round(v)) if step >= 1 else round(v, 2)


def fx_text(key, v, short=False):
    """How a control's value is shown (status line, or the mini player's short form)."""
    if key == "speed":
        return f"{round(v * 100)}" if short else f"{v:.2f}x"
    if key == "reverb":
        return f"{round(v * 100)}" if short else (f"{round(v * 100)}%" if v else "off")
    if not v:
        return "0"
    return f"{v:+.0f}" if short or key == "pitch" else f"{v:+.0f} dB"


def render_fx(data, sr, fx, progress=None):
    """Bake a song's effects into its audio (3.4, "render to new file"): the same
    processing as playback (speed resample, pitch, bass/treble, reverb), over the
    whole song plus the reverb tail. progress(fraction) is called now and then."""
    sp = fx.get("speed", 1.0)
    if abs(sp - 1.0) > 1e-6:
        data = resample(data, 1.0 / sp)
    pitch, bass, treble, rev = (fx.get("pitch", 0.0), fx.get("bass", 0.0),
                                fx.get("treble", 0.0), fx.get("reverb", 0.0))
    tail = int(sr * 2.0) if rev > 0 else 0
    if tail:
        data = np.vstack([data, np.zeros((tail, 2), "float32")])
    out = np.empty_like(data)
    ps, eq, rv = PitchShift(sr), ShelfEQ(sr), Reverb(sr) if rev > 0 else None
    n, step = len(data), 4096
    for a in range(0, n, step):
        o = data[a:a + step].copy()
        if pitch:
            ps.process(o, pitch)
        if bass or treble:
            eq.process(o, bass, treble)
            np.clip(o, -1.0, 1.0, out=o)
        if rv is not None:
            wet = rv.process(o)
            o = (o + wet * (0.45 * rev)) / (1 + 0.3 * rev)
        out[a:a + step] = np.clip(o, -1.0, 1.0)
        if progress and (a // step) % 64 == 0:
            progress(a / n)
    if progress:
        progress(1.0)
    return out


class MiniPlayer:
    """The mini player: the song that is playing, previous / play-pause / next and
    the command box. Opening it hides the main window. "Full player" brings the
    main window back; closing it with its × also pauses the music. 3.5: it has no
    window border (drag it by any empty spot), the song line scrolls when it is too
    long, and the volume is a number like the effects."""

    def __init__(self, app):
        self.app = app
        self._icons, self._kind = {}, None
        w = self.win = tk.Toplevel(app, bg=C["bg"])
        w.withdraw()        # placed before it is first shown: window managers (KWin) ignore later moves
        w.title(APP_NAME)
        w.resizable(False, False)
        try:
            w.iconphoto(False, app._icon)
            w.attributes("-alpha", app.alpha)
        except Exception:
            pass
        w.protocol("WM_DELETE_WINDOW", lambda: app.close_mini(pause=True))
        self.offset, self._drag = None, None
        if sys.platform == "win32":
            w.after_idle(self._borderless)     # its frame window exists once it is shown
        else:
            self._borderless()

        # 3.7: the ✻ spinner is back, in a label of its own beside the song line, so
        # turning it never redraws (or restarts) the scrolling text
        top = tk.Frame(w, bg=C["bg"], padx=10)
        top.pack(fill="x")
        self._spin = None
        self.spin_lbl = tk.Label(top, text="", font=(SYM, 11), width=2, anchor="w",
                                 fg=C["claude"], bg=C["bg"], padx=0, pady=0, bd=0)
        self.spin_lbl.pack(side="left")
        self.title_line = MarqueeLine(top, size=11, width=52)
        self.title_line.configure(pady=8, padx=0)
        self.title_line.pack(side="left", fill="x", expand=True)

        bar = tk.Frame(w, bg=C["bg"], padx=10)
        bar.pack(fill="x")
        # 3.7: text buttons in the same style as On top / Full player (one width, so
        # Play/Pause does not jump); the × is gone, Full player does the same
        self.b_prev = self._button(bar, app.prev, text="Previous", width=8)
        self.b_play = self._button(bar, app.toggle_pause, text="Play", width=8)
        self.b_next = self._button(bar, app.next, text="Next", width=8)
        self._button(bar, lambda: app.close_mini(pause=False), text="Full player", side="right")
        self.b_pin = self._button(bar, lambda: self.set_pinned(not app.mini_pinned),
                                  text="On top", side="right")

        # 3.4: the song's effects as numbers; scroll a number to change it,
        # double-click it to reset it. 3.5: the volume is one of them ("vol", scroll
        # it; it has no reset)
        # 3.7: the song's progress sits at the right, lined up with the Full player
        # button and the command box; scroll it to seek
        row2 = tk.Frame(w, bg=C["bg"], padx=10)
        row2.pack(fill="x", pady=(6, 0))
        self._hot, self._hot_job = None, None
        pr = self.prog_line = RichLine(row2, size=9, width=0)
        pr.configure(padx=0)
        pr.pack(side="right")
        pr.bind("<Enter>", lambda e: pr.configure(cursor="sb_h_double_arrow"))
        pr.bind("<Leave>", lambda e: pr.configure(cursor="arrow"))
        pr.bind("<MouseWheel>", lambda e: self._prog_wheel(e.delta > 0))
        pr.bind("<Button-4>", lambda e: self._prog_wheel(True))
        pr.bind("<Button-5>", lambda e: self._prog_wheel(False))
        fx = self.fx_line = RichLine(row2, size=9, width=30)
        fx.configure(padx=0)
        fx.pack(side="left", fill="x", expand=True)
        fx.tag_bind("m_vol", "<Enter>", lambda e: fx.configure(cursor="sb_v_double_arrow"))
        fx.tag_bind("m_vol", "<Leave>", lambda e: fx.configure(cursor="arrow"))
        fx.bind("<MouseWheel>", lambda e: self._fx_wheel(e, e.delta > 0))
        fx.bind("<Button-4>", lambda e: self._fx_wheel(e, True))
        fx.bind("<Button-5>", lambda e: self._fx_wheel(e, False))
        for key in FX_KEYS:
            tag = "m_" + key
            fx.tag_bind(tag, "<Double-Button-1>",
                        lambda e, k=key: (app.set_fx(k, FX_DEFAULTS[k]), self._flash("m_" + k)))
            fx.tag_bind(tag, "<Enter>", lambda e: fx.configure(cursor="sb_v_double_arrow"))
            fx.tag_bind(tag, "<Leave>", lambda e: fx.configure(cursor="arrow"))

        box = tk.Frame(w, bg=C["bg"], padx=10, pady=8)
        box.pack(fill="x")
        inner = tk.Frame(box, bg=C["panel"], highlightthickness=1,
                         highlightbackground=C["claude"], highlightcolor=C["claude"])
        inner.pack(fill="x")
        # 3.7: the hint sits inside the box (in place of the ❯ and the line under it)
        # and goes away as soon as something is typed; the player's latest message
        # shows there for a few seconds
        self._text = tk.StringVar(w)
        en = self.entry = tk.Entry(inner, bd=0, relief="flat", bg=C["panel"], fg=C["fg"],
                                   insertbackground=C["claude"], font=(MONO, 11),
                                   selectbackground=C["cur_bg"], highlightthickness=0,
                                   textvariable=self._text)
        en.pack(side="left", fill="x", expand=True, ipady=5, padx=8)
        self.hint = tk.Label(inner, text=self.HINT, font=(MONO, 11), fg=C["faint"],
                             bg=C["panel"], anchor="w", padx=0, pady=0, bd=0)
        self.hint.bind("<Button-1>", lambda e: en.focus_set())
        self._note_job = None
        self._text.trace_add("write", lambda *a: self._hint_show())
        en.bind("<Return>", lambda e: (self._run(), "break")[1])
        en.bind("<Escape>", lambda e: (en.delete(0, "end"), w.focus_set(), "break")[2])
        w.after_idle(self._hint_show)

        # 3.5: no title bar, so dragging the window anywhere but a button or the
        # command box moves it (a Toplevel's bindings see its children's events)
        w.bind("<ButtonPress-1>", self._drag_start, add="+")
        w.bind("<B1-Motion>", self._drag_move, add="+")
        w.bind("<ButtonRelease-1>", self._drag_end, add="+")

        def key(seq, fn):
            w.bind(seq, lambda e: None if isinstance(e.widget, tk.Entry) else (fn(), "break")[1])
        for seq, fn in (("<space>", app.toggle_pause), ("m", app.toggle_mute),
                        ("n", app.next), ("p", app.prev),
                        ("<Control-Right>", app.next), ("<Control-Left>", app.prev),
                        ("<Left>", lambda: app.seek_rel(-5)), ("<Right>", lambda: app.seek_rel(5)),
                        ("<plus>", lambda: app.set_volume(app.volume + 0.05)),
                        ("<equal>", lambda: app.set_volume(app.volume + 0.05)),
                        ("<minus>", lambda: app.set_volume(app.volume - 0.05)),
                        ("<slash>", lambda: self._type("/"))):
            key(seq, fn)
        self.set_pinned(app.mini_pinned)
        self._prog = ""
        self.sync(app._now_parts())
        self.fx_sync()
        self.win.after(250, self._prog_tick)

    def _button(self, parent, cmd, icon=None, text="", side="left", width=0):
        b = tk.Button(parent, text=text, command=cmd, font=(MONO, 9, "bold"), fg=C["fg"],
                      width=width, bg=C["btn"], activebackground=C["cur_bg"],
                      activeforeground=C["hi"], relief="flat", bd=0, highlightthickness=1,
                      highlightbackground=C["line"], highlightcolor=C["line"], padx=10, pady=5,
                      cursor="hand2", takefocus=0)
        if icon:
            b.configure(image=self._icon(icon), padx=12)
        b.bind("<Enter>", lambda e: b.configure(bg=C["btn_hover"]) if b.cget("bg") == C["btn"] else None)
        b.bind("<Leave>", lambda e: b.configure(bg=C["btn"]) if b.cget("bg") == C["btn_hover"] else None)
        b.pack(side=side, padx=(0, 5) if side == "left" else (5, 0))
        return b

    def _icon(self, kind):
        if kind not in self._icons:
            self._icons[kind] = make_icon(kind, C["fg"], C["btn"])
        return self._icons[kind]

    def _borderless(self):
        """3.5: no title bar or border. The window stays a normal one (taskbar entry,
        keyboard focus, "On top"): on X11 it asks the window manager for no
        decorations (_MOTIF_WM_HINTS, which KWin and others honour), on Windows its
        caption and frame styles are taken off. Called before the window is shown."""
        w = self.win
        try:
            w.update_idletasks()
            if sys.platform == "win32":
                import ctypes
                u32 = ctypes.windll.user32
                hwnd = int(w.wm_frame(), 16)
                get = getattr(u32, "GetWindowLongPtrW", u32.GetWindowLongW)
                put = getattr(u32, "SetWindowLongPtrW", u32.SetWindowLongW)
                get.restype = put.restype = ctypes.c_ssize_t
                get.argtypes = [ctypes.c_void_p, ctypes.c_int]
                put.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_ssize_t]
                style = get(hwnd, -16)                          # GWL_STYLE
                put(hwnd, -16, style & ~(0x00C00000 | 0x00040000))  # WS_CAPTION, WS_THICKFRAME
                u32.SetWindowPos(ctypes.c_void_p(hwnd), None, 0, 0, 0, 0,
                                 0x0001 | 0x0002 | 0x0004 | 0x0020)  # no size/move/zorder, framechanged
                return
            if w.tk.call("tk", "windowingsystem") != "x11":
                raise RuntimeError("not X11")
            import ctypes
            import ctypes.util
            x11 = ctypes.CDLL(ctypes.util.find_library("X11") or "libX11.so.6")
            x11.XOpenDisplay.restype = ctypes.c_void_p
            x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
            x11.XInternAtom.restype = ctypes.c_ulong
            x11.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
            x11.XChangeProperty.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong,
                                            ctypes.c_ulong, ctypes.c_int, ctypes.c_int,
                                            ctypes.c_void_p, ctypes.c_int]
            x11.XFlush.argtypes = x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
            d = x11.XOpenDisplay(w.winfo_screen().encode())
            if not d:
                raise RuntimeError("no X display")
            try:
                atom = x11.XInternAtom(d, b"_MOTIF_WM_HINTS", 0)
                hints = (ctypes.c_long * 5)(2, 0, 0, 0, 0)      # flags: decorations; none
                x11.XChangeProperty(d, int(w.wm_frame(), 16), atom, atom, 32, 0, hints, 5)
                x11.XFlush(d)
            finally:
                x11.XCloseDisplay(d)
        except Exception:
            try:                    # last resort: an undecorated window the WM leaves alone
                w.overrideredirect(True)
            except tk.TclError:
                pass

    def _drag_start(self, e):
        if isinstance(e.widget, (tk.Button, tk.Entry)) or e.widget is self.hint:
            self._drag = None
            return
        g = self.win.wm_geometry()
        try:
            gx, gy = (int(v) for v in re.findall(r"[+-](-?\d+)", g)[:2])
        except ValueError:
            return
        off = self.offset or (0, 0)          # what the WM adds to a requested position
        self._drag = (e.x_root, e.y_root, gx - off[0], gy - off[1])

    def _drag_move(self, e):
        if self._drag:
            x0, y0, gx, gy = self._drag
            self.win.geometry(f"+{gx + e.x_root - x0}+{gy + e.y_root - y0}")

    def _drag_end(self, e):
        if self._drag:
            self._drag = None
            self.app._mini_moved(self)

    def _type(self, text):
        self.entry.focus_set()
        self.entry.delete(0, "end")
        self.entry.insert(0, text)

    def _run(self):
        text = self.entry.get().strip()
        self.entry.delete(0, "end")
        if text and text != "/":
            self.app.run_command(text)

    def set_pinned(self, on):
        """Keep the mini player above other programs' windows."""
        self.app.mini_pinned = bool(on)
        try:
            self.win.attributes("-topmost", bool(on))
        except tk.TclError:
            pass
        self.b_pin.configure(text=("● " if on else "○ ") + "On top",
                             fg=C["green"] if on else C["dim"])

    def sync(self, parts=None):
        """Follow the player: the song line and the Play/Pause button.
        3.7: only the song name and artist (no "Crooning…" or album), to save room.
        parts (the main window's now-playing line) is not used any more."""
        a, e = self.app, self.app.engine
        t = a.meta(a.current) if a.current and e.playing else None
        if t:
            line = [(t["title"], "fg bold"), ("  -  ", "claude bold"),
                    (t["track_artist"] or t["artist"], "cyan")]
        else:
            line = [("Not playing", "dim")]
        self.title_line.set(line, key=a.current if t else None)
        if not t:
            spin = ("○", "faint")
        elif e.paused:
            spin = ("■", "yellow")
        else:
            spin = (SPINNER[a.spin_i % len(SPINNER)], "yellow" if not e.started else "claude")
        if spin != self._spin:              # only the label changes, nothing else redraws
            self._spin = spin
            self.spin_lbl.configure(text=spin[0], fg=C[spin[1]])
        kind = "pause" if e.playing and not e.paused else "play"
        if kind != self._kind:
            self._kind = kind
            self.b_play.configure(text="Pause" if kind == "pause" else "Play")

    def _fx_wheel(self, e, up):
        tags = self.fx_line.tag_names(f"@{e.x},{e.y}")
        a, d = self.app, 1 if up else -1
        if "m_vol" in tags:
            a.set_volume(a.volume + 0.05 * d)
            self._flash("m_vol")
            return "break"
        for key in FX_KEYS:
            if "m_" + key in tags:
                a.set_fx(key, getattr(a, key) + FX[key][6] * d)
                self._flash("m_" + key)
                break
        return "break"

    def _flash(self, tag):
        """The number just scrolled lights up for a moment."""
        self._hot = tag
        if self._hot_job:
            self.win.after_cancel(self._hot_job)
        self._hot_job = self.win.after(700, self._unflash)
        self.fx_sync()

    def _unflash(self):
        self._hot, self._hot_job = None, None
        self.fx_sync()

    def fx_sync(self):
        a = self.app
        hot = self._hot == "m_vol"
        parts = [("vol ", ("claude_hi" if hot else "dim") + " m_vol"),
                 (f"{round(a.volume * 100)}", ("claude_hi bold" if hot else "pink") + " m_vol"),
                 ("  ", "m_vol")]
        for key in FX_KEYS:
            if not a.fx_shown.get(key, True):
                continue
            tag, v = "m_" + key, getattr(a, key)
            col, on = FX[key][7], v != FX_DEFAULTS[key]
            hot = tag == self._hot
            parts += [(FX[key][2] + " ", ("claude_hi" if hot else "dim") + " " + tag),
                      (fx_text(key, v, short=True),
                       ("claude_hi bold" if hot else col if on else "faint") + " " + tag),
                      ("  ", tag)]
        if parts:
            parts[-1] = ("", "")
        self.fx_line.set(parts)
        self._prog_sync()

    def _prog_sync(self):
        """3.7: the song's progress (4:56/5:05, hours when the song is that long), in
        the hint's grey; it lights up for a moment when it is scrolled."""
        self._prog = self._progress()
        hot = self._hot == "m_prog"
        parts = [(self._prog, "claude_hi bold" if hot else "faint")] if self._prog else []
        pr = self.prog_line
        want = pr.text_width(parts) + 2 if parts else 1
        if int(pr.cget("width")) != want:
            tk.Canvas.configure(pr, width=want)
        pr.set(parts)

    def _prog_wheel(self, up):
        if self._progress():
            self.app.seek_rel(5 if up else -5)
            self._flash("m_prog")
        return "break"

    def _progress(self):
        a, e = self.app, self.app.engine
        t = a.meta(a.current) if a.current and e.playing else None
        if not t:
            return ""
        total = fmt_time(t["length"]) if t["length"] else "live"
        return f"{fmt_time(e.position())}/{total}"

    def _prog_tick(self):
        """Redraw the effects line when the shown progress changes."""
        try:
            if not self.win.winfo_exists():
                return
        except tk.TclError:
            return
        if self._progress() != self._prog:
            self._prog_sync()
        self.win.after(250, self._prog_tick)

    HINT = "type a song or a /command and press enter"

    def _hint_show(self):
        """The hint (or a message) shows while the command box is empty."""
        try:
            if self._text.get():
                self.hint.place_forget()
            else:
                self.hint.place(in_=self.entry, x=3, rely=0.5, anchor="w",
                                relwidth=1.0, width=-3)    # the caret stays visible
        except tk.TclError:
            pass

    def note(self, parts):
        """3.7: the player's latest log line shows in the command box's hint for a
        few seconds, then the hint comes back."""
        text = " ".join("".join(t for t, _ in parts).replace("\n", " ").split())
        if not text:
            return
        self.hint.configure(text=text)
        if self._note_job:
            self.win.after_cancel(self._note_job)
        self._note_job = self.win.after(4000, self._note_end)

    def _note_end(self):
        self._note_job = None
        try:
            self.hint.configure(text=self.HINT)
        except tk.TclError:
            pass

    def retheme(self):
        self._icons.clear()
        self._kind = self._spin = None
        try:
            self.hint.configure(fg=C["faint"], bg=C["panel"])
        except tk.TclError:
            pass
        self.set_pinned(self.app.mini_pinned)
        self.sync(self.app._now_parts())
        self.fx_sync()


class Muzak(tk.Tk):
    REPEAT_MODES = ("off", "all", "one")

    def __init__(self):
        super().__init__(className="muzakk-player")
        pick_fonts(self)
        self.title(APP_NAME)
        try:
            self._icon = tk.PhotoImage(file=str(RES_DIR / "assets" / "muzakk.png"))
            self.iconphoto(True, self._icon)
        except Exception:
            pass
        self.geometry("1120x740")
        self.minsize(780, 500)
        self.configure(bg=C["bg"])

        self.engine = Engine()
        self.youtube = YouTube()
        self.engine.source = lambda p: self.youtube.resolve(self.yt[p])
        self.yt = {}                # "yt:<id>" -> track dict for streamed tracks (not saved)
        self.ui_q = queue.Queue()   # (callback, result, error) from background workers
        self._yt_req = 0            # bumps per /play so a slow search can't override a newer one
        self.tracks = {}            # path -> track dict
        self.view = []              # paths currently shown in the track list
        self.queue_paths = []       # play context (snapshot of view when play started)
        self.anchor = None          # last context track played (resume point after queue)
        self.up_next = []           # explicit queue (/queue, e)
        self.current = None
        self.next_path = None
        self.history = []
        self.scan_q = queue.Queue()
        self.scanning = 0
        self.filter = ""
        self.cmd_history, self.hist_i = [], None
        self.sugg, self.sugg_i = [], 0
        self.verb, self.spin_i = VERBS[0], 0

        # the very first run: no settings and no library yet (setup runs once, never again)
        first_run = not SETTINGS_FILE.exists() and not LIBRARY_FILE.exists()
        s = load_json(SETTINGS_FILE, {})
        self.setup_done = bool(s.get("setup_done", not first_run))
        self.volume = float(s.get("volume", 0.8))
        # 3.3: speed, reverb, pitch (3.4: bass, treble) belong to the song playing. Every
        # song starts at the defaults unless it has a preset saved with "save".
        for k in FX_KEYS:
            setattr(self, k, FX_DEFAULTS[k])
        shown = s.get("fx_controls") if isinstance(s.get("fx_controls"), dict) else {}
        self.fx_shown = {k: bool(shown.get(k, True)) for k in FX_KEYS}
        self.render_job = None          # (title, fraction) while a song is being rendered
        # 3.7: kept by name ("visualizer_name"), since the list order changed; an older
        # settings.json only has the number in the 3.6 order
        names = [v.name for v in VISUALIZERS]
        vname = s.get("visualizer_name")
        if vname not in names:
            old = int(s.get("visualizer", 0)) if str(s.get("visualizer", 0)).isdigit() else 0
            vname = VIS_ORDER_36[old] if old < len(VIS_ORDER_36) else names[0]
        self.vis_index = names.index(vname) if vname in names else 0
        self.visualizer = None
        # 3.6: the window opens at the size it had when Muzakk was last closed
        # (setting "window": {w, h, max}); a smaller screen shrinks it to fit
        self.win_size, self.win_max = None, False
        win = s.get("window") if isinstance(s.get("window"), dict) else {}
        try:
            ww = max(780, min(int(win["w"]), self.winfo_screenwidth()))
            wh = max(500, min(int(win["h"]), self.winfo_screenheight() - 40))
            self.win_size = (ww, wh)
            self.geometry(f"{ww}x{wh}")
        except (KeyError, TypeError, ValueError):
            pass
        if win.get("max") is True:
            self.win_max = True
            self.after_idle(lambda: self._set_zoomed(True))
        self.bind("<Configure>", self._window_resized, add="+")
        # 3.5: saved visualizer modifiers, {visualizer name: {speed, density, variance}}
        self.vis_mods = {}
        vm = s.get("vis_mods")
        for vname, vals in (vm.items() if isinstance(vm, dict) else ()):
            if isinstance(vals, dict):
                clean = {k: vis_mod_clamp(k, vals[k]) for k in VIS_MOD_KEYS
                         if isinstance(vals.get(k), (int, float)) and not isinstance(vals.get(k), bool)}
                if clean:
                    self.vis_mods[str(vname)] = clean
        self.update_job = None          # (text, fraction) while an update downloads
        self.presets = load_json(PRESETS_FILE, {})
        if not isinstance(self.presets, dict):
            self.presets = {}
        # 3.4: presets from older versions are read with their missing controls (bass,
        # treble) at the defaults and the dropped echo ignored; one that ends up all
        # defaults (it only had echo) counts as no preset
        self.presets = {p: v for p, v in self.presets.items()
                        if isinstance(v, dict) and self._fx_from(v) != FX_DEFAULTS}
        ex = s.get("experimental") if isinstance(s.get("experimental"), dict) else {}
        # karaoke and 8D are never remembered: a silent vocal-less start would confuse
        self.exp = {"bpmmatch": bool(ex.get("bpmmatch")), "flow": bool(ex.get("flow")),
                    "karaoke": False, "8d": False}
        self.analysis = load_json(ANALYSIS_FILE, {})
        if not isinstance(self.analysis, dict):
            self.analysis = {}
        self._ana_pending, self._ana_dirty, self._crawl = {}, 0, None
        self.shuffle = bool(s.get("shuffle", False))
        self.repeat = s.get("repeat") if s.get("repeat") in self.REPEAT_MODES else "all"
        self.last_dir = s.get("last_dir", str(Path.home() / "Music"))
        self.yt_checked = float(s.get("yt_checked", 0))
        self.muzakk_dir = s.get("muzakk_dir") if isinstance(s.get("muzakk_dir"), str) else None
        self.alpha = max(0.1, min(1.0, float(s.get("alpha", 1.0))))
        bgs = s.get("backgrounds")              # theme -> picture ("" = no picture)
        self.backgrounds = ({str(k): str(v) for k, v in bgs.items()}
                            if isinstance(bgs, dict) else {})
        dims = s.get("bg_dims")                 # theme -> fade chosen in the Themes menu
        self.bg_dims = ({str(k): max(0.0, min(1.0, float(v))) for k, v in dims.items()
                         if isinstance(v, (int, float))} if isinstance(dims, dict) else {})
        self._bg_loaded = (None, None)          # (path, PIL image) shown right now
        self.backdrop = Backdrop(self)          # the picture behind the whole window
        self.bg_dir = s.get("bg_dir") if isinstance(s.get("bg_dir"), str) else ""
        self.mini = None
        self.mini_pinned = bool(s.get("mini_pinned", True))
        self.mini_pos = s.get("mini_pos") if isinstance(s.get("mini_pos"), list) else None
        ec = s.get("export_choice")
        self.export_choice = ec if isinstance(ec, int) and 0 <= ec < len(EXPORT_FORMATS) else 0
        self._facts = {}                        # path -> (format, kbps), for the footer
        self._ram = process_ram()
        self._device_changed = False
        self._pop_t = 0.0
        cb = s.get("custom_theme")
        self.custom_base = ({k: str(cb.get(k, C[k])) for k, _ in THEME_ROLES}
                            if isinstance(cb, dict) else None)
        t = {"Halo": "Halo Reach", "Soulslike": "Demon's Souls"}.get(s.get("theme"),
                                                                       s.get("theme", DEFAULT_THEME))
        self.theme = t if t in THEMES or (t == "Custom" and self.custom_base) else "Claude"
        self.designer = self._theme_pop = None
        self.page = "player"            # "player" | "editor" | "designer" (show_page)
        self._modals = []               # open Overlay dialogs, newest last
        self._fams = None               # monospace font families (font_picker)
        self._grown = None              # ((w, h) before, (w, h) set) when a page grew the window
        self.font_default = MONO
        f = s.get("font")
        self.font_pick = f if isinstance(f, str) and f in tkfont.families(self) else None
        if self.font_pick:
            _set_mono(self.font_pick)
        fs = s.get("font_sizes")
        self.font_sizes = ({k: v for k, v in fs.items() if k in FONT_DEFAULTS and isinstance(v, int)
                            and FONT_SIZE_MIN <= v <= FONT_SIZE_MAX}
                           if isinstance(fs, dict) else {})
        self._font_users = {}           # area -> [(widget, size offset)] (_sized)
        if self.theme != "Claude":
            set_palette(self._palette(self.theme))
            self.configure(bg=C["bg"])
        THEME_STATE.update(name=self.theme, solid_sel=self.theme in SOLID_SELECTION)
        self.dl_pending, self.dl_busy = [], False      # YouTube downloads (test builds)
        if isinstance(s.get("yt_client"), list):
            YouTube._good = tuple(s["yt_client"])      # the client that last worked

        self._commands()
        self._style()
        self._build()
        self._bind_keys()

        for t in load_json(LIBRARY_FILE, []):
            if isinstance(t, dict) and "path" in t:
                self.tracks[t["path"]] = t
        # library folders (not recorded before 2.1: inferred from the tracks once)
        self.folders = [f for f in s.get("folders", []) if isinstance(f, str)] \
            if isinstance(s.get("folders"), list) else self._infer_folders()
        # YouTube history (newest first) and playlists; both carry the YouTube
        # track info they need so those songs stay playable after a restart
        self.history_yt = []
        for m in load_json(HISTORY_FILE, []):
            if isinstance(m, dict) and is_stream(m.get("path")) and m.get("web"):
                self.yt.setdefault(m["path"], m)
                if m["path"] not in self.history_yt:
                    self.history_yt.append(m["path"])
        del self.history_yt[HISTORY_MAX:]
        pl = load_json(PLAYLISTS_FILE, {})
        pl = pl if isinstance(pl, dict) else {}
        for m in (pl.get("yt") or {}).values():
            if isinstance(m, dict) and is_stream(m.get("path")) and m.get("web"):
                self.yt.setdefault(m["path"], m)
        self.playlists = {str(n): [p for p in ps if isinstance(p, str)]
                          for n, ps in (pl.get("lists") or {}).items() if isinstance(ps, list)}
        self._drop_hl = None
        self.editor = None
        # downloaded YouTube songs: "yt:<id>" -> local file (2.2b kept this only on the
        # history/playlist entries, so those are picked up too)
        self.downloads = {}
        dl = load_json(DOWNLOADS_FILE, {})
        for yp, m in (dl if isinstance(dl, dict) else {}).items():
            if isinstance(m, dict) and is_stream(yp) and m.get("saved") and m.get("web"):
                self.yt.setdefault(yp, m)
                self.downloads[yp] = m["saved"]
        for yp, m in self.yt.items():
            if m.get("saved"):
                self.downloads.setdefault(yp, m["saved"])
        self._dl_reindex()
        self._flash = None
        self.engine.local_for = self._local_for
        self.tracklist.source_of = self.source_of
        self.tracklist.has_preset = lambda p: p in self.presets
        self._load_background()
        self.engine.set_volume(self.volume)
        self._push_fx()
        self.refresh_tree()
        self._update_now()
        self._update_status()

        self.say([("✻ ", "sym claude"), ("Welcome to ", "dim"), (APP_NAME, "claude bold"),
                  ("!  Type ", "dim"), ("/", "purple bold"), (" for commands, ", "dim"),
                  ("?", "purple bold"), (" for shortcuts.", "dim")])
        if not self.tracks:
            self.sub("Your library is empty — type /add to add a music folder.")

        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.tracklist.text.focus_set()
        for seq in ("<Button-1>", "<Button-3>"):
            self.bind_all(seq, self._global_click, add="+")
        self.bind("<FocusOut>", self._focus_lost, add="+")
        self.watch = DeviceWatch(
            lambda: self.ui_q.put((lambda r, e: self._output_changed(), None, None)))
        self._last_media = (None, "", 0.0)
        self.media = MediaKeys(
            lambda *a: self.ui_q.put((lambda r, e, a=a: self.media_key(*a), None, None)),
            position=self.engine.position)
        self._bind_media_keys()
        self.after(1500, self._media_report)
        self.after(1000, self._footer_tick)
        self.after(200, self.tick)
        self.after(120, self.spin)
        self.after(4000, self._auto_ytupdate)
        self.set_alpha(self.alpha, save=False)
        if not self.setup_done:
            self.after(400, self.first_run_setup)

    # ---- styling -------------------------------------------------------- #
    def _style(self):
        st = ttk.Style(self)
        st.theme_use("clam")
        st.configure(".", background=C["bg"], foreground=C["fg"], fieldbackground=C["bg"],
                     bordercolor=C["bg"], font=(MONO, 10))
        st.configure("Treeview", background=C["bg"], fieldbackground=C["bg"], foreground=C["fg"],
                     rowheight=24, borderwidth=0, font=(MONO, 10))
        st.map("Treeview",
               background=[("selected", "focus", C["cur_bg"]), ("selected", C["cur_bg_idle"])],
               foreground=[("selected", C["hi"])])
        st.layout("Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
        st.configure("Vertical.TScrollbar", background=C["line"], troughcolor=C["bg"],
                     bordercolor=C["bg"], lightcolor=C["line"], darkcolor=C["line"],
                     arrowcolor=C["faint"], gripcount=0, arrowsize=10)
        st.map("Vertical.TScrollbar", background=[("active", C["faint"])])
        st.configure("Horizontal.TScrollbar", background=C["line"], troughcolor=C["bg"],
                     bordercolor=C["bg"], lightcolor=C["line"], darkcolor=C["line"],
                     arrowcolor=C["faint"], gripcount=0, arrowsize=10)
        st.map("Horizontal.TScrollbar", background=[("active", C["faint"])])
        st.configure("TPanedwindow", background=C["line"])
        st.configure("Sash", sashthickness=2, background=C["line"])

    def _tree_tags(self, tree=None):
        tree = tree or self.tree
        for tag, key in (("all", "claude"), ("artist", "cyan"), ("album", "purple"), ("yt", "red"),
                         ("pls", "yellow"), ("pl", "pl")):
            tree.tag_configure(tag, foreground=C[key])
        tree.tag_configure("drop", background=C["drop_bg"])

    def _rule(self, side="top"):
        f = tk.Frame(self.player_page, height=1, bg=C["line"])
        f.pack(side=side, fill="x")
        return f

    # ---- layout --------------------------------------------------------- #
    def _build(self):
        # everything here is drawn on see-through canvases (Backed) so the theme's
        # picture can sit behind the whole window
        pg = self.player_page = BackCanvas(self)      # the player page (show_page)
        pg.pack(fill="both", expand=True)
        top = BackCanvas(pg)
        top.pack(side="top", fill="x")
        self.theme_btn = BackLabel(top, text="● Themes", fg="claude_hi", padx=16, hover=True,
                                   cursor="hand2")
        self.theme_btn.pack(side="right", fill="y")
        self.theme_btn.bind("<Button-1>", lambda e: self.toggle_theme_menu())
        self.mini_btn = BackLabel(top, text="▬ Mini", fg="claude_hi", padx=16, hover=True,
                                  cursor="hand2")
        self.mini_btn.pack(side="right", fill="y")
        self.mini_btn.bind("<Button-1>", lambda e: self.open_mini())
        self.vis_btn = BackLabel(top, text="► Start Visualizer", fg="claude_hi", padx=16,
                                 hover=True, cursor="hand2")
        self.vis_btn.pack(side="right", fill="y")
        self.vis_btn.bind("<Button-1>", lambda e: self.open_visualizer())
        self.settings_btn = BackLabel(top, text="⚙ Settings", fg="claude_hi", padx=16,
                                      hover=True, cursor="hand2")
        self.settings_btn.pack(side="right", fill="y")
        self.settings_btn.bind("<Button-1>", lambda e: self.open_settings())
        self.header = RichLine(top, size=11)
        self.header.configure(pady=8)
        self.header.pack(side="left", fill="x", expand=True)
        self.header.bind("<Button-3>", self._header_menu)
        self._rule()
        for wd, off in ((self.header, 0), (self.theme_btn, -1), (self.mini_btn, -1),
                        (self.settings_btn, -1), (self.vis_btn, -1)):
            self._sized("header", wd, off)

        # bottom area, packed bottom-up
        self.footer = RichLine(pg, size=9)
        self.footer.configure(pady=4)
        self.footer.pack(side="bottom", fill="x")
        self._rule("bottom")
        self.hints = RichLine(pg, size=9)
        self.hints.configure(pady=6)
        self.hints.pack(side="bottom", fill="x")
        self.hints.set(self._hint_parts())

        self.sugg_box = RichLine(pg, size=10, height=1, bg=C["bg"])
        self.sugg_box.configure(padx=14, pady=4, spacing1=2, spacing3=2)

        self.cmd_frame = BackCanvas(pg)
        box = tk.Frame(self.cmd_frame, bg=C["panel"], highlightthickness=1,
                       highlightbackground=C["claude"], highlightcolor=C["claude"])
        box.pack(fill="x", padx=10, pady=4)
        cmd_fonts = types.SimpleNamespace(font=tkfont.Font(family=MONO, size=11),
                                          symf=tkfont.Font(family=SYM, size=11))
        tk.Label(box, text="❯", font=cmd_fonts.symf, fg=C["claude"], bg=C["panel"],
                 padx=8).pack(side="left")
        self.entry = tk.Entry(box, bd=0, relief="flat", bg=C["panel"], fg=C["fg"],
                              insertbackground=C["claude"], font=cmd_fonts.font,
                              selectbackground=C["cur_bg"], highlightthickness=0)
        self.entry.pack(side="left", fill="x", expand=True, ipady=6)
        self._sized("command", cmd_fonts)
        self._sized("command", self.sugg_box, -1)
        self._sized("footer", self.footer)
        self._sized("footer", self.hints)

        self.log = LogView(pg, lines=7)
        self.log.pack(side="bottom", fill="x")
        self._sized("log", self.log)
        self._rule("bottom")

        now = BackCanvas(pg)
        now.pack(side="bottom", fill="x")
        self.now_line = RichLine(now, size=12)
        self.now_line.pack(fill="x", pady=(6, 0))
        prog = BackCanvas(now)
        prog.pack(fill="x", pady=(4, 2))
        self.pos_lbl = BackLabel(prog, text="0:00", width=7, anchor="w", fg="yellow")
        self.pos_lbl.pack(side="left", padx=(12, 0))
        # 3.4: the song's preset buttons (save / reset / render) sit at the end of the
        # seek row, so they stay visible however many controls the status line shows
        self.preset_line = RichLine(prog, size=10, width=24)
        self.preset_line.pack(side="right", padx=(0, 12))
        self.seekbar = SeekBar(prog, self.seek_fraction)
        self.seekbar.pack(side="left", fill="x", expand=True, padx=6)
        self.len_lbl = BackLabel(prog, text="0:00", width=7, anchor="e", fg="dim")
        self.len_lbl.pack(side="left", padx=(0, 12))
        self.status = RichLine(now, size=10)
        self.status.pack(fill="x", pady=(2, 6))
        self._sized("now", self.now_line)
        for wd in (self.status, self.pos_lbl, self.len_lbl):
            self._sized("status", wd)
        self.status.tag_bind("c_shuffle", "<Button-1>", lambda e: self.toggle_shuffle())
        self.status.tag_bind("c_repeat", "<Button-1>", lambda e: self.cycle_repeat())
        self.status.bind("<MouseWheel>", self._status_wheel)
        self.status.bind("<Configure>", lambda e: self._update_status(), add="+")
        self.status.bind("<Button-4>", lambda e: (setattr(e, "delta", 120), self._status_wheel(e))[1])
        self.status.bind("<Button-5>", lambda e: (setattr(e, "delta", -120), self._status_wheel(e))[1])
        # double-click a control to reset it (speed back to 1.00x, reverb off, ...)
        for k in FX_KEYS:
            self.status.tag_bind("c_" + k, "<Double-Button-1>",
                                 lambda e, k=k: self.set_fx(k, FX_DEFAULTS[k]))
        pl = self.preset_line
        pl.tag_bind("c_save", "<Button-1>", lambda e: self.save_preset())
        pl.tag_bind("c_reset", "<Button-1>", lambda e: self.reset_preset())
        pl.tag_bind("c_render", "<Button-1>", lambda e: self.render_preset())
        for tag in ("c_save", "c_reset", "c_render"):
            pl.tag_bind(tag, "<Enter>", lambda e: pl.configure(cursor="hand2"))
            pl.tag_bind(tag, "<Leave>", lambda e: pl.configure(cursor="arrow"))
        self._sized("status", pl)
        for tag in ["c_shuffle", "c_repeat", "c_vol"] + ["c_" + k for k in FX_KEYS]:
            self.status.tag_bind(tag, "<Enter>", lambda e: self.status.configure(cursor="hand2"))
            self.status.tag_bind(tag, "<Leave>", lambda e: self.status.configure(cursor="arrow"))
        self._rule("bottom")

        panes = ttk.PanedWindow(pg, orient="horizontal")
        panes.pack(side="top", fill="both", expand=True)
        left = BackCanvas(panes)
        self.tree = SideTree(left)
        sb = ttk.Scrollbar(left, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y", padx=(0, 6), pady=6)
        self.tree.pack(side="left", fill="both", expand=True, padx=(6, 0), pady=6)
        self._tree_tags()
        self._sized("side", self.tree)
        self.tree.bind("<<TreeviewSelect>>", lambda e: self.refresh_tracks())
        self.tree.bind("<Button-3>", self._tree_menu)
        panes.add(left, weight=1)

        self.tracklist = TrackList(panes, self.play_cursor, self._track_menu, self._drop,
                                   lambda: self._update_header())
        self.tracklist.empty_msg = "No tracks here.  Type /add to add a music folder."
        panes.add(self.tracklist, weight=3)
        self._sized("list", self.tracklist)

    def _status_wheel(self, e):
        tags = self.status.tag_names(f"@{e.x},{e.y}")
        up = e.delta > 0
        if "c_vol" in tags:
            self.set_volume(self.volume + (0.05 if up else -0.05))
        for k in FX_KEYS:
            if "c_" + k in tags:
                self.set_fx(k, getattr(self, k) + FX[k][6] * (1 if up else -1))
        return "break"

    def _hint_parts(self):
        parts = []
        for key, desc in (("/", "commands"), ("space", "pause"), ("enter", "play"),
                          ("←/→", "seek"), ("n/p", "next/prev"), ("q", "queue"),
                          ("tab", "switch pane"), ("?", "help")):
            parts += [(key, "claude_hi"), (f" {desc}   ", "faint")]
        return parts

    # ---- log ------------------------------------------------------------ #
    def say(self, parts, see=True):
        self.log.add(parts, see)
        if self.mini is not None:
            self.mini.note(parts)

    def ok(self, *parts):
        self.say([("● ", "green")] + list(parts))

    def err(self, msg):
        self.say([("● ", "red"), (msg, "fg")])

    def sub(self, msg, tag="dim"):
        self.say([("  └ ", "faint"), (msg, tag)])

    def _track_parts(self, t):
        return [(t["title"], "fg bold"), ("  ", ""), (t["track_artist"] or t["artist"], "cyan"),
                ("  ·  ", "faint"),
                ("► " + t["album"], "red") if is_stream(t["path"]) else (t["album"], "purple")]

    def meta(self, path):
        """Track dict for a library file or a streamed track."""
        return self.tracks.get(path) or self.yt.get(path)

    def bg(self, work, done):
        """Run work() on a thread, then done(result, error) back on the UI thread."""
        def run():
            try:
                self.ui_q.put((done, work(), None))
            except Exception as e:
                self.ui_q.put((done, None, e))
        threading.Thread(target=run, daemon=True).start()

    # ---- keys ----------------------------------------------------------- #
    def _bind_keys(self):
        def k(fn, arrows=False):
            def handler(e):
                if isinstance(e.widget, tk.Entry):
                    return None
                if self.page != "player" or self._modals:
                    return None         # the editor / theme editor / a dialog has the keys
                try:
                    if e.widget.winfo_toplevel() is not self:
                        return None
                except (AttributeError, tk.TclError):
                    return None
                if arrows and e.widget is self.tree:
                    return None      # let the artist tree expand/collapse
                fn()
                return "break"
            return handler

        vol = self.set_volume
        # 3.7: common media player keys instead of cmus ones
        binds = {
            "<space>": self.toggle_pause, "<Return>": self._enter, "s": self.stop,
            "n": self.next, "p": self.prev,
            "<Control-Right>": self.next, "<Control-Left>": self.prev,
            "m": self.toggle_mute,
            "<Left>": lambda: self.seek_rel(-5), "<Right>": lambda: self.seek_rel(5),
            "<Shift-Left>": lambda: self.seek_rel(-30), "<Shift-Right>": lambda: self.seek_rel(30),
            "<plus>": lambda: vol(self.volume + 0.05), "<equal>": lambda: vol(self.volume + 0.05),
            "<minus>": lambda: vol(self.volume - 0.05),
            "<bracketleft>": lambda: self.set_speed(self.speed - 0.05),
            "<bracketright>": lambda: self.set_speed(self.speed + 0.05),
            "<braceleft>": lambda: self.set_reverb(self.reverb - 0.1),
            "<braceright>": lambda: self.set_reverb(self.reverb + 0.1),
            "<Control-s>": self.toggle_shuffle, "<Control-S>": self.toggle_shuffle,
            "<Control-r>": self.cycle_repeat, "<Control-R>": self.cycle_repeat,
            "<Control-l>": self.reveal_current, "<Control-L>": self.reveal_current,
            "q": self.queue_cursor, "<Delete>": self.remove_cursor,
            "<slash>": lambda: self.open_cmd("/"),
            "<question>": self.c_help, "<F1>": self.c_help, "<Escape>": self._escape,
            "<Tab>": self._switch_pane, "<Shift-Tab>": self._switch_pane,
            "<Control-f>": lambda: self.open_cmd("/search "),
        }
        for seq, fn in binds.items():
            self.bind_all(seq, k(fn, arrows=seq in ("<Left>", "<Right>",
                                                    "<Shift-Left>", "<Shift-Right>")))
        try:
            self.bind_all("<ISO_Left_Tab>", k(self._switch_pane))   # Shift+Tab on X11
        except tk.TclError:
            pass

        en = self.entry
        en.bind("<Return>", lambda e: (self._run_entry(), "break")[1])
        en.bind("<Escape>", lambda e: (self.close_cmd(), "break")[1])
        en.bind("<Tab>", lambda e: (self._complete(), "break")[1])
        en.bind("<Up>", lambda e: (self._sugg_move(-1), "break")[1])
        en.bind("<Down>", lambda e: (self._sugg_move(1), "break")[1])
        en.bind("<BackSpace>", self._entry_backspace)
        en.bind("<KeyRelease>", lambda e: self._update_sugg()
                if e.keysym not in ("Up", "Down", "Tab", "Return", "Escape") else None)

    def _enter(self):
        if self.focus_get() is self.tree:
            self._play_first()
        else:
            self.play_cursor()

    def _escape(self):
        if self.tracklist.collapse():
            return
        if self.log.lines > 7:
            self._expand_log(False)
            self.log.see_end()
        elif self.filter:
            self.c_search("")

    def _switch_pane(self):
        if self.focus_get() is self.tree:
            self.tracklist.text.focus_set()
        else:
            self.tree.focus_set()
            sel = self.tree.selection()
            if sel:
                self.tree.focus(sel[0])

    # ---- command bar ---------------------------------------------------- #
    def _commands(self):
        self.commands = {
            "play": ("[song/artist/album/link]", "Play from your library, else from YouTube",
                     self.c_play),
            "yt": ("<search/link>", "Play from YouTube even if it's in your library", self.c_yt),
            "pause": ("", "Pause playback", lambda a: self.c_pause()),
            "resume": ("", "Resume playback", lambda a: self.c_resume()),
            "skip": ("", "Skip to the next track", lambda a: self.c_skip()),
            "prev": ("", "Back to the previous track", lambda a: self.c_prev()),
            "stop": ("", "Stop playback", lambda a: self.c_stop()),
            "seek": ("<1:23 | +10 | -10>", "Jump to a time in the track", self.c_seek),
            "volume": ("<0-100>", "Set the volume", self.c_volume),
            "speed": ("<0.3-2>", "Playback speed (pitch follows, like a record)", self.c_speed),
            "reverb": ("<0-200>", "Reverb amount in %, 0 = off", self.c_reverb),
            "pitch": ("<-12..12>", "Pitch in semitones, speed stays the same", self.c_pitch),
            "bass": ("<-12..12>", "Bass in dB, 0 = flat", lambda a: self.c_eq("bass", a)),
            "save": ("", "Save the song's effects as its preset", lambda a: self.save_preset()),
            "reset": ("", "Reset the song's effects and forget its preset",
                      lambda a: self.reset_preset()),
            "render": ("", "Render the song's saved preset to a new file",
                       lambda a: self.render_preset()),
            "visualizer": ("", "Start the visualizer (F = full screen, ←/→ = change)",
                           lambda a: self.open_visualizer()),
            "settings": ("", "Choose the player's controls, check for updates",
                         lambda a: self.open_settings()),
            "update": ("", "Check GitHub for a newer Muzakk", lambda a: self.check_update()),
            "shuffle": ("[on|off]", "Toggle shuffle", self.c_shuffle),
            "repeat": ("[off|all|one]", "Set or cycle repeat mode", self.c_repeat),
            "queue": ("[song/album/link]", "Show up next, or add to it (library, else YouTube)",
                      self.c_queue),
            "clearqueue": ("", "Empty the up-next queue", lambda a: self.c_clearqueue()),
            "np": ("", "Show what's playing", lambda a: self.c_np()),
            "search": ("<text>", "Filter the library view", self.c_search),
            "clear": ("", "Clear the filter and this log", lambda a: self.c_clear()),
            "add": ("", "Add a music folder", lambda a: self.add_folder()),
            "addfiles": ("", "Add individual files", lambda a: self.add_files()),
            "rescan": ("", "Re-read tags and drop missing files", lambda a: self.rescan()),
            "remove": ("", "Remove the highlighted track from the library",
                       lambda a: self.remove_cursor()),
            "ytupdate": ("", "Update the YouTube component (yt-dlp)", lambda a: self.c_ytupdate()),
            **({"download": ("[search/link]", "Save to Muzakk Files (selected/playing if empty)",
                             self.c_download)} if DOWNLOADS else {}),
            "editor": ("", "Open the Muzakk Editor", lambda a: self.open_editor()),
            "help": ("", "List commands and keyboard shortcuts", lambda a: self.c_help()),
            "mini": ("", "Mini player on/off", lambda a: self.after_idle(self.toggle_mini)),
            "quit": ("", "Exit " + APP_NAME, lambda a: self.on_close()),
        }
        # 3.3 experimental: never suggested while typing, only listed by /help
        self.experimental = {
            "bpm": ("", "Detect the tempo and key of the song playing", lambda a: self.c_bpm()),
            "bpmmatch": ("[on|off]", "Beat-matched crossfades between songs", self.c_bpmmatch),
            "flow": ("[on|off]", "Auto-DJ: next song chosen by tempo, key and energy",
                     self.c_flow),
            "karaoke": ("[on|off]", "Remove centred vocals (bass and kick stay)",
                        self.c_karaoke),
            "8d": ("[on|off] [secs]", "8D audio: the song circles around your head",
                   self.c_8d),
        }
        self.aliases = {"next": "skip", "n": "skip", "s": "skip", "back": "prev",
                        "previous": "prev", "vol": "volume", "v": "volume", "loop": "repeat",
                        "q": "queue", "find": "search", "filter": "search", "f": "search",
                        "nowplaying": "np", "p": "play", "exit": "quit", "h": "help",
                        "unpause": "resume", "rm": "remove", "cq": "clearqueue",
                        "youtube": "yt"}

    def open_cmd(self, text="/"):
        if not self.cmd_frame.winfo_ismapped():
            self.cmd_frame.pack(side="bottom", fill="x", after=self.hints)
        self.entry.delete(0, "end")
        self.entry.insert(0, text)
        self.entry.icursor("end")
        self.entry.focus_set()
        self.hist_i = None
        self._update_sugg()

    def close_cmd(self):
        self.sugg_box.pack_forget()
        self.cmd_frame.pack_forget()
        self.tracklist.text.focus_set()

    def _entry_backspace(self, e):
        if self.entry.get() in ("", "/") and not self.entry.selection_present():
            self.close_cmd()
            return "break"
        return None

    def _matches(self):
        text = self.entry.get()
        if not text.startswith("/"):
            return [], False
        word, _, rest = text[1:].partition(" ")
        if " " in text:
            name = self.aliases.get(word.lower(), word.lower())
            return ([name] if name in self.commands or name in self.experimental else []), True
        w = word.lower()
        names = [n for n in self.commands if n.startswith(w)]
        if w in self.experimental:          # hidden until the whole name is typed
            names.append(w)
        names += [self.aliases[a] for a in self.aliases
                  if a.startswith(w) and len(w) > 0 and self.aliases[a] not in names]
        return names, False

    def _update_sugg(self):
        names, typed_args = self._matches()
        self.sugg = names
        self.sugg_i = min(self.sugg_i, max(0, len(names) - 1)) if names else 0
        if not names:
            self.sugg_box.pack_forget()
            return
        top = max(0, min(self.sugg_i - 4, len(names) - 9))
        parts = []
        for i, name in enumerate(names[top:top + 9], top):
            args, desc, _ = self.commands.get(name) or self.experimental[name]
            sel = i == self.sugg_i and not typed_args
            head = f"/{name}"
            parts += [("❯ " if sel else "  ", "sym claude"),
                      (head, "claude_hi bold" if sel else "purple"),
                      (" " + args if args else "", "faint"),
                      (" " * self._pad(head, args), ""),
                      (desc, "fg" if sel else "dim"), ("\n", "")]
        parts[-1] = ("", "")
        self.sugg_box.configure(height=len(names[top:top + 9]))
        self.sugg_box.set(parts)
        if not self.sugg_box.winfo_ismapped():
            self.sugg_box.pack(side="bottom", fill="x", after=self.hints)

    def _sugg_move(self, d):
        names, typed_args = self._matches()
        if names and not typed_args and len(names) > 1:
            self.sugg_i = (self.sugg_i + d) % len(names)
            self._update_sugg()
            return
        if not self.cmd_history:            # otherwise walk command history
            return
        if self.hist_i is None:
            self.hist_i = len(self.cmd_history)
        self.hist_i = max(0, min(len(self.cmd_history), self.hist_i + d))
        text = self.cmd_history[self.hist_i] if self.hist_i < len(self.cmd_history) else "/"
        self.entry.delete(0, "end")
        self.entry.insert(0, text)
        self.entry.icursor("end")
        self._update_sugg()

    def _complete(self):
        names, typed_args = self._matches()
        if names and not typed_args:
            self.entry.delete(0, "end")
            self.entry.insert(0, f"/{names[self.sugg_i]} ")
            self.entry.icursor("end")
            self.sugg_i = 0
            self._update_sugg()

    def _run_entry(self):
        text = self.entry.get().strip()
        names, typed_args = self._matches()
        if text.startswith("/") and " " not in text and names and text[1:].lower() not in \
                self.commands and text[1:].lower() not in self.aliases and \
                text[1:].lower() not in self.experimental:
            text = f"/{names[self.sugg_i]}"       # accept highlighted suggestion
        self.close_cmd()
        if text and text != "/":
            self.run_command(text)

    def run_command(self, text):
        if not self.cmd_history or self.cmd_history[-1] != text:
            self.cmd_history.append(text)
        self._expand_log(False)
        self.say([("❯ ", "sym claude"), (text, "dim")])
        if not text.startswith("/"):
            text = "/play " + text                 # bare text = play it, like a bot
        word, _, arg = text[1:].partition(" ")
        name = self.aliases.get(word.lower(), word.lower())
        cmd = self.commands.get(name) or self.experimental.get(name)
        if not cmd:
            close = difflib.get_close_matches(name, list(self.commands), n=1)
            self.err(f"Unknown command /{word}." + (f"  Did you mean /{close[0]}?" if close else ""))
            return
        try:
            cmd[2](arg.strip())
        except Exception as e:                     # never let a command kill the UI
            self.err(f"/{name} failed: {e}")

    # ---- commands ------------------------------------------------------- #
    def find(self, query):
        q = query.casefold().strip()
        words = q.split()
        hits = []
        for t in self.tracks.values():
            title = t["title"].casefold()
            hay = f'{title} {t["artist"]} {t["track_artist"]} {t["album"]}'.casefold()
            if not all(w in hay for w in words):
                continue
            score = 0 if title == q else 1 if q in title else \
                2 if q in t["album"].casefold() or q in t["artist"].casefold() else 3
            hits.append((score, sort_key(t), t))
        hits.sort(key=lambda h: (h[0], h[1]))
        return hits

    def c_play(self, arg):
        if not arg:
            if self.engine.playing and self.engine.paused:
                return self.c_resume()
            if self.engine.playing:
                return self.c_np()
            self.play_cursor() if self.view else self.err("Nothing to play. Try /add first.")
            return
        hits = [] if URL_RE.match(arg) else self.find(arg)
        if not hits:
            return self.yt_play(arg)
        self._yt_req += 1                  # a pending YouTube search must not take over
        start = hits[0][2]
        if hits[0][0] <= 1:            # a song title: play it, continue through its album
            ctx = sorted((t for t in self.tracks.values() if t["album"] == start["album"]
                          and t["artist"] == start["artist"]), key=sort_key)
        else:                          # an artist/album: play everything matching in order
            ctx = sorted((h[2] for h in hits), key=sort_key)
            start = ctx[0]
        self.queue_paths = [t["path"] for t in ctx]
        self.anchor = start["path"]
        self.play_path(start["path"])
        self.tracklist.select_path(start["path"])
        self.ok(("Now playing  ", "dim"), *self._track_parts(start))
        if len(ctx) > 1:
            self.sub(f"{len(ctx)} tracks in this run")

    def c_yt(self, arg):
        if not arg:
            return self.err("Usage: /yt <search text or link>")
        self.yt_play(arg)

    def yt_play(self, query, enqueue=False):
        """Search YouTube (or open a link) in the background, then play or queue it."""
        why = self.youtube.problem()
        if why:
            return self.err(f"YouTube unavailable: {why}.")
        if not enqueue:
            self._yt_req += 1
        req = self._yt_req
        self.say([("○ ", "yellow"), ("Searching YouTube  " if not URL_RE.match(query)
                                     else "Opening link  ", "dim"), (query, "fg")])

        def done(found, e):
            if e:
                self.err(f"YouTube: {e}")
                return self.sub("If YouTube changed something, /ytupdate usually fixes it.")
            if not found:
                return self.err(f'Nothing found on YouTube for "{query}".')
            for m in found:
                if m["path"] not in self.yt or "stream" in m:
                    self.yt[m["path"]] = m
            paths = [m["path"] for m in found]
            for p in paths:
                self.yt[p]["_fresh"] = True       # goes to the top of the history when played
            first = self.yt[paths[0]]
            if len(paths) > 1:                    # a playlist: all of it joins the history now
                self._history_add(paths)
            if enqueue:
                self.up_next += paths
                if len(paths) == 1:
                    self.ok(("Queued  ", "dim"), *self._track_parts(first))
                else:
                    self.ok(("Queued ", "dim"), (f"{len(paths)} tracks", "yellow"),
                            (" from the playlist", "dim"))
                self.sub(f"position {len(self.up_next) - len(paths) + 1} in queue")
                if not self.engine.playing:
                    self.next()
                self._queue_next()
                return
            if req != self._yt_req:
                return                     # a newer /play came in meanwhile
            self.queue_paths, self.anchor = paths, paths[0]
            self.play_path(paths[0])
            self.ok(("Now playing  ", "dim"), *self._track_parts(first))
            if len(paths) > 1:
                self.sub(f"{len(paths)} tracks in this playlist")

        self.bg(lambda: self.youtube.lookup(query), done)

    def c_ytupdate(self, quiet=False):
        if not quiet:
            self.say([("○ ", "yellow"), ("Checking for a newer yt-dlp…", "dim")])

        def done(res, e):
            if e:
                return None if quiet else self.err(f"Update failed: {e}")
            old, new = res
            if not new:
                return None if quiet else self.ok(("yt-dlp is up to date ", "dim"), (old, "green"))
            self.ok(("yt-dlp updated ", "dim"), (f"{old or 'none'} → {new}", "green"))
            if self.youtube._mod is not None:
                self.sub("restart Muzakk Player to start using it")

        self.yt_checked = time.time()
        self.bg(self.youtube.update, done)

    def _auto_ytupdate(self):
        if time.time() - self.yt_checked > 24 * 3600:
            self.c_ytupdate(quiet=True)

    def c_pause(self):
        if self.engine.playing and not self.engine.paused:
            self.engine.pause()
            self.ok(("Paused", "yellow"))
        else:
            self.err("Nothing is playing.")

    def c_resume(self):
        if self.engine.playing and self.engine.paused:
            self._resume()
            self.ok(("Resumed", "green"))
        elif not self.engine.playing:
            self.play_or_restart()
        else:
            self.err("Already playing.")

    def c_skip(self):
        if not self.view and not self.queue_paths and not self.up_next:
            return self.err("Nothing to skip to.")
        self.next()
        if self.current and self.engine.playing:
            self.ok(("Skipped to  ", "dim"), *self._track_parts(self.meta(self.current)))

    def c_prev(self):
        self.prev()
        if self.current:
            self.ok(("Back to  ", "dim"), *self._track_parts(self.meta(self.current)))

    def c_stop(self):
        self.stop()
        self.ok(("Stopped", "red"))

    def c_seek(self, arg):
        if not (self.engine.playing and self.current):
            return self.err("Nothing is playing.")
        try:
            if arg[:1] in "+-" and arg[1:]:
                self.seek_rel(float(arg))
            else:
                secs = 0.0
                for part in arg.split(":"):
                    secs = secs * 60 + float(part)
                self.seek_to(secs)
        except ValueError:
            return self.err("Usage: /seek 1:23   or   /seek +10   or   /seek -10")
        self.ok(("Seeked to ", "dim"), (fmt_time(self.engine.position()), "yellow"))

    def c_volume(self, arg):
        if not arg:
            return self.ok(("Volume ", "dim"), (f"{round(self.volume * 100)}%", "pink"))
        try:
            v = float(arg.rstrip("%"))
        except ValueError:
            return self.err("Usage: /volume 0-100")
        self.set_volume(v / 100)
        self.ok(("Volume ", "dim"), (f"{round(self.volume * 100)}%", "pink"))

    def c_speed(self, arg):
        if arg:
            try:
                v = float(arg.lower().rstrip("x%"))
            except ValueError:
                return self.err("Usage: /speed 0.3-2   (e.g. /speed 0.8 or /speed 1.25x)")
            self.set_speed(v / 100 if arg.endswith("%") else v)
        self.ok(("Speed ", "dim"), (f"{self.speed:.2f}x", "cyan"))

    def c_reverb(self, arg):
        if arg:
            a = arg.lower().rstrip("%")
            try:
                v = 0.0 if a == "off" else float(a)
            except ValueError:
                return self.err("Usage: /reverb 0-200   (percent; 0 or off turns it off)")
            self.set_reverb(v / 100)
        self.ok(("Reverb ", "dim"), (f"{round(self.reverb * 100)}%" if self.reverb else "off",
                                     "purple"))

    def c_pitch(self, arg):
        if arg:
            a = arg.lower().replace("st", "").strip()
            try:
                v = 0.0 if a in ("off", "reset") else float(a)
            except ValueError:
                return self.err("Usage: /pitch -12..12   (semitones; 0 or off resets)")
            self.set_pitch(v)
        self.ok(("Pitch ", "dim"), (f"{self.pitch:+.0f} semitones" if self.pitch else "normal",
                                    "green"))

    def c_eq(self, key, arg):
        if arg:
            a = arg.lower().replace("db", "").strip()
            try:
                v = 0.0 if a in ("off", "reset", "flat") else float(a)
            except ValueError:
                return self.err(f"Usage: /{key} -12..12   (dB; 0 or off is flat)")
            self.set_fx(key, v)
        v = getattr(self, key)
        self.ok((key.capitalize() + " ", "dim"), (fx_text(key, v) if v else "flat", FX[key][7]))
        if not self.fx_shown.get(key, True):
            self.sub(f"The {key} control is hidden in Settings, so it is off.", "faint")

    # ---- experimental (3.3) ------------------------------------------- #
    def _onoff(self, arg, current):
        a = arg.lower().split()[0] if arg.split() else ""
        if a in ("on", "1", "yes"):
            return True
        if a in ("off", "0", "no"):
            return False
        if a:
            return None
        return not current

    def _exp_say(self, name, on, extra=""):
        self.ok(("/" + name, "yellow"), ("  experimental  ", "faint"),
                ("on" if on else "off", "green" if on else "faint"), (extra, "dim"))
        self._update_status()

    def c_bpmmatch(self, arg):
        on = self._onoff(arg, self.exp["bpmmatch"])
        if on is None:
            return self.err("Usage: /bpmmatch [on|off]")
        self.exp["bpmmatch"] = on
        self._exp_say("bpmmatch", on, "   songs blend on the beat; the next one is matched "
                      "to this one's tempo, then eases back" if on else "")
        if not on:
            self.engine.set_mix(None)
        self._queue_next()

    def c_flow(self, arg):
        on = self._onoff(arg, self.exp["flow"])
        if on is None:
            return self.err("Usage: /flow [on|off]")
        self.exp["flow"] = on
        if on:
            todo = [p for p in self._context() if self._ana_key(p) and not self.analysis_of(p)]
            self._exp_say("flow", on, "   next songs follow tempo, key and energy"
                          + (f"; analysing {len(todo)} songs in the background" if todo else ""))
            self._start_crawl()
        else:
            self._crawl = None
            self._exp_say("flow", on)
        self._queue_next()

    def c_karaoke(self, arg):
        on = self._onoff(arg, self.exp["karaoke"])
        if on is None:
            return self.err("Usage: /karaoke [on|off]")
        self.exp["karaoke"] = self.engine.karaoke = on
        self._exp_say("karaoke", on, "   works on songs with the voice in the middle" if on else "")

    def c_8d(self, arg):
        words = arg.lower().split()
        secs = next((w for w in words if w.replace(".", "", 1).isdigit()), None)
        rest = " ".join(w for w in words if w != secs)
        on = self._onoff(rest, self.exp["8d"]) if rest else (True if secs else not self.exp["8d"])
        if on is None:
            return self.err("Usage: /8d [on|off] [seconds per circle]")
        if secs:
            self.engine.orbit_period = max(2.0, min(60.0, float(secs)))
            if self.engine._orb is not None:
                self.engine._orb.period = self.engine.orbit_period
        self.exp["8d"] = self.engine.orbit = on
        per = self.engine.orbit_period
        self._exp_say("8d", on, f"   one circle every {per:g} s, best on headphones" if on else "")

    def c_bpm(self):
        p = self.current
        if not p:
            return self.err("Nothing is playing.")
        if not self._ana_key(p):
            return self.err("/bpm needs the song on disk (download it first).")
        a = self.analysis_of(p)
        if a:
            return self._say_bpm(p, a)
        self.say([("  analysing… ", "faint")])
        self.want_analysis(p, lambda a, p=p: self._say_bpm(p, a) if a else
                           self.err("Could not analyse this song."))

    def _say_bpm(self, path, a):
        t = self.meta(path) or {}
        bits = [(t.get("title", Path(path).name), "claude bold"), ("   ", "")]
        if a.get("bpm"):
            bits += [(f'{a["bpm"]:.1f}', "cyan bold"), (" BPM", "dim")]
        else:
            bits += [("no steady beat found", "faint")]
        bits += [("   key ", "dim"), (key_name(a["key"], a["minor"]), "green"),
                 (f' ({camelot(a["key"], a["minor"])})', "faint")]
        self.ok(*bits)

    # analysis cache: keyed by the file on disk, re-done when the file changes
    def _ana_key(self, path):
        local = self.downloads.get(path) if is_stream(path) else path
        if local and os.path.exists(local):
            return local
        return None

    def _ana_sig(self, local):
        try:
            st = os.stat(local)
            return [st.st_size, int(st.st_mtime)]
        except OSError:
            return None

    def analysis_of(self, path):
        local = self._ana_key(path)
        a = self.analysis.get(local) if local else None
        if a and a.get("v") == ANA_VERSION and a.get("sig") == self._ana_sig(local):
            return a
        return None

    def want_analysis(self, path, then=None):
        """Analyse a song in the background (once); then(result or None) on the UI thread."""
        local = self._ana_key(path)
        if not local:
            return then(None) if then else None
        a = self.analysis_of(path)
        if a:
            return then(a) if then else None
        waiting = self._ana_pending.get(local)
        if waiting is not None:
            if then:
                waiting.append(then)
            return
        self._ana_pending[local] = [then] if then else []
        sig = self._ana_sig(local)

        def work():
            data, sr = decode_audio(local)          # decoded at 44.1 kHz whatever the file
            res = analyze_audio(data, sr)
            res["sr"] = ma.get_file_info(local).sample_rate     # frames are counted in this
            return res

        def done(res, e):
            calls = self._ana_pending.pop(local, [])
            if res:
                res["sig"] = sig
                self.analysis[local] = res
                self._ana_dirty += 1
                if self._ana_dirty >= 10:
                    self._ana_dirty = 0
                    save_json(ANALYSIS_FILE, self.analysis)
            for fn in calls:
                fn(res)
        self.bg(work, done)

    def _start_crawl(self):
        """/flow: analyse the songs of the list playing, one at a time."""
        token = self._crawl = object()

        def step(_res=None):
            if self._crawl is not token or not self.exp["flow"]:
                return
            for p in self._context():
                if self._ana_key(p) and not self.analysis_of(p) \
                        and self._ana_key(p) not in self._ana_pending:
                    return self.want_analysis(p, lambda r: (self._queue_next(), step()))
            self._crawl = None
        step()

    def _mix_plan(self, a_path, b_path, A, B):
        """How to blend song A into song B on the beat (or None)."""
        if not (A.get("bpm") and B.get("bpm")):
            return None
        ra, rb = self.engine.sr or A["sr"], B["sr"]
        step = min((A["bpm"] / (B["bpm"] * m) for m in (0.5, 1, 2)), key=lambda r: abs(r - 1))
        matched = abs(step - 1) <= 0.08
        if not matched:
            step = 1.0
        pa = 60.0 / A["bpm"]
        fade = min(16.0, max(4.0, 16 * pa)) if matched else 6.0
        end = min(A["end"], A["length"]) - 0.25
        at = end - fade
        if matched:                                 # start on a bar line (4 beats)
            k = math.floor((at - A["beat"]) / (4 * pa))
            at = A["beat"] + k * 4 * pa
        if at < max(20.0, A["length"] * 0.4):
            return None
        pb = 60.0 / B["bpm"]
        b0 = max(B["start"], 0.0)
        in_at = B["beat"] + math.ceil((b0 - B["beat"]) / pb - 0.01) * pb if matched else b0
        tb = self.meta(b_path) or {}
        pct = (step - 1) * 100
        info = (f'Blending into {tb.get("title", Path(b_path).name)}  ·  '
                + (f'{A["bpm"]:.0f} → {B["bpm"]:.0f} BPM ({pct:+.1f} %), {fade:.0f} s on the beat'
                   if matched else f'tempos too far apart ({A["bpm"]:.0f} / {B["bpm"]:.0f} BPM), '
                   f'plain {fade:.0f} s crossfade'))
        return {"from": a_path, "path": b_path, "at": int(at * A["sr"]), "in_at": int(in_at * rb),
                "fade": int(fade * ra), "step": step, "settle": int(8 * ra), "info": info}

    def _plan_mix(self):
        """/bpmmatch: analyse this song and the next, then hand the engine a plan."""
        a, b = self.current, self.next_path
        if not (self.exp["bpmmatch"] and a and b and a != b and self.engine.playing):
            return
        if not (self._ana_key(a) and self._ana_key(b)):
            return

        def ready(_r=None):
            if self.current != a or self.next_path != b:
                return
            A, B = self.analysis_of(a), self.analysis_of(b)
            if A and B:
                plan = self._mix_plan(a, b, A, B)
                if plan:
                    self.engine.set_mix(plan)
            elif not A:
                self.want_analysis(a, lambda r: ready() if r else None)
            else:
                self.want_analysis(b, lambda r: ready() if r else None)
        ready()

    def _flow_pick(self, path, cands):
        """/flow: the candidate that follows `path` best (or None)."""
        A = self.analysis_of(path) if path else None
        if not A or not A.get("bpm"):
            return None
        recent = set(self.history[-30:]) | {path}
        best = None
        for p in cands:
            if p in recent:
                continue
            B = self.analysis_of(p)
            if not B or not B.get("bpm"):
                continue
            r = min((A["bpm"] / (B["bpm"] * m) for m in (0.5, 1, 2)), key=lambda r: abs(r - 1))
            ca, cb = camelot(A["key"], A["minor"]), camelot(B["key"], B["minor"])
            na, nb = int(ca[:-1]), int(cb[:-1])
            ring = min((na - nb) % 12, (nb - na) % 12)
            kd = ring + (ca[-1] != cb[-1]) * (1 if ring == 0 else 2)
            ed = abs(math.log((A["energy"] + 1e-4) / (B["energy"] + 1e-4)))
            jitter = random.Random(f"{path}|{p}").uniform(0, 0.5)    # varied but stable
            score = abs(r - 1) / 0.06 + 0.6 * min(kd, 4) + 0.5 * ed + jitter
            if best is None or score < best[0]:
                best = (score, p)
        return best[1] if best else None

    def c_shuffle(self, arg):
        a = arg.lower()
        if a in ("on", "off"):
            if (a == "on") != self.shuffle:
                self.toggle_shuffle()
        elif a:
            return self.err("Usage: /shuffle [on|off]")
        else:
            self.toggle_shuffle()
        self.ok(("Shuffle ", "dim"), ("on", "green") if self.shuffle else ("off", "faint"))

    def c_repeat(self, arg):
        a = arg.lower()
        if a in self.REPEAT_MODES:
            self.repeat = a
            self._update_status()
            self._queue_next()
        elif a:
            return self.err("Usage: /repeat [off|all|one]")
        else:
            self.cycle_repeat()
        self.ok(("Repeat ", "dim"), (self.repeat, "blue" if self.repeat != "off" else "faint"))

    def c_queue(self, arg):
        if not arg:
            if not self.up_next:
                self.ok(("Queue is empty", "dim"))
                if self.meta(self.next_path):
                    self.sub("up next:  " + self.meta(self.next_path)["title"])
                return
            self.ok(("Up next ", "dim"), (f"({len(self.up_next)})", "yellow"))
            for i, p in enumerate(self.up_next[:12], 1):
                t = self.meta(p)
                if t:
                    self.say([(f"  {i:>2}. ", "faint")] + self._track_parts(t))
            if len(self.up_next) > 12:
                self.sub(f"…and {len(self.up_next) - 12} more")
            return
        hits = [] if URL_RE.match(arg) else self.find(arg)
        if not hits:
            return self.yt_play(arg, enqueue=True)
        if hits[0][0] <= 1:
            add = [hits[0][2]]
        else:
            add = sorted((h[2] for h in hits), key=sort_key)
        self.up_next += [t["path"] for t in add]
        if len(add) == 1:
            self.ok(("Queued  ", "dim"), *self._track_parts(add[0]))
        else:
            self.ok(("Queued ", "dim"), (f"{len(add)} tracks", "yellow"), (" matching ", "dim"),
                    (f'"{arg}"', "fg"))
        self.sub(f"position {len(self.up_next) - len(add) + 1} in queue")
        if not self.engine.playing:
            self.next()
        self._queue_next()

    def c_clearqueue(self):
        n = len(self.up_next)
        self.up_next.clear()
        self._queue_next()
        self.ok(("Cleared ", "dim"), (f"{n}", "yellow"), (" queued tracks", "dim"))

    def c_np(self):
        if not self.current or not self.engine.playing:
            return self.ok(("Nothing playing", "dim"))
        t = self.meta(self.current)
        state = ("paused", "yellow") if self.engine.paused else ("playing", "green")
        self.ok(state, ("  ", ""), *self._track_parts(t))
        total = fmt_time(t["length"]) if t["length"] else "live"
        self.sub(f"{fmt_time(self.engine.position())} / {total}", "yellow")
        if is_stream(self.current):
            self.sub(t["web"], "blue")

    def c_search(self, arg):
        self.filter = arg
        self.refresh_tracks()
        if arg:
            self.ok(("Filter ", "dim"), (f'"{arg}"', "yellow"), (f"  {len(self.view)} tracks", "dim"))
            self.sub("Esc or /search with no text to clear")
        else:
            self.ok(("Filter cleared", "dim"))

    def c_clear(self):
        self.filter = ""
        self.refresh_tracks()
        self.log.clear()

    @staticmethod
    def _pad(head, args):
        return max(2, 34 - len(head) - (len(args) + 1 if args else 0))

    def _expand_log(self, on):
        self.log.set_lines(26 if on else 7)

    def c_help(self):
        self._expand_log(True)
        start = self.log.serial
        self.say([("✻ ", "sym claude"), ("Commands", "claude bold"),
                  ("   type / then Tab to complete · plain text = /play · esc closes help",
                   "faint")], see=False)
        self.say([("  /play and /queue look in your library first; anything not there is "
                   "streamed from YouTube (audio only, nothing saved).", "dim")], see=False)
        for name, (args, desc, _) in self.commands.items():
            head = f"/{name}"
            self.say([("  ", ""), (head, "purple"), (" " + args if args else "", "faint"),
                      (" " * self._pad(head, args), ""), (desc, "dim")], see=False)
        self.say([("✻ ", "sym claude"), ("Experimental", "yellow bold"),
                  ("   hidden from suggestions: type the whole name", "faint")], see=False)
        for name, (args, desc, _) in self.experimental.items():
            head = f"/{name}"
            on = self.exp.get(name)
            self.say([("  ", ""), (head, "yellow"), (" " + args if args else "", "faint"),
                      (" " * self._pad(head, args), ""), (desc, "dim"),
                      ("   on" if on else "", "green")], see=False)
        self.say([("✻ ", "sym claude"), ("Keys", "claude bold")], see=False)
        keys = [("space", "play, pause"), ("enter", "play highlighted"),
                ("↑ ↓", "move"), ("pgup pgdn home end", "page, top, bottom"),
                ("← →", "seek 5 s (shift: 30 s)"), ("ctrl+← →", "previous, next"),
                ("n / p", "next, previous"), ("s", "stop"),
                ("+ / -", "volume"), ("m", "mute"),
                ("ctrl+s / ctrl+r", "shuffle, repeat"), ("q", "add highlighted to queue"),
                ("[ / ]", "speed"), ("{ / }", "reverb"),
                ("ctrl+l", "jump to playing track"), ("tab", "switch pane"),
                ("del", "remove from list shown"), ("/", "command bar"),
                ("ctrl+f", "search"), ("esc", "clear filter"), ("? / f1", "help"), ("", ""),
                ("right-click", "song / folder menus"), ("drag", "songs onto a playlist"),
                ("ctrl+click", "add/remove a song"), ("shift+click", "select a range"),
                ("shift+↑↓", "extend selection"), ("ctrl+↑↓", "move, keep selection"),
                ("ctrl+space", "toggle a song"), ("ctrl+a", "select all")]
        for i in range(0, len(keys), 2):
            parts = []
            for key, desc in keys[i:i + 2]:
                parts += [("  " + key.ljust(19), "claude_hi"), (desc.ljust(28), "dim")]
            self.say(parts, see=False)
        self.log.see_item(start)

    # ---- library management -------------------------------------------- #
    def _infer_folders(self):
        """Best guess at the library folders: the common parent of the tracks on each drive."""
        by_drive = {}
        for p in self.tracks:
            by_drive.setdefault(os.path.splitdrive(p)[0].lower(), []).append(os.path.dirname(p))
        out = []
        for dirs in by_drive.values():
            try:
                out.append(os.path.commonpath(dirs))
            except ValueError:
                pass
        return out

    @staticmethod
    def _under(path, folder):
        return os.path.normcase(path).startswith(os.path.normcase(os.path.join(folder, "")))

    def add_folder(self):
        d = self.pick_path("dir", "Add music folder", self.last_dir)
        if d:
            d = os.path.normpath(d)
            self.last_dir = d
            if d not in self.folders:
                self.folders.append(d)
            self._scan([d])
            self.ok(("Scanning ", "dim"), (d, "cyan"))

    def change_folder(self, old):
        d = self.pick_path("dir", f"Replace {old} with",
                           old if os.path.isdir(old) else self.last_dir)
        if not d:
            return
        d = os.path.normpath(d)
        if os.path.normcase(d) == os.path.normcase(old):
            return self.rescan()
        gone = [p for p in self.tracks if self._under(p, old)]
        for p in gone:
            del self.tracks[p]
        self.up_next = [p for p in self.up_next if p not in gone]
        self.folders = [f for f in self.folders if f != old and f != d] + [d]
        self.last_dir = d
        save_json(LIBRARY_FILE, list(self.tracks.values()))
        self.refresh_tree()
        self.ok(("Folder changed  ", "dim"), (old, "faint"), ("  →  ", "dim"), (d, "cyan"))
        if gone:
            self.sub(f"removed {len(gone)} tracks from the old folder (files untouched)")
        self._scan([d])

    def add_files(self):
        fs = self.pick_path("files", "Add music files", self.last_dir,
                            [("Audio", "*.mp3 *.flac *.wav"), ("MP3", "*.mp3"),
                             ("FLAC", "*.flac"), ("WAV", "*.wav")])
        if fs:
            self.last_dir = str(Path(fs[0]).parent)
            self._scan(list(fs))

    def rescan(self):
        """Re-read tags, drop missing files and pick up new files in the library folders."""
        before = len(self.tracks)
        paths = list(self.tracks)
        self.tracks = {p: t for p, t in self.tracks.items() if os.path.exists(p)}
        if before != len(self.tracks):
            self.sub(f"dropped {before - len(self.tracks)} missing files")
        self.refresh_tree()
        folders = [f for f in self.folders if os.path.isdir(f)]
        loose = [p for p in paths if not any(self._under(p, f) for f in folders)]
        self._scan(folders + loose)
        self.ok(("Rescanning ", "dim"), (", ".join(folders) or "library", "cyan"))

    def _scan(self, roots):
        self.scanning += 1
        self._update_header()

        def work():
            found = 0
            for root in roots:
                rp = Path(root)
                files = [rp] if rp.is_file() else (
                    p for p in rp.rglob("*") if p.suffix.lower() in EXTENSIONS)
                for f in files:
                    if f.suffix.lower() not in EXTENSIONS:
                        continue
                    t = read_track(str(f))
                    if t:
                        self.scan_q.put(t)
                        found += 1
            self.scan_q.put(("done", found))

        threading.Thread(target=work, daemon=True).start()

    def _drain_scan(self):
        changed = False
        try:
            while True:
                item = self.scan_q.get_nowait()
                if isinstance(item, tuple):
                    self.scanning -= 1
                    save_json(LIBRARY_FILE, list(self.tracks.values()))
                    self.ok(("Scan finished  ", "dim"), (f"{item[1]} files", "yellow"),
                            ("  ·  library ", "faint"), (f"{len(self.tracks)} tracks", "green"))
                    changed = True
                else:
                    self.tracks[item["path"]] = item
                    changed = True
        except queue.Empty:
            pass
        if changed:
            self.refresh_tree()

    def _songs(self, paths):
        """Log text for one song (its title) or several ("3 songs")."""
        if len(paths) == 1:
            t = self.meta(paths[0])
            return (t["title"] if t else paths[0], "fg")
        return (f"{len(paths)} songs", "yellow")

    def remove_cursor(self):
        """Del: remove the selected songs from whatever list is shown."""
        paths = self.tracklist.selected_paths()
        if not paths:
            return
        kind, name, _ = self._sel()
        if kind == "playlist":
            return self.remove_from_playlist(name, paths)
        if kind == "history":
            return self.remove_from_history(paths)
        paths = [p for p in paths if p in self.tracks]
        if not paths:
            return
        label = self._songs(paths)
        for p in paths:
            self.tracks.pop(p, None)
        gone = set(paths)
        self.up_next = [x for x in self.up_next if x not in gone]
        save_json(LIBRARY_FILE, list(self.tracks.values()))
        self.refresh_tree()
        self.ok(("Removed from library  ", "dim"), label)

    def queue_cursor(self):
        paths = self.tracklist.selected_paths()
        if not paths:
            return
        self.up_next += paths
        if len(paths) == 1:
            self.ok(("Queued  ", "dim"), *self._track_parts(self.meta(paths[0])))
        else:
            self.ok(("Queued  ", "dim"), self._songs(paths))
        if not self.engine.playing:
            self.next()
        self._queue_next()
        if len(paths) == 1:
            self.tracklist.move(1)

    # ---- metadata editing ---------------------------------------------- #
    TAG_FIELDS = [("title", "Title"), ("artist", "Artist"), ("albumartist", "Album artist"),
                  ("album", "Album"), ("tracknumber", "Track #"), ("discnumber", "Disc #"),
                  ("date", "Year"), ("genre", "Genre")]

    def edit_metadata(self, path):
        try:
            audio = mutagen.File(path, easy=True)
        except Exception as e:
            return self.err(f"Cannot read tags of {Path(path).name}: {e}")
        if audio is None:
            return self.err(f"Cannot read tags of {Path(path).name}.")
        tags = easy_tags(audio)
        vals = self.ask_form("Edit metadata", [(k, label, _first(tags, k))
                                               for k, label in self.TAG_FIELDS],
                             note=Path(path).name, ok_text="Save")
        if vals is None:
            return
        playing = self.current == path and self.engine.playing
        pos = self.engine.position() if playing else 0
        try:
            write_tags(audio, vals)
        except Exception as e:
            return self.err(f"Could not save tags: {e}")
        t = read_track(path)
        if t:
            self.tracks[path] = t
        save_json(LIBRARY_FILE, list(self.tracks.values()))
        self.refresh_tree()
        if playing:                 # the file changed under the decoder: reopen it
            self.engine.seek(pos, path)
            self._became_current(path, record=False)
        self.ok(("Saved tags  ", "dim"), *self._track_parts(self.tracks.get(path, t)))

    # ---- Muzakk Files: downloads and moving (test builds only) ---------- #
    def first_run_setup(self):
        """The very first launch: ask where the music is (and scan it), then - in builds
        that can download - where downloads should go. Muzakk never guesses either."""
        steps = 2 if DOWNLOADS else 1
        vals = self.ask_form(
            "Welcome to Muzakk", [("dir", "Music folder", "", "dir")], ok_text="Scan it",
            note=(f"Step 1 of {steps}\n\nWhere is your local music stored?\n"
                  "Muzakk adds that folder to your library and scans it for MP3 and FLAC "
                  "files. You can add more folders later (right-click All Artists)."))
        d = os.path.normpath(vals["dir"]) if vals and vals.get("dir") else ""
        if d and os.path.isdir(d):
            if not any(os.path.normcase(f) == os.path.normcase(d) for f in self.folders):
                self.folders.append(d)
            self.last_dir = d
            self._scan([d])
            self.ok(("Scanning your music  ", "dim"), (d, "cyan"))
        else:
            if d:
                self.err(f"{d} is not a folder.")
            self.sub("No music folder yet - right-click All Artists > Add folder… when ready.")
        if DOWNLOADS:
            self.setup_muzakk_dir(first=True, step=f"Step 2 of {steps}")
        self.setup_done = True
        self._save_settings()

    def setup_muzakk_dir(self, first=False, step=""):
        """Ask where downloads are stored (a Muzakk Files folder is created there)."""
        default = str(Path(self.muzakk_dir).parent) if self.muzakk_dir else ""
        note = ((step + "\n\n" if step else "") + "Where do you want to store your downloads?\n"
                f"Muzakk creates a folder called \"{MUZAKK_DIRNAME}\" there; downloaded songs "
                "(and songs you move with \"Move to Muzakk Files\") are kept in it, sorted as "
                "Artist / Album.")
        if self.muzakk_dir:
            note += (f"\n\nCurrently: {self.muzakk_dir}\n(Changing it does not move "
                     "songs that are already there.)")
        vals = self.ask_form("Welcome to Muzakk" if first else "Downloads folder",
                             [("parent", "Downloads go in", default, "dir")], note=note,
                             ok_text="Use this folder")
        if not vals or not vals["parent"]:
            if first:
                self.sub("No downloads folder yet - you'll be asked again the first time you "
                         "download something.")
            return False
        if not os.path.isdir(os.path.normpath(vals["parent"])):
            self.err(f"{vals['parent']} is not a folder.")
            return False
        parent = Path(os.path.normpath(vals["parent"]))
        d = parent if parent.name.casefold() == MUZAKK_DIRNAME.casefold() else parent / MUZAKK_DIRNAME
        try:
            d.mkdir(parents=True, exist_ok=True)
        except Exception as e:
            self.err(f"Could not create {d}: {e}")
            return False
        self.muzakk_dir = str(d)
        if not any(os.path.normcase(f) == os.path.normcase(str(d)) for f in self.folders):
            self.folders.append(str(d))
        self._save_settings()
        self.ok(("Downloads folder  ", "dim"), (str(d), "cyan"))
        return True

    def _need_muzakk_dir(self):
        if self.muzakk_dir and os.path.isdir(self.muzakk_dir):
            return True
        return self.setup_muzakk_dir()

    def c_download(self, arg):
        if arg:                                   # look it up first, then save it
            def found(metas, e):
                if e:
                    return self.err(f"YouTube: {e}")
                if not metas:
                    return self.err(f'Nothing found on YouTube for "{arg}".')
                for m in metas:
                    self.yt.setdefault(m["path"], m)
                self.download([m["path"] for m in metas])
            self.say([("○ ", "yellow"), ("Looking up  ", "dim"), (arg, "fg")])
            return self.bg(lambda: self.youtube.lookup(arg), found)
        paths = [p for p in self.tracklist.selected_paths() if is_stream(p)]
        if not paths and is_stream(self.current):
            paths = [self.current]
        if not paths:
            return self.err("Select YouTube songs (or play one) first, or use /download <search>.")
        self.download(paths)

    def download(self, paths):
        """Queue YouTube songs for saving into Muzakk Files (one at a time)."""
        if not self._need_muzakk_dir():
            return
        new = []
        for p in paths:
            m = self.yt.get(p)
            if not m or p in self.dl_pending:
                continue
            if m.get("saved") and os.path.exists(m["saved"]):
                self.ok((m["title"], "fg"), (" is already saved  ", "dim"), (m["saved"], "faint"))
                continue
            new.append(p)
        if not new:
            return
        self.dl_pending += new
        if len(new) > 1:
            self.ok(("Downloading ", "dim"), (f"{len(new)} songs", "yellow"),
                    (f" to {MUZAKK_DIRNAME}", "dim"))
        self._update_header()
        self._dl_next()

    def _dl_next(self):
        if self.dl_busy or not self.dl_pending:
            return
        p = self.dl_pending[0]
        m = self.yt[p]
        self.dl_busy = True
        self.say([("○ ", "yellow"), ("Downloading  ", "dim"), (m["title"], "fg")])

        def done(path, e):
            self.dl_busy = False
            self.dl_pending.pop(0)
            if e:
                self.err(f"Download failed: {m['title']}")
                self.sub(str(e)[:200])
            else:
                m["saved"] = path
                self.downloads[p] = path
                self._save_downloads()
                t = read_track(path)
                if t:
                    self.tracks[path] = t
                    save_json(LIBRARY_FILE, list(self.tracks.values()))
                    self.refresh_tree()
                self._save_history()
                self._save_playlists()
                self.ok(("Saved  ", "dim"), *self._track_parts(t or m))
                self.sub(path, "faint")
            self._update_header()
            self._dl_next()

        root = self.muzakk_dir
        self.bg(lambda: youtube_download(self.youtube, m, root), done)

    def move_to_muzakk(self, paths):
        """Move local files into Muzakk Files/Artist/Album (or Artist/ without an album)."""
        paths = [p for p in paths if p in self.tracks]
        if not paths or not self._need_muzakk_dir():
            return
        plan = []
        for p in paths:
            t = self.tracks[p]
            dest = muzakk_folder(self.muzakk_dir, t["artist"], t["album"]) / Path(p).name
            if os.path.normcase(os.path.abspath(p)) != os.path.normcase(str(dest)):
                plan.append((p, dest))
        if not plan:
            return self.ok(("Already in ", "dim"), (MUZAKK_DIRNAME, "cyan"))
        what = f'"{self.tracks[plan[0][0]]["title"]}"' if len(plan) == 1 else f"{len(plan)} songs"
        if not self.ask_yes_no(
                f"Move to {MUZAKK_DIRNAME}",
                f"Move {what} into\n{self.muzakk_dir}\n\nThe files are moved (not copied) "
                "from where they are now, into Artist / Album folders.", yes="Move"):
            return
        resume = None
        if self.current in {src for src, _ in plan} and self.engine.playing:
            resume = (self.current, self.engine.position(), self.engine.paused)
            self.engine.stop()          # Windows can't move a file that is open
        self.say([("○ ", "yellow"), ("Moving  ", "dim"), (what, "fg")])

        def work():
            moved, failed = {}, []
            for src, dest in plan:
                try:
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    target = unique_path(dest)
                    shutil.move(src, target)
                    moved[src] = str(target)
                except Exception as e:
                    failed.append((src, str(e)))
            return moved, failed

        def done(res, e):
            moved, failed = res if res else ({}, [(s, str(e)) for s, _ in plan])
            self._rename_paths(moved)
            if resume:
                path = moved.get(resume[0], resume[0])
                try:
                    self.engine.play(path, resume[1], paused=resume[2])
                    self._became_current(path, record=False)
                except Exception as ex:
                    self.err(f"Could not resume playback: {ex}")
            if moved:
                self.ok(("Moved  ", "dim"), self._songs(list(moved.values())),
                        ("  to  ", "dim"), (self.muzakk_dir, "cyan"))
            for src, msg in failed:
                self.err(f"Could not move {Path(src).name}: {msg}")

        self.bg(work, done)

    def _rename_paths(self, moved):
        """Files changed location: update the library, lists, queue and playback state."""
        if not moved:
            return
        f = lambda p: moved.get(p, p)      # noqa: E731
        self.downloads = {yp: moved.get(f, f) for yp, f in self.downloads.items()}
        for yp, f in self.downloads.items():
            if yp in self.yt:
                self.yt[yp]["saved"] = f
        self._save_downloads()
        self._save_history()
        for old, new in moved.items():
            t = self.tracks.pop(old, None)
            if t:
                t["path"] = new
                self.tracks[new] = t
        self.up_next = [f(p) for p in self.up_next]
        self.queue_paths = [f(p) for p in self.queue_paths]
        self.history = [f(p) for p in self.history]
        self.anchor, self.current = f(self.anchor), f(self.current)
        self.playlists = {n: [f(p) for p in ps] for n, ps in self.playlists.items()}
        self.tracklist.sel = {f(p) for p in self.tracklist.sel}
        self.tracklist.playing = f(self.tracklist.playing)
        save_json(LIBRARY_FILE, list(self.tracks.values()))
        self._save_playlists()
        self._save_settings()
        self.refresh_tree()
        self._queue_next()

    # ---- downloaded YouTube songs --------------------------------------- #
    def _dl_reindex(self):
        self._dl_local = {os.path.normcase(f): yp for yp, f in self.downloads.items()}

    def _save_downloads(self):
        self._dl_reindex()
        save_json(DOWNLOADS_FILE, {yp: self._yt_saved(self.yt[yp])
                                   for yp in self.downloads if yp in self.yt})

    def source_of(self, path):
        """What the Source column says: local, youtube, downloaded (YouTube + on disk)
        or muzakked (saved from the Muzakk Editor)."""
        t = self.tracks.get(path)
        if t and t.get("muzakked"):
            return "muzakked"
        if is_stream(path):
            f = self.downloads.get(path)
            return "downloaded" if f and os.path.exists(f) else "youtube"
        return "downloaded" if os.path.normcase(path) in self._dl_local else "local"

    def _local_for(self, yp):
        """Engine hook (any thread): the downloaded file to play for a YouTube song."""
        f = self.downloads.get(yp)
        if not f:
            return None
        if os.path.exists(f):
            return f
        self.engine.events.put(("fallback", yp))
        return None

    def _download_lost(self, yp):
        """A downloaded file disappeared: forget it and stream from YouTube again."""
        f = self.downloads.pop(yp, None)
        if f is None:
            return
        m = self.yt.get(yp)
        if m:
            m.pop("saved", None)
        self._save_downloads()
        self._save_history()
        self._save_playlists()
        if f in self.tracks and not os.path.exists(f):
            self.tracks.pop(f)
            save_json(LIBRARY_FILE, list(self.tracks.values()))
            self.refresh_tree()
        else:
            self.refresh_tracks()
        self.flash("downloaded file missing - streaming from YouTube instead")
        self.err(f'Downloaded file missing: {m["title"] if m else yp}')
        self.sub(f"{f}  ->  streaming from YouTube", "faint")

    def flash(self, text, secs=5):
        """Show a red failure message in the status bar for a few seconds."""
        self._flash = (text, time.time() + secs)
        self._update_status()

    # ---- YouTube history ----------------------------------------------- #
    @staticmethod
    def _yt_saved(m):
        return {k: v for k, v in m.items() if k not in ("stream", "headers", "at", "_fresh")}

    def _save_history(self):
        save_json(HISTORY_FILE, [self._yt_saved(self.yt[p]) for p in self.history_yt])

    def _record_history(self, path):
        """A YouTube song started. New searches/links go to the top; songs replayed
        from the history list (or a playlist) keep their place."""
        m = self.yt.get(path)
        if not m:
            return
        fresh = m.pop("_fresh", False)
        if path in self.history_yt:
            if not fresh:
                return
            self.history_yt.remove(path)
        self.history_yt.insert(0, path)
        del self.history_yt[HISTORY_MAX:]
        self._save_history()
        if self._sel()[0] == "history":
            self.refresh_tracks()

    def _history_add(self, paths):
        """Put several YouTube songs (a playlist link) at the top of the history at
        once, in playlist order, without waiting for each one to be played."""
        paths = [p for p in dict.fromkeys(paths) if p in self.yt]
        for p in paths:
            self.yt[p].pop("_fresh", None)
        gone = set(paths)
        self.history_yt = paths + [p for p in self.history_yt if p not in gone]
        del self.history_yt[HISTORY_MAX:]
        self._save_history()
        if self._sel()[0] == "history":
            self.refresh_tracks()

    def remove_from_history(self, paths):
        paths = [p for p in ([paths] if isinstance(paths, str) else paths) if p in self.history_yt]
        if paths:
            label = self._songs(paths)
            gone = set(paths)
            self.history_yt = [p for p in self.history_yt if p not in gone]
            self._save_history()
            self.refresh_tracks()
            self.ok(("Removed from YouTube history  ", "dim"), label)

    # ---- playlists ----------------------------------------------------- #
    def _save_playlists(self):
        yt = {p: self._yt_saved(self.yt[p]) for ps in self.playlists.values()
              for p in ps if p in self.yt}
        save_json(PLAYLISTS_FILE, {"lists": self.playlists, "yt": yt})

    def _ask_playlist_name(self, title, current=""):
        while True:
            vals = self.ask_form(title, [("name", "Name", current)], ok_text="OK")
            if not vals or not vals["name"]:
                return None
            name = vals["name"]
            if name == current or name not in self.playlists:
                return name
            self.err(f'There is already a playlist called "{name}".')
            current = name

    def new_playlist(self, with_path=None):
        name = self._ask_playlist_name("New playlist")
        if not name:
            return None
        self.playlists[name] = []
        self._save_playlists()
        self.refresh_tree()
        self.ok(("Created playlist  ", "dim"), (name, "yellow"))
        if with_path:
            self.add_to_playlist(name, with_path)
        return name

    def rename_playlist(self, name):
        new = self._ask_playlist_name("Rename playlist", name)
        if not new or new == name:
            return
        self.playlists = {(new if k == name else k): v for k, v in self.playlists.items()}
        self._save_playlists()
        self.refresh_tree()
        self.tree.selection_set("p\u0001" + new)
        self.ok(("Renamed playlist  ", "dim"), (name, "faint"), ("  →  ", "dim"), (new, "yellow"))

    def delete_playlist(self, name):
        if not self.ask_yes_no("Delete playlist", f'Delete the playlist "{name}"?\n'
                               "(The songs themselves are not affected.)", yes="Delete"):
            return
        self.playlists.pop(name, None)
        self._save_playlists()
        self.tree.selection_set(PLAYLISTS)
        self.refresh_tree()
        self.ok(("Deleted playlist  ", "dim"), (name, "yellow"))

    def add_to_playlist(self, name, paths):
        """Append songs (one path or a list) to a playlist, skipping ones already in it."""
        paths = [paths] if isinstance(paths, str) else list(paths)
        songs = self.playlists.setdefault(name, [])
        new = [p for p in dict.fromkeys(paths) if p not in songs and self.meta(p)]
        dupes = len(paths) - len(new)
        if not new:
            return self.ok(self._songs(paths), (" already in ", "dim"), (name, "yellow"))
        songs += new
        self._save_playlists()
        if self._sel()[:2] == ("playlist", name):
            self.refresh_tracks()
        self.ok(("Added  ", "dim"), self._songs(new), ("  to  ", "dim"), (name, "yellow"))
        if dupes:
            self.sub(f"{dupes} already in the playlist, skipped")

    def remove_from_playlist(self, name, paths):
        paths = [paths] if isinstance(paths, str) else paths
        paths = [p for p in paths if p in self.playlists.get(name, [])]
        if paths:
            label = self._songs(paths)
            gone = set(paths)
            self.playlists[name] = [p for p in self.playlists[name] if p not in gone]
            self._save_playlists()
            self.refresh_tracks()
            self.ok(("Removed  ", "dim"), label, ("  from  ", "dim"), (name, "yellow"))

    def _drop(self, path, x, y, released):
        """Track-list rows (path = list of paths) are being dragged; playlists accept them."""
        target = None
        if self.winfo_containing(x, y) is self.tree:
            row = self.tree.identify_row(y - self.tree.winfo_rooty())
            if row == PLAYLISTS or row.startswith("p\u0001"):
                target = row
        if target != self._drop_hl:
            for iid, on in ((self._drop_hl, False), (target, True)):
                if iid and self.tree.exists(iid):
                    base = "pls" if iid == PLAYLISTS else "pl"
                    self.tree.item(iid, tags=(base, "drop") if on else (base,))
            self._drop_hl = target
        if released:
            if self._drop_hl and self.tree.exists(self._drop_hl):
                self.tree.item(self._drop_hl, tags=("pls" if self._drop_hl == PLAYLISTS else "pl",))
            self._drop_hl = None
            if target == PLAYLISTS:
                self.new_playlist(with_path=path)
            elif target:
                self.add_to_playlist(target[2:], path)

    # ---- context menus and dialogs -------------------------------------- #
    def _menu(self, parent=None):
        return tk.Menu(parent or self, tearoff=0, bg=C["panel"], fg=C["fg"], bd=0,
                       activebackground=C["cur_bg"], activeforeground=C["hi"],
                       disabledforeground=C["faint"], font=(MONO, 10))

    def popup_menu(self, m, x, y):
        """Show a context menu at the pointer.

        On X11 (Linux) the menu opens on the right-button PRESS, right under the
        pointer, and Tk then treats the RELEASE of that same click as a choice:
        it ran the first entry and closed the menu unless the button was held.
        So the menu opens 2 px away and the opening click's release is swallowed.
        Press-drag-release onto an entry still works."""
        if self.tk.call("tk", "windowingsystem") != "x11":
            m.tk_popup(x, y)
            return
        t0 = time.monotonic()

        def release(e):
            if time.monotonic() - t0 < 0.3 or (abs(e.x_root - x) < 6 and abs(e.y_root - y) < 6):
                m.activate("none")
                self.tk.call("set", "tk::Priv(window)", str(m))
                return "break"

        m.bind("<ButtonRelease-3>", release)
        m.tk_popup(x + 2, y + 2)

    def _playlist_menu(self, parent, path):
        sub = self._menu(parent)
        for name in self.playlists:
            sub.add_command(label=name, command=lambda n=name: self.add_to_playlist(n, path))
        if self.playlists:
            sub.add_separator()
        sub.add_command(label="New playlist…", command=lambda: self.new_playlist(with_path=path))
        return sub

    def _copy_links(self, paths):
        links = [self.yt[p]["web"] for p in paths if p in self.yt]
        self.clipboard_clear()
        self.clipboard_append("\n".join(links))
        self.ok(("Copied  ", "dim"), (links[0], "blue") if len(links) == 1
                else (f"{len(links)} YouTube links", "yellow"))

    # ---- themes and transparency ------------------------------------- #
    def _palette(self, name):
        if name == "Custom":
            base = {k: (self.custom_base or {}).get(k, THEME_BASE["Claude"][k])
                    for k, _ in THEME_ROLES}
            return derive_palette(base)
        return THEMES[name]

    def apply_theme(self, name, base=None):
        """Switch theme live: every open window is recoloured in place."""
        if name == "Custom":
            if base:
                self.custom_base = {k: v.lower() for k, v in base.items()}
            if not self.custom_base:
                return
        remap = set_palette(self._palette(name))
        self.theme = name
        THEME_STATE.update(name=name, solid_sel=name in SOLID_SELECTION)
        self.configure(bg=C["bg"])
        recolor(self, remap)
        refresh_headings()
        self._style()
        self._tree_tags()
        self.seekbar.redraw(True)
        self.tracklist.render()
        self._load_background()
        self._update_header()
        self._update_now()
        self._update_status()
        self._update_footer()
        if self.designer is not None:
            self.designer.player_preview.refresh()
        if self.editor is not None:
            self.editor.apply_theme()
        if self.mini is not None:
            self.mini.retheme()
        self._save_settings()

    def set_alpha(self, a, save=True):
        """Window transparency, 10 - 100 % (all Muzakk windows)."""
        self.alpha = max(0.1, min(1.0, a))
        for w in [self] + ([self.mini.win] if self.mini is not None else []):
            try:
                w.attributes("-alpha", self.alpha)
            except tk.TclError:
                pass
        if save:
            self._save_settings()

    def toggle_theme_menu(self, cols=1):
        if self._theme_pop is not None and self._theme_pop.winfo_exists():
            return self._close_theme_menu()
        p = self._theme_pop = tk.Frame(self, bg=C["line"])     # floats inside the window
        self._pop_t = time.monotonic()
        inner = tk.Frame(p, bg=C["panel"], padx=14, pady=12)
        inner.pack(padx=1, pady=1)
        close = tk.Label(inner, text="×", font=(MONO, 14, "bold"), fg=C["dim"], bg=C["panel"],
                         cursor="hand2", padx=6)
        close.place(relx=1.0, x=-2, y=0, anchor="ne")
        close.bind("<Enter>", lambda e: close.configure(fg=C["hi"], bg=C["btn_hover"]))
        close.bind("<Leave>", lambda e: close.configure(fg=C["dim"], bg=C["panel"]))
        close.bind("<ButtonRelease-1>", lambda e: self._close_theme_menu())

        def head(text, top=0):
            heading(inner, text, "panel", size=9).pack(anchor="w", pady=(top, 4))

        # the knob takes whichever colour stands out most against the menu
        knob, knob2 = sorted((C["claude"], C["claude_hi"], C["fg"], C["hi"]),
                             key=lambda c: -contrast(c, C["panel"]))[:2]

        def slider(lo, hi, value, on_slide):
            row = tk.Frame(inner, bg=C["panel"])
            row.pack(fill="x")
            val = tk.Label(row, text=f"{value}%", width=5, font=(MONO, 10),
                           fg=C["claude_hi"], bg=C["panel"])

            def slide(v):
                on_slide(int(float(v)))
                val.configure(text=f"{int(float(v))}%")
            sc = tk.Scale(row, from_=lo, to=hi, orient="horizontal", showvalue=0, length=210,
                          bd=0, highlightthickness=0, bg=knob, troughcolor=C["line"],
                          activebackground=knob2, sliderrelief="flat", sliderlength=18,
                          width=12)
            sc.set(value)
            sc.configure(command=slide)
            sc.pack(side="left")
            val.pack(side="left", padx=(8, 0))

        head("TRANSPARENCY")
        slider(10, 100, round(self.alpha * 100), lambda v: self.set_alpha(v / 100, save=False))
        head("THEME", 12)
        names = list(THEMES) + ["Custom"]
        tbox = tk.Frame(inner, bg=C["panel"])
        tbox.pack(fill="x")
        per = -(-len(names) // cols)
        for c in range(cols):
            col = tk.Frame(tbox, bg=C["panel"])
            col.pack(side="left", anchor="n", padx=(0, 12) if c < cols - 1 else 0)
            for name in names[c * per:(c + 1) * per]:
                self._theme_row(col, name)

        head("BACKGROUND PICTURE", 12)
        if Image is None:
            tk.Label(inner, text="needs the Pillow package", font=(MONO, 9), fg=C["faint"],
                     bg=C["panel"]).pack(anchor="w")
        else:
            row = tk.Frame(inner, bg=C["panel"])
            row.pack(fill="x", pady=(0, 6))

            def button(text, cmd):
                b = tk.Label(row, text=text, font=(MONO, 9, "bold"), fg=title_ink("btn"),
                             bg=C["btn"], padx=9, pady=4, cursor="hand2")
                b.pack(side="left", padx=(0, 6))
                b.bind("<Enter>", lambda e: b.configure(bg=C["btn_hover"]))
                b.bind("<Leave>", lambda e: b.configure(bg=C["btn"]))
                b.bind("<ButtonRelease-1>", lambda e: (self._close_theme_menu(), cmd()))
            button("Choose picture…", self.choose_background)
            if self.theme in THEME_BACKGROUNDS and self.theme in self.backgrounds:
                button("Built-in", self.default_background)
            if self.background_path():
                button("None", self.clear_background)
            tk.Label(row, text=("yours" if self.backgrounds.get(self.theme) else
                                "built-in" if self.background_path() else "no picture"),
                     font=(MONO, 9), fg=C["dim"], bg=C["panel"]).pack(side="left")
            tk.Label(inner, text="picture opacity (over the theme's background colour)",
                     font=(MONO, 9), fg=C["dim"], bg=C["panel"]).pack(anchor="w")
            slider(0, 100, round((1 - self.bg_dim) * 100),
                   lambda v: self.set_bg_dim(1 - v / 100))

        # 3.4: the font moved into the theme editor; one big button opens it
        ed = self.flat_button(inner, "✻  Theme Editor",
                              lambda: (self._close_theme_menu(), self.open_designer()),
                              "claude_hi", size=12)
        ed.configure(pady=10, highlightbackground=C["claude"], fg=title_ink("btn"))
        ed.pack(fill="x", pady=(14, 0))

        p.update_idletasks()
        ph = p.winfo_reqheight()
        x = self.theme_btn.winfo_rootx() - self.winfo_rootx() + self.theme_btn.winfo_width()
        y = self.theme_btn.winfo_rooty() - self.winfo_rooty() + self.theme_btn.winfo_height()
        if cols == 1 and y + ph > self.winfo_height():     # too tall: themes in two columns
            self._close_theme_menu()
            return self.toggle_theme_menu(cols=cols + 1)
        y = max(0, min(y, self.winfo_height() - ph))
        p.place(x=x, y=y, anchor="ne")
        p.lift()
        p.bind("<Escape>", lambda e: self._close_theme_menu())
        p.focus_set()

    def _global_click(self, e):
        """Any click outside the Themes menu closes it."""
        p = self._theme_pop
        if p is None:
            return
        w = str(e.widget)
        if w != str(p) and not w.startswith(str(p) + ".") and e.widget is not self.theme_btn:
            self._close_theme_menu()

    def _focus_lost(self, e=None):
        """Another program was clicked while the Themes menu is open: close it."""
        if self._theme_pop is not None and time.monotonic() - self._pop_t > 0.5:
            self.after(150, self._close_if_unfocused)

    def _close_if_unfocused(self):
        if self._theme_pop is None:
            return
        try:
            away = self.focus_displayof() is None
        except (KeyError, tk.TclError):
            away = False
        if away:
            self._close_theme_menu()

    def _theme_row(self, parent, name):
        cur = name == self.theme
        pal = self._palette(name) if name != "Custom" or self.custom_base else None
        row = tk.Frame(parent, bg=C["panel"], cursor="hand2", padx=4, pady=3)
        row.pack(fill="x")
        dot = tk.Label(row, text="●" if cur else "○", font=(MONO, 10),
                       fg=C["claude"] if cur else C["faint"], bg=C["panel"])
        dot.pack(side="left")
        lab = tk.Label(row, text=" " + (name + "…" if name == "Custom" else name).ljust(17),
                       font=(MONO, 10, "bold" if cur else "normal"),
                       fg=C["hi"] if cur else C["fg"], bg=C["panel"])
        lab.pack(side="left")
        parts = [row, dot, lab]
        if pal:
            sw = tk.Frame(row, bg=C["panel"])
            sw.pack(side="left", padx=(4, 0))
            for key in ("bg", "panel", "fg", "claude", "cur_bg", "cyan", "purple"):
                f = tk.Frame(sw, width=12, height=14, bg=pal[key], highlightthickness=1,
                             highlightbackground=C["line"])
                f.pack(side="left", padx=1)
                parts.append(f)
            parts.append(sw)
        elif name == "Custom":
            hint = tk.Label(row, text="design your own", font=(MONO, 9), fg=C["faint"],
                            bg=C["panel"])
            hint.pack(side="left", padx=(4, 0))
            parts.append(hint)
        bgs = [w for w in parts if w.cget("bg") == C["panel"]]

        def hover(on):
            for w in bgs:
                w.configure(bg=C["btn_hover"] if on else C["panel"])
        for w in parts:
            w.bind("<Enter>", lambda e: hover(True))
            w.bind("<Leave>", lambda e: hover(False))
            w.bind("<ButtonRelease-1>", lambda e, n=name: self._choose_theme(n))

    def _close_theme_menu(self):
        p, self._theme_pop = self._theme_pop, None
        if p is not None:
            try:
                p.destroy()
            except tk.TclError:
                pass
            self._save_settings()

    def _choose_theme(self, name):
        self._close_theme_menu()
        if name == "Custom":
            if self.custom_base:
                self.apply_theme("Custom")
            self.open_designer()
        else:
            self.apply_theme(name)
            self.ok(("Theme  ", "dim"), (name, "claude_hi"))

    def open_visualizer(self):
        if self.mini is not None:
            self.close_mini()
        if self.visualizer is None:
            self.visualizer = Visualizer(self)
        self.visualizer.start()

    def open_designer(self):
        if self.mini is not None:
            self.close_mini()
        if self.designer is None:
            self.designer = ThemeDesigner(self)
        self.show_page("designer")

    # ---- pages: the player, the Muzakk Editor, the theme editor --------- #
    def show_page(self, name):
        """Show one page in the window: "player", "editor" or "designer"."""
        pages = {"player": self.player_page, "editor": getattr(self.editor, "win", None),
                 "designer": getattr(self.designer, "win", None),
                 "visualizer": getattr(self.visualizer, "win", None)}
        self._close_theme_menu()
        for n, w in pages.items():
            if w is not None and n != name and w.winfo_exists():
                w.pack_forget()
        pages[name].pack(fill="both", expand=True)
        self.page = name
        self._fit_page(pages[name])
        if name == "player":
            self.tracklist.text.focus_set()
            self._update_now()

    def _maximized(self):
        try:
            return self.state() == "zoomed" or bool(self.attributes("-zoomed"))
        except tk.TclError:
            return False

    def _fit_page(self, page):
        """The editor pages need more room than the player: grow the window to fit
        (within the screen) and give the old size back on the way home."""
        if self._maximized():
            return
        self.update_idletasks()
        w, h = self.winfo_width(), self.winfo_height()
        if page is self.player_page:
            if self._grown and (w, h) == self._grown[1]:     # not resized since
                self.geometry("%dx%d" % self._grown[0])
            self._grown = None
            return
        nw = max(w, min(page.winfo_reqwidth(), self.winfo_screenwidth() - 60))
        nh = max(h, min(page.winfo_reqheight(), self.winfo_screenheight() - 100))
        if (nw, nh) != (w, h):
            before = self._grown[0] if self._grown else (w, h)
            self.geometry(f"{nw}x{nh}")
            self._grown = (before, (nw, nh))

    def page_bar(self, parent, title, back):
        """The top of the editor pages: a big Go Back button and the page title."""
        bar = tk.Frame(parent, bg=C["bg"], padx=12, pady=10)
        bar.pack(side="top", fill="x")
        b = self.flat_button(bar, "←  Go Back to Muzakk Player", back, size=12)
        b.configure(padx=22, pady=9, highlightbackground=C["claude"], fg=title_ink("btn"))
        _HEADINGS.append((b, "btn"))
        b.pack(side="left")
        heading(bar, title, "bg", size=13, sym=True).pack(side="left", padx=(20, 0))
        tk.Frame(parent, height=1, bg=C["line"]).pack(side="top", fill="x")
        return bar

    def flat_button(self, parent, text, cmd, key="fg", size=10):
        """A flat themed button; key is the palette colour of its text."""
        b = tk.Button(parent, text=text, command=cmd, font=(MONO, size, "bold"), fg=C[key],
                      bg=C["btn"], activebackground=C["cur_bg"], activeforeground=C["hi"],
                      relief="flat", bd=0, highlightthickness=1, highlightbackground=C["line"],
                      highlightcolor=C["line"], padx=14, pady=5, cursor="hand2", takefocus=0)
        b.bind("<Enter>", lambda e: b.configure(bg=C["btn_hover"]))
        b.bind("<Leave>", lambda e: b.configure(bg=C["btn"]))
        return b

    # ---- fonts ---------------------------------------------------------- #
    def mono_families(self):
        if self._fams is None:
            out = {MONO}
            for fam in tkfont.families(self):
                if fam.startswith("@"):
                    continue
                try:
                    if tkfont.Font(root=self, family=fam, size=10).metrics("fixed"):
                        out.add(fam)
                except tk.TclError:
                    pass
            self._fams = sorted(out, key=str.casefold)
        return self._fams

    def set_font(self, family, save=True):
        """Switch the app's font live (every widget, canvas and named font)."""
        old = MONO
        self.font_pick = None if family == self.font_default else family
        if family != old:
            _set_mono(family)
            for name in tkfont.names(self):
                try:
                    f = tkfont.nametofont(name, root=self)
                    if f.cget("family") == old:
                        f.configure(family=family)
                except tk.TclError:
                    pass
            refont(self, old, family)
            self._style()

            def refit(w):
                if hasattr(w, "refit"):
                    w.refit()
                for ch in w.winfo_children():
                    refit(ch)
            refit(self)
            if self.editor is not None:
                self.editor.redraw()
        if save:
            self._save_settings()

    def font_size(self, area):
        return self.font_sizes.get(area, FONT_DEFAULTS[area])

    def _sized(self, area, w, offset=0):
        """Let a widget follow the font size of an area of the player. The widget keeps
        its fonts in .font / .bold / .symf (tkfont.Font) and may have a refit()."""
        self._font_users.setdefault(area, []).append((w, offset))
        self._resize_fonts(w, self.font_size(area) + offset)

    @staticmethod
    def _resize_fonts(w, size):
        size = max(6, size)
        for attr in ("font", "bold", "symf"):
            f = getattr(w, attr, None)
            if isinstance(f, tkfont.Font) and f.cget("size") != size:
                f.configure(size=size)
        if hasattr(w, "refit"):
            w.refit()

    def set_font_size(self, area, size, save=True):
        """Change the font size of one area of the player (live)."""
        size = max(FONT_SIZE_MIN, min(FONT_SIZE_MAX, int(size)))
        if size == FONT_DEFAULTS[area]:
            self.font_sizes.pop(area, None)
        else:
            self.font_sizes[area] = size
        users = []
        for w, off in self._font_users.get(area, []):
            try:
                if hasattr(w, "winfo_exists") and not w.winfo_exists():
                    continue
            except tk.TclError:
                continue
            users.append((w, off))
            self._resize_fonts(w, size + off)
        self._font_users[area] = users
        if save:
            self._save_settings()

    def font_picker(self, parent, bg_key="bg", height=12):
        """The list of monospace fonts; clicking one switches the app to it."""
        f = tk.Frame(parent, bg=C[bg_key])
        box = tk.Frame(f, bg=C[bg_key])
        box.pack(fill="both", expand=True)
        fams = self.mono_families()
        lb = tk.Listbox(box, height=height, width=24, font=(MONO, 10), bd=0,
                        bg=C["panel" if bg_key == "bg" else "bg"], fg=C["fg"],
                        selectbackground=C["cur_bg"], selectforeground=C["hi"],
                        highlightthickness=1, highlightbackground=C["line"],
                        highlightcolor=C["claude"], activestyle="none", exportselection=False)
        sb = ttk.Scrollbar(box, orient="vertical", command=lb.yview)
        lb.configure(yscrollcommand=sb.set)
        lb.pack(side="left", fill="both", expand=True)
        sb.pack(side="left", fill="y")
        for fam in fams:
            lb.insert("end", fam)
        tk.Label(f, text=FONT_SAMPLE, font=(MONO, 11), fg=C["fg"], bg=C[bg_key],
                 anchor="w", justify="left").pack(fill="x", pady=(8, 0))
        tk.Label(f, text="check the symbols look right", font=(MONO, 9), fg=C["dim"],
                 bg=C[bg_key], anchor="w").pack(fill="x")

        def mark():
            lb.selection_clear(0, "end")
            if MONO in fams:
                i = fams.index(MONO)
                lb.selection_set(i)
                lb.see(i)

        def pick(e=None):
            sel = lb.curselection()
            if sel and fams[sel[0]] != MONO:
                self.set_font(fams[sel[0]])
        lb.bind("<<ListboxSelect>>", pick)
        row = tk.Frame(f, bg=C[bg_key])
        row.pack(fill="x", pady=(8, 0))
        self.flat_button(row, f"Default ({self.font_default})",
                         lambda: (self.set_font(self.font_default), mark()), size=9).pack(side="left")
        mark()
        return f

    def choose_font(self):
        ov = Overlay(self, "Font", note="Used by every theme. Click a font to try it.")
        self.font_picker(ov.inner, "panel", height=12).pack(fill="both", expand=True)
        ov.buttons([("Done", ov.close, "claude_hi")])
        ov.keys["<Return>"] = ov.close
        ov.run()

    # ---- Muzakk Editor ----------------------------------------------- #
    def open_editor(self, paths=None):
        if self.engine.playing and not self.engine.paused:
            self.engine.pause()                 # the editor has the speakers now
            self._update_now()
        if self.mini is not None:
            self.close_mini()
        if self.editor is None:
            self.editor = Editor(self)
        self.editor.show()
        if paths:
            self.editor.open_paths(paths)

    def add_saved_track(self, path, label="Muzakked"):
        """A file saved by the editor (or rendered, 3.4) joins the library."""
        t = read_track(path)
        if t:
            self.tracks[path] = t
            save_json(LIBRARY_FILE, list(self.tracks.values()))
            self.refresh_tree()
            self.ok((label + "  ", "blue"), *self._track_parts(t))
            self.sub(path, "faint")

    def _header_menu(self, e):
        m = self._menu()
        m.add_command(label="Open Muzakk Editor", command=self.open_editor)
        self.popup_menu(m, e.x_root, e.y_root)

    def _track_menu(self, paths, x, y):
        paths = [p for p in paths if self.meta(p)]
        if not paths:
            return
        kind, name, _ = self._sel()
        many = len(paths) > 1
        n = f" {len(paths)} songs" if many else ""
        yt = [p for p in paths if is_stream(p)]
        m = self._menu()
        m.add_command(label=f"Play{n}", command=self.play_cursor)
        m.add_command(label=f"Add{n} to queue", command=self.queue_cursor)
        m.add_cascade(label=f"Add{n} to playlist", menu=self._playlist_menu(m, paths))
        editable = [p for p in paths if not is_stream(p) or DOWNLOADS or self._local_for(p)]
        if editable:
            m.add_command(label="Open in Muzakk Editor",
                          command=lambda: self.open_editor(editable))
        m.add_separator()
        if yt:
            m.add_command(label="Copy YouTube link" + ("s" if len(yt) > 1 else ""),
                          command=lambda: self._copy_links(yt))
        if not many and not yt:
            m.add_command(label="Edit metadata…", command=lambda: self.edit_metadata(paths[0]))
        files = [f for f in (p if not is_stream(p) else self.downloads.get(p) for p in paths)
                 if f and os.path.exists(f)]
        if files:
            m.add_command(label="Open file location", command=lambda: self.open_location(files[0]))
        if DOWNLOADS:
            local = [p for p in paths if not is_stream(p)]
            if yt:
                m.add_command(label=f"Download{' %d' % len(yt) if len(yt) > 1 else ''}"
                                    f" to {MUZAKK_DIRNAME}", command=lambda: self.download(yt))
            if local:
                m.add_command(label=f"Move{' %d' % len(local) if len(local) > 1 else ''}"
                                    f" to {MUZAKK_DIRNAME}",
                              command=lambda: self.move_to_muzakk(local))
        if kind == "playlist":
            m.add_command(label=f"Remove{n} from {name}",
                          command=lambda: self.remove_from_playlist(name, paths))
        elif kind == "history":
            m.add_command(label=f"Remove{n} from history",
                          command=lambda: self.remove_from_history(paths))
        elif not yt:
            m.add_command(label=f"Remove{n} from library", command=self.remove_cursor)
        self.popup_menu(m, x, y)

    def open_location(self, path):
        """Show the song in the system file manager (Explorer, Dolphin, Nautilus…),
        selected when the file manager supports it (3.4)."""
        path = os.path.abspath(path)
        if not os.path.exists(path):
            self.err(f"File not found: {path}")
            return
        folder = os.path.dirname(path)
        try:
            if sys.platform == "win32":
                subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
            elif sys.platform == "darwin":
                subprocess.Popen(["open", "-R", path])
            else:
                env = dict(os.environ)
                env.pop("LD_LIBRARY_PATH", None)      # a frozen build's libs confuse the desktop's tools
                uri = Path(path).as_uri()
                done = False
                # the freedesktop FileManager1 call opens the folder with the file selected
                for cmd in (["gdbus", "call", "--session", "--dest", "org.freedesktop.FileManager1",
                             "--object-path", "/org/freedesktop/FileManager1",
                             "--method", "org.freedesktop.FileManager1.ShowItems", f"['{uri}']", ""],
                            ["dbus-send", "--session", "--print-reply", "--dest=org.freedesktop.FileManager1",
                             "/org/freedesktop/FileManager1", "org.freedesktop.FileManager1.ShowItems",
                             f"array:string:{uri}", "string:"]):
                    if shutil.which(cmd[0]):
                        try:
                            done = subprocess.run(cmd, env=env, stdout=subprocess.DEVNULL,
                                                  stderr=subprocess.DEVNULL, timeout=5).returncode == 0
                        except (OSError, subprocess.SubprocessError):
                            done = False
                        if done:
                            break
                if not done:
                    subprocess.Popen(["xdg-open", folder], env=env, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL)
        except OSError as e:
            self.err(f"Could not open the file manager: {e}")
            return
        self.ok(("Opened  ", "dim"), (folder, "claude"))

    def _tree_menu(self, e):
        row = self.tree.identify_row(e.y)
        if not row:
            return
        self.tree.selection_set(row)
        self.tree.focus(row)
        self.refresh_tracks()
        m = self._menu()
        play = lambda: self._play_first()      # noqa: E731
        if row == ALL_ARTISTS:
            m.add_command(label="Rescan folders", command=self.rescan)
            if DOWNLOADS:
                m.add_command(label="Downloads folder…", command=self.setup_muzakk_dir)
            m.add_command(label="Add folder…", command=self.add_folder)
            m.add_command(label="Add files…", command=self.add_files)
            if len(self.folders) == 1:
                f = self.folders[0]
                m.add_command(label=f"Change folder ({f})…", command=lambda: self.change_folder(f))
            elif self.folders:
                sub = self._menu(m)
                for f in self.folders:
                    sub.add_command(label=f, command=lambda f=f: self.change_folder(f))
                m.add_cascade(label="Change folder", menu=sub)
            else:
                m.add_command(label="Change folder", state="disabled")
            m.add_separator()
            m.add_command(label="Play all", command=play)
        elif row == PLAYLISTS:
            m.add_command(label="New playlist…", command=self.new_playlist)
        elif row.startswith("p\u0001"):
            name = row[2:]
            m.add_command(label="Play", command=play,
                          state="normal" if self.view else "disabled")
            m.add_command(label="Rename…", command=lambda: self.rename_playlist(name))
            m.add_command(label="Delete playlist", command=lambda: self.delete_playlist(name))
        else:
            m.add_command(label="Play", command=play, state="normal" if self.view else "disabled")
        self.popup_menu(m, e.x_root, e.y_root)

    # ---- settings (3.4) ------------------------------------------------- #
    def open_settings(self):
        """The gear: which song controls the player shows (a hidden one is off),
        and updates from GitHub."""
        ov = Overlay(self, "Settings", note="Song controls shown in the status line and "
                     "the mini player. A hidden control is switched off.")
        shown = dict(self.fx_shown)
        rows = []

        def show():
            for k, row, dot, lab, hint in rows:
                on = shown[k]
                dot.configure(text="●" if on else "○", fg=C[FX[k][7]] if on else C["dim"],
                              bg=C["panel"])
                lab.configure(fg=C["fg"] if on else C["dim"], bg=C["panel"])
                hint.configure(fg=C["dim"], bg=C["panel"])

        def flip(k):
            shown[k] = not shown[k]
            show()
            self.fx_shown = dict(shown)
            self._push_fx()
            self._update_status()
            self._save_settings()

        for k in FX_KEYS:
            row = tk.Frame(ov.inner, bg=C["panel"], cursor="hand2", padx=6, pady=4)
            row.pack(fill="x")
            dot = tk.Label(row, font=(MONO, 10))
            dot.pack(side="left")
            lab = tk.Label(row, text=" " + FX[k][1].ljust(9), font=(MONO, 10, "bold"))
            lab.pack(side="left")
            hint = tk.Label(row, text=FX_HINTS[k], font=(MONO, 9))
            hint.pack(side="left")
            rows.append((k, row, dot, lab, hint))
            for x in (row, dot, lab, hint):
                x.bind("<Button-1>", lambda e, k=k: flip(k))
        show()
        upd = tk.Frame(ov.inner, bg=C["panel"])
        upd.pack(fill="x", pady=(14, 0))
        heading(upd, "Updates", "panel", size=10).pack(anchor="w")
        self.flat_button(upd, "Changelog", self.show_changelog, "claude_hi", size=9).pack(
            anchor="w", pady=(4, 0))
        tk.Label(upd, text=f"Muzakk Player {__version__}  ·  new versions come from\n{UPDATE_REPO_URL}",
                 font=(MONO, 9), fg=C["dim"], bg=C["panel"], justify="left").pack(anchor="w", pady=(2, 6))

        # 3.5: the answer shows here, in the settings, which stay open (the console
        # still logs it too); a new version can be installed from here
        acts = tk.Frame(upd, bg=C["panel"])
        acts.pack(anchor="w", fill="x")
        answer = tk.Label(upd, text="", font=(MONO, 10), fg=C["dim"], bg=C["panel"],
                          justify="left", wraplength=520)
        answer.pack(anchor="w", pady=(6, 0))
        state = {"install": None}

        def report(kind, text, install=None):
            try:
                if not answer.winfo_exists():
                    return
            except tk.TclError:
                return
            answer.configure(text=text, fg=C[{"ok": "green", "new": "yellow",
                                              "busy": "dim"}.get(kind, "red")])
            if install and state["install"] is None:
                def go():
                    ov.close()
                    install()
                state["install"] = self.flat_button(acts, "Update now", go, "yellow", size=9)
                state["install"].pack(side="left", padx=(8, 0))

        def check():
            report("busy", "Checking for updates…")
            self.check_update(report)
        self.flat_button(acts, "Check for updates", check, "green", size=9).pack(side="left")
        ov.buttons([("Close", ov.close, "claude_hi")])
        ov.keys["<Return>"] = ov.close
        ov.run()

    def show_changelog(self):
        """3.5: what changed in each version (assets/CHANGELOG.md, shipped with the
        app), in a scrollable panel over the settings."""
        try:
            text = (RES_DIR / "assets" / "CHANGELOG.md").read_text(encoding="utf-8")
        except OSError:
            text = f"# Changelog\n\nThe changelog is missing from this install.\nSee {UPDATE_REPO_URL}/releases"
        ov = Overlay(self, "Changelog")
        frame = tk.Frame(ov.inner, bg=C["bg"], highlightthickness=1, highlightbackground=C["line"])
        frame.pack(fill="both", expand=True)
        lines = max(8, min(24, (self.winfo_height() - 230) // max(1, tkfont.Font(
            font=(MONO, 10)).metrics("linespace") + 2)))      # fits the window
        tx = tk.Text(frame, width=78, height=lines, wrap="word", bd=0, padx=12, pady=10,
                     bg=C["bg"], fg=C["fg"], font=(MONO, 10), highlightthickness=0,
                     cursor="arrow", spacing1=1, spacing3=1, takefocus=0)
        sb = ttk.Scrollbar(frame, orient="vertical", command=tx.yview)
        tx.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        tx.pack(side="left", fill="both", expand=True)
        tx.tag_configure("h1", font=(MONO, 13, "bold"), foreground=C["claude_hi"], spacing3=6)
        tx.tag_configure("h2", font=(MONO, 11, "bold"), foreground=C["green"], spacing1=10,
                         spacing3=3)
        tx.tag_configure("dot", foreground=C["claude"])
        tx.tag_configure("item", lmargin1=0, lmargin2=tkfont.Font(font=(MONO, 10)).measure("  • "))
        for line in text.splitlines():
            if line.startswith("## "):
                tx.insert("end", line[3:] + "\n", "h2")
            elif line.startswith("# "):
                tx.insert("end", line[2:] + "\n", "h1")
            elif line.lstrip().startswith(("- ", "* ")):
                tx.insert("end", "  • ", ("dot", "item"))
                tx.insert("end", line.lstrip()[2:] + "\n", "item")
            elif line.strip():
                tx.insert("end", line + "\n")
        tx.configure(state="disabled")
        ov.buttons([("Close", ov.close, "claude_hi")])
        ov.keys["<Return>"] = ov.close
        for seq, d in (("<Up>", -1), ("<Down>", 1), ("<Prior>", -10), ("<Next>", 10)):
            ov.keys[seq] = lambda d=d: tx.yview_scroll(d, "units")
        ov.run()

    def check_update(self, report=None):
        """Ask GitHub for the newest release; offer to download and install it.
        report(kind, text, install=None) (3.5, the settings) also gets the answer:
        kind is "ok", "new" or "error"; install() starts the update."""
        if self.update_job:
            if report:
                report("error", "An update is already downloading.")
            return self.err("An update is already downloading.")
        self.say([("✻ ", "sym claude"), ("Checking for updates…", "dim")])
        self.bg(latest_release, lambda rel, e: self._update_found(rel, e, report))

    def _update_found(self, rel, e, report=None):
        in_settings = report is not None
        report = report or (lambda *a, **k: None)
        if e:
            report("error", f"Could not check for updates: {e}")
            return self.err(f"Could not check for updates: {e}")
        if not rel or not rel.get("version"):
            report("error", "No published version was found on GitHub.")
            return self.err("No published version was found on GitHub.")
        new, cur = rel["version"], __version__
        if version_tuple(new) <= version_tuple(cur):
            report("ok", f"Up to date · Muzakk Player {cur} is the newest version")
            return self.ok(("Up to date  ", "green"),
                           (f"Muzakk Player {cur} is the newest version", "dim"))
        asset = rel.get("asset")
        if not asset:
            where = rel.get("page") or UPDATE_REPO_URL
            plat = {"win32": "Windows", "darwin": "macOS"}.get(sys.platform, "Linux")
            report("new", f"New version found: {new} (you have {cur})\n"
                          f"There is no {plat} download in it yet: {where}")
            self.ok(("Muzakk ", "dim"), (new, "yellow bold"), (" is out", "dim"))
            self.sub(f"There is no {plat} download in it yet: {where}", "faint")
            return
        self.ok(("New version found  ", "yellow"), (new, "yellow bold"),
                (f"  (you have {cur})", "dim"))
        size = f"{asset['name']} ({asset['size'] / 1048576:.0f} MB)"
        if in_settings:                 # the settings show it, with their Update now button
            return report("new", f"New version found: {new} (you have {cur})\n"
                                 f"Update now downloads {size} and installs it.",
                          install=lambda: self._install_update(new, asset))
        if not self.ask_yes_no("Update available",
                               f"Muzakk Player {new} is available (you have {cur}).\n\n"
                               f"Download {size} and install it now?",
                               yes="Update", no="Later"):
            return
        self._install_update(new, asset)

    def _install_update(self, new, asset):
        if self.update_job:
            return self.err("An update is already downloading.")
        target = Path(tempfile.gettempdir()) / asset["name"]
        self.update_job = (f"updating to {new}", 0.0)
        self._update_header()

        def progress(f):
            self.ui_q.put((lambda _r, _e, f=f: self._update_progress(new, f), None, None))
        self.bg(lambda: download_file(asset["url"], target, progress),
                lambda res, err: self._update_downloaded(new, target, err))

    def _update_progress(self, new, f):
        if self.update_job:
            self.update_job = (f"updating to {new}", f)
            self._update_header()

    def _update_downloaded(self, new, target, e):
        self.update_job = None
        self._update_header()
        if e:
            return self.err(f"Update download failed: {e}")
        if sys.platform == "win32":
            self.ok(("Starting the installer for ", "dim"), (new, "yellow"))
            try:
                subprocess.Popen([str(target), "/SILENT", "/CLOSEAPPLICATIONS"],
                                 creationflags=NO_WINDOW)
            except OSError as err:
                return self.err(f"Could not start the installer: {err}")
            self.after(800, self.on_close)
            return
        if str(target).endswith(".pkg.tar.zst") and shutil.which("pkexec") and shutil.which("pacman"):
            self.ok(("Installing ", "dim"), (target.name, "yellow"),
                    ("  (asks for your password)", "faint"))

            def done(code, err):
                if err or code:
                    self.err("The update was not installed.")
                    return self.sub(f"Install it yourself: sudo pacman -U '{target}'", "faint")
                self.ok(("Updated to ", "green"), (new, "yellow bold"),
                        ("  restart Muzakk to use it", "dim"))
            self.bg(lambda: subprocess.run(["pkexec", "pacman", "-U", "--noconfirm",
                                            str(target)]).returncode, done)
            return
        if sys.platform == "darwin" and str(target).endswith(".dmg"):
            subprocess.Popen(["open", str(target)])
            self.ok(("Opened ", "green"), (target.name, "yellow"))
            return self.sub("Drag Muzakk Player into Applications to finish the update.", "faint")
        self.ok(("Downloaded ", "green"), (str(target), "fg"))
        self.sub("Install that file to finish the update.", "faint")

    def _host(self):
        """Dialogs open inside the full player window: the mini player hands over."""
        if self.mini is not None:
            self.close_mini()

    def _entry(self, parent, width=46):
        return tk.Entry(parent, width=width, bd=0, bg=C["bg"], fg=C["fg"], font=(MONO, 10),
                        insertbackground=C["claude"], selectbackground=C["cur_bg"],
                        highlightthickness=1, highlightbackground=C["line"],
                        highlightcolor=C["claude"])

    def ask_yes_no(self, title, text, yes="Yes", no="No"):
        """In-window question -> True / False."""
        ov, res = Overlay(self, title, note=text), {"ok": False}

        def ok():
            res["ok"] = True
            ov.close()
        ov.buttons([(no, ov.close, "dim"), (yes, ok, "claude_hi")])
        ov.keys["<Return>"] = ok
        ov.run()
        return res["ok"]

    def alert(self, title, text):
        """In-window warning with an OK button."""
        ov = Overlay(self, title, note=text)
        ov.buttons([("OK", ov.close, "claude_hi")])
        ov.keys["<Return>"] = ov.close
        ov.run()

    def ask_form(self, title, fields, note=None, ok_text="OK", parent=None):
        """Small in-window form. fields: [(key, label, value[, "dir"])] -> {key: text}
        or None. A "dir" field gets a Browse… button that picks a folder."""
        ov = Overlay(self, title, note=note)
        g = ov.inner
        entries = {}
        for r, (key, label, value, *kind) in enumerate(fields):
            tk.Label(g, text=label, font=(MONO, 10), fg=C["fg"], bg=C["panel"]).grid(
                row=r, column=0, sticky="w", padx=(0, 12), pady=3)
            en = self._entry(g)
            en.insert(0, value or "")
            en.grid(row=r, column=1, sticky="we", pady=3, ipady=4)
            entries[key] = en
            if kind and kind[0] == "dir":
                def browse(en=en):
                    d = self.pick_path("dir", "Choose a folder", en.get() or str(Path.home()))
                    if d:
                        en.delete(0, "end")
                        en.insert(0, os.path.normpath(d))
                self.flat_button(g, "Browse…", browse, size=9).grid(row=r, column=2, padx=(8, 0))
        result = {}

        def ok():
            result.update({k: en.get().strip() for k, en in entries.items()})
            ov.close()
        ov.buttons([("Cancel", ov.close, "dim"), (ok_text, ok, "claude_hi")])
        ov.keys["<Return>"] = ok
        first = next(iter(entries.values()), None)
        if first:
            first.select_range(0, "end")
        ov.run(focus=first)
        return result or None

    def ask_choice(self, title, options, current=0, note=None, ok_text="OK", parent=None):
        """Small in-window pick-one list. options: [(label, hint)] -> index or None."""
        ov = Overlay(self, title, note=note)
        state = {"i": max(0, min(len(options) - 1, current)), "ok": False}
        rows = []

        def show():
            for i, (row, dot, lab, hint) in enumerate(rows):
                on = i == state["i"]
                back = C["cur_bg"] if on else C["panel"]
                row.configure(bg=back)
                dot.configure(text="●" if on else "○", fg=C["claude"] if on else C["dim"], bg=back)
                lab.configure(fg=C["hi"] if on else C["fg"], bg=back)
                hint.configure(fg=C["fg"] if on else C["dim"], bg=back)

        def pick(i):
            state["i"] = i % len(options)
            show()

        def ok():
            state["ok"] = True
            ov.close()

        width = max(len(label) for label, _ in options) + 3
        for i, (label, hint_text) in enumerate(options):
            row = tk.Frame(ov.inner, bg=C["panel"], cursor="hand2", padx=6, pady=4)
            row.pack(fill="x")
            dot = tk.Label(row, font=(MONO, 10))
            dot.pack(side="left")
            lab = tk.Label(row, text=" " + label.ljust(width), font=(MONO, 10, "bold"))
            lab.pack(side="left")
            hint = tk.Label(row, text=hint_text.ljust(26), font=(MONO, 9))
            hint.pack(side="left")
            rows.append((row, dot, lab, hint))
            for x in (row, dot, lab, hint):
                x.bind("<Button-1>", lambda e, i=i: pick(i))
                x.bind("<Double-Button-1>", lambda e, i=i: (pick(i), ok()))
        show()
        ov.buttons([("Cancel", ov.close, "dim"), (ok_text, ok, "claude_hi")])
        ov.keys.update({"<Up>": lambda: pick(state["i"] - 1),
                        "<Down>": lambda: pick(state["i"] + 1), "<Return>": ok})
        ov.run()
        return state["i"] if state["ok"] else None

    def pick_path(self, mode="file", title="Choose a file", initialdir=None, filetypes=None,
                  initialfile=""):
        """In-window file browser. mode: "dir" | "file" | "files" | "save".
        Returns a path ("files": a list of paths), or "" / [] when cancelled."""
        import fnmatch
        self._host()
        types = [("Folders", "")] if mode == "dir" else list(filetypes or [("All", "*")])
        st = {"dir": "", "type": 0, "out": None, "entries": []}
        ov = Overlay(self, title)
        g = ov.inner
        top = tk.Frame(g, bg=C["panel"])
        top.pack(fill="x")
        self.flat_button(top, "← Up", lambda: go(os.path.dirname(st["dir"])), size=9).pack(
            side="left")
        self.flat_button(top, "Home", lambda: go(str(Path.home())), size=9).pack(
            side="left", padx=(6, 0))
        if sys.platform == "win32":
            for d in "CDEFGHIJ":
                if os.path.isdir(d + ":\\"):
                    self.flat_button(top, d + ":", lambda d=d: go(d + ":\\"), size=9).pack(
                        side="left", padx=(6, 0))
        where = self._entry(top, 50)
        where.pack(side="left", fill="x", expand=True, padx=(8, 0), ipady=4)
        box = tk.Frame(g, bg=C["panel"])
        box.pack(fill="both", expand=True, pady=(8, 0))
        rows = max(6, min(16, (self.winfo_height() - 300) // 22))
        lb = tk.Listbox(box, width=78, height=rows, font=(MONO, 10), bd=0, bg=C["bg"],
                        fg=C["fg"], selectbackground=C["cur_bg"], selectforeground=C["hi"],
                        highlightthickness=1, highlightbackground=C["line"],
                        highlightcolor=C["claude"], activestyle="none", exportselection=False,
                        selectmode="extended" if mode == "files" else "browse")
        sb = ttk.Scrollbar(box, orient="vertical", command=lb.yview)
        lb.configure(yscrollcommand=sb.set)
        lb.pack(side="left", fill="both", expand=True)
        sb.pack(side="left", fill="y")
        info = tk.Label(g, text="", font=(MONO, 9), fg=C["dim"], bg=C["panel"], anchor="w")
        info.pack(fill="x", pady=(4, 0))
        name_en = None
        if mode == "save":
            row = tk.Frame(g, bg=C["panel"])
            row.pack(fill="x", pady=(6, 0))
            tk.Label(row, text="File name", font=(MONO, 10), fg=C["fg"],
                     bg=C["panel"]).pack(side="left", padx=(0, 10))
            name_en = self._entry(row, 50)
            name_en.insert(0, initialfile)
            name_en.pack(side="left", fill="x", expand=True, ipady=4)
        if len(types) > 1:
            def cycle():
                st["type"] = (st["type"] + 1) % len(types)
                type_btn.configure(text=type_text())
                go(st["dir"])

            def type_text():
                label, pat = types[st["type"]]
                return f"Show: {label} ({pat})"
            type_btn = self.flat_button(g, type_text(), cycle, size=9)
            type_btn.pack(anchor="w", pady=(6, 0))

        def matches(n):
            pats = [x for x in types[st["type"]][1].split() if x not in ("*", "*.*")]
            return not pats or any(fnmatch.fnmatch(n.lower(), x.lower()) for x in pats)

        def go(d):
            d = os.path.expanduser(str(d).strip())
            if not d:
                return
            if mode in ("file", "files") and os.path.isfile(d):
                st["out"] = [d] if mode == "files" else d
                return ov.close()
            if not os.path.isdir(d):
                return info.configure(text=f"{d} is not a folder", fg=C["red"])
            try:
                names = os.listdir(d)
            except OSError as e:
                return info.configure(text=f"Cannot open {d}: {e.strerror or e}", fg=C["red"])
            names = [n for n in names if not n.startswith(".")]
            dirs = sorted((n for n in names if os.path.isdir(os.path.join(d, n))), key=str.casefold)
            files = [] if mode == "dir" else sorted(
                (n for n in names if os.path.isfile(os.path.join(d, n)) and matches(n)),
                key=str.casefold)
            st["dir"] = os.path.abspath(d)
            st["entries"] = [(n, True) for n in dirs] + [(n, False) for n in files]
            lb.delete(0, "end")
            for i, (n, is_dir) in enumerate(st["entries"]):
                lb.insert("end", n + os.sep if is_dir else n)
                lb.itemconfigure(i, foreground=C["cyan"] if is_dir else C["fg"])
            where.delete(0, "end")
            where.insert(0, st["dir"])
            info.configure(fg=C["dim"], text=f"{len(dirs)} folders" + (
                "" if mode == "dir" else f", {len(files)} files") +
                "   ·   double-click a folder to open it")

        def chosen():
            return [st["entries"][i] for i in lb.curselection() if i < len(st["entries"])]

        def ok():
            sel = chosen()
            join = lambda n: os.path.join(st["dir"], n)     # noqa: E731
            if mode == "dir":
                st["out"] = join(sel[0][0]) if sel and sel[0][1] else st["dir"]
            elif mode == "save":
                n = name_en.get().strip()
                if not n:
                    return info.configure(text="Type a file name", fg=C["red"])
                st["out"] = join(n)
            else:
                fs = [join(n) for n, is_dir in sel if not is_dir]
                if not fs:
                    if len(sel) == 1:
                        return go(join(sel[0][0]))
                    return info.configure(text="Choose a file", fg=C["red"])
                st["out"] = fs if mode == "files" else fs[0]
            ov.close()

        def open_row(e=None):
            sel = chosen()
            if len(sel) == 1 and sel[0][1]:
                go(os.path.join(st["dir"], sel[0][0]))
            elif sel and mode != "dir":
                ok()

        def enter():
            f = self.focus_get()
            if f is where:
                go(where.get())
            elif f is lb:
                open_row()
            else:
                ok()

        def selected(e=None):
            sel = chosen()
            if name_en is not None and len(sel) == 1 and not sel[0][1]:
                name_en.delete(0, "end")
                name_en.insert(0, sel[0][0])
        lb.bind("<Double-Button-1>", open_row)
        lb.bind("<<ListboxSelect>>", selected)
        lb.bind("<BackSpace>", lambda e: go(os.path.dirname(st["dir"])))
        ok_text = {"dir": "Choose this folder", "save": "Save"}.get(mode, "Open")
        ov.buttons([("Cancel", ov.close, "dim"), (ok_text, ok, "claude_hi")])
        ov.keys["<Return>"] = enter
        start = initialdir if initialdir and os.path.isdir(initialdir) else str(Path.home())
        go(start)
        ov.run(focus=name_en if mode == "save" else lb)
        out = st["out"]
        if mode == "files":
            return list(out or [])
        return out or ""

    # ---- window placement (several monitors) --------------------------- #
    def front(self):
        """The Muzakk window in use: the mini player while it is open."""
        m = self.mini
        return m.win if m is not None and m.win.winfo_exists() else self

    def keep_on_desktop(self, x, y, w, h):
        """Keep a window position inside the whole desktop (every monitor), without
        dragging it to the main monitor: monitors left of or above the main one
        have negative coordinates on Windows."""
        vx, vy = self.winfo_vrootx(), self.winfo_vrooty()
        vw, vh = self.winfo_vrootwidth(), self.winfo_vrootheight()
        return (max(vx, min(x, vx + vw - w)), max(vy, min(y, vy + vh - h)))

    def place_window(self, w, owner=None, size=None):
        """Open a window over its owner, so it appears on the monitor Muzakk is on."""
        owner = owner or self.front()
        w.update_idletasks()
        ww, wh = size or (w.winfo_reqwidth(), w.winfo_reqheight())
        x = owner.winfo_rootx() + (owner.winfo_width() - ww) // 2
        y = owner.winfo_rooty() + (owner.winfo_height() - wh) // 3
        x, y = self.keep_on_desktop(x, y, ww, wh)
        w.geometry((f"{ww}x{wh}" if size else "") + f"+{x}+{y}")

    # ---- mini player ---------------------------------------------------- #
    def toggle_mini(self):
        self.close_mini() if self.mini is not None else self.open_mini()

    def open_mini(self):
        if self.mini is not None:
            return
        self._close_theme_menu()
        x0, y0, w0 = self.winfo_rootx(), self.winfo_rooty(), self.winfo_width()
        m = self.mini = MiniPlayer(self)
        m.win.update_idletasks()
        mw, mh = m.win.winfo_reqwidth(), m.win.winfo_reqheight()
        try:
            x, y = int(self.mini_pos[0]), int(self.mini_pos[1])
        except (TypeError, ValueError, IndexError):
            x, y = x0 + w0 - mw, y0             # top right corner of the player
        x, y = self.keep_on_desktop(x, y, mw, mh)
        # 3.4: the spot it was moved to is kept. The position must be set before the window
        # is mapped (KWin places a mapped window itself), and as a user position.
        m.win.wm_positionfrom("user")
        m.win.geometry(f"+{x}+{y}")
        m.asked = (x, y)
        m.offset = None
        m.win.deiconify()
        self.withdraw()
        m.win.lift()
        m.win.focus_force()
        m.win.bind("<Configure>", lambda e, m=m: self._mini_moved(m, e), add="+")
        m.win.after(600, lambda m=m: self._mini_moved(m, learn=True))

    def _mini_moved(self, m, e=None, learn=False):
        """Remember where the mini player is (also when Muzakk is closed from it). The
        window reports its inside corner; the title bar's offset, measured on the first
        report, is taken off so it reopens exactly where it was instead of creeping down."""
        if e is not None and e.widget is not m.win:
            return
        try:
            x, y = m.win.winfo_rootx(), m.win.winfo_rooty()
        except tk.TclError:
            return
        if not m.win.winfo_ismapped():
            return
        if m.offset is None:
            if not learn:
                return                      # still settling: the first reports can be early
            m.offset = (x - m.asked[0], y - m.asked[1])
            if not all(0 <= v <= 80 for v in m.offset):
                m.offset = (0, 0)           # the WM placed it elsewhere: nothing to learn
        self.mini_pos = [x - m.offset[0], y - m.offset[1]]

    def close_mini(self, pause=False):
        """Back to the full player. pause=True (the mini player's X) pauses the music."""
        m, self.mini = self.mini, None
        if m is None:
            return
        try:
            self._mini_moved(m)
            m.win.destroy()
        except tk.TclError:
            pass
        self.deiconify()
        self.lift()
        self.tracklist.text.focus_set()
        if pause and self.engine.playing and not self.engine.paused:
            self.engine.pause()
        self._update_now()
        self._save_settings()

    # ---- window background picture -------------------------------------- #
    def background_path(self, theme=None):
        """The picture behind the window for a theme, or None."""
        theme = theme or self.theme
        if theme in self.backgrounds:           # the owner's choice ("" = none)
            f = self.backgrounds[theme]
            return f if f and os.path.exists(f) else None
        name = THEME_BACKGROUNDS.get(theme)
        f = RES_DIR / "assets" / "backgrounds" / name if name else None
        return str(f) if f and f.exists() else None

    def _load_background(self):
        path = self.background_path()
        img = None
        if path and Image is not None:
            if self._bg_loaded[0] == path:
                img = self._bg_loaded[1]
            else:
                try:
                    img = Image.open(path).convert("RGB")
                    img.thumbnail((BG_MAX_SIDE, BG_MAX_SIDE))
                except Exception:
                    img = None
        self._bg_loaded = (path, img)
        self.backdrop.set(img, 1 - self.bg_dim)
        self.tracklist.render()

    @property
    def bg_dim(self):
        return self.bg_dims.get(self.theme, THEME_BG_DIM.get(self.theme, BG_DIM))

    def set_bg_dim(self, v):
        self.bg_dims[self.theme] = max(0.0, min(1.0, v))
        self.backdrop.set(self._bg_loaded[1], 1 - self.bg_dim)

    def choose_background(self):
        """Pick a picture for the current theme; a scaled copy is kept in the data folder."""
        if Image is None:
            return self.err("Backgrounds need the Pillow package (pip install pillow).")
        theme = self.theme
        f = self.pick_path(
            "file", f"Background picture for the {theme} theme",
            self.bg_dir if os.path.isdir(self.bg_dir) else str(Path.home()),
            [("Pictures", "*.jpg *.jpeg *.png *.webp *.bmp *.gif"), ("All", "*")])
        if not f:
            return
        self.bg_dir = os.path.dirname(f)
        old = self.backgrounds.get(theme)

        def work():
            img = Image.open(f).convert("RGB")
            img.thumbnail((BG_MAX_SIDE, BG_MAX_SIDE))
            folder = DATA_DIR / "backgrounds"
            folder.mkdir(parents=True, exist_ok=True)
            out = unique_path(folder / (safe_name(theme, "theme") + ".jpg"))
            img.save(out, "JPEG", quality=90)
            return str(out)

        def done(out, e):
            if e:
                return self.err(f"Cannot use that picture: {e}")
            self.backgrounds[theme] = out
            if old and old != out and Path(old).parent == DATA_DIR / "backgrounds":
                try:
                    os.remove(old)              # our own copy of the previous picture
                except OSError:
                    pass
            if self.theme == theme:
                self._load_background()
            self._save_settings()
            self.ok(("Background  ", "dim"), (Path(f).name, "claude_hi"),
                    (f"  for {theme}", "dim"))
        self.bg(work, done)

    def clear_background(self):
        self.backgrounds[self.theme] = ""
        self._load_background()
        self._save_settings()
        self.ok(("Background removed  ", "dim"), (self.theme, "claude_hi"))

    def default_background(self):
        self.backgrounds.pop(self.theme, None)
        self._load_background()
        self._save_settings()
        self.ok(("Built-in background  ", "dim"), (self.theme, "claude_hi"))

    # ---- views ---------------------------------------------------------- #
    def refresh_tree(self):
        sel = self.tree.selection()
        prev = sel[0] if sel else ALL_ARTISTS
        open_items = {a for a in self.tree.get_children() if self.tree.item(a, "open")}
        first = not self.tree.exists(PLAYLISTS)
        self.tree.delete(*self.tree.get_children())
        self._drop_hl = None
        self.tree.insert("", "end", iid=YT_HISTORY, text="► YouTube History", tags=("yt",))
        self.tree.insert("", "end", iid=PLAYLISTS, text="♪ Playlists", tags=("pls",),
                         open=first or PLAYLISTS in open_items)
        for name in self.playlists:
            self.tree.insert(PLAYLISTS, "end", iid="p\u0001" + name, text=name, tags=("pl",))
        self.tree.insert("", "end", iid=ALL_ARTISTS, text="♫ All Artists", tags=("all",))
        artists = {}
        for t in self.tracks.values():
            artists.setdefault(t["artist"], set()).add(t["album"])
        for a in sorted(artists, key=str.casefold):
            aid = "a\u0001" + a
            self.tree.insert("", "end", iid=aid, text=a, open=aid in open_items, tags=("artist",))
            for al in sorted(artists[a], key=str.casefold):
                self.tree.insert(aid, "end", iid="l\u0001" + a + "\u0001" + al, text=al,
                                 tags=("album",))
        if not self.tree.exists(prev):
            prev = ALL_ARTISTS
        self.tree.selection_set(prev)
        self.tree.focus(prev)
        self.tree.see(prev)
        self.refresh_tracks()

    def _sel(self):
        """What the side tree has selected: (kind, a, b)."""
        sel = self.tree.selection()
        node = sel[0] if sel else ALL_ARTISTS
        if node == YT_HISTORY:
            return "history", None, None
        if node == PLAYLISTS:
            return "playlists", None, None
        if node.startswith("p\u0001"):
            return "playlist", node[2:], None
        if node.startswith("a\u0001"):
            return "artist", node[2:], None
        if node.startswith("l\u0001"):
            a, al = node[2:].split("\u0001", 1)
            return "album", a, al
        return "all", None, None

    def refresh_tracks(self):
        kind, a, b = self._sel()
        if kind == "history":
            rows = [self.yt[p] for p in self.history_yt if p in self.yt]
            empty = "No YouTube songs played yet.  Type /play <anything> to stream one."
        elif kind == "playlist":
            rows = [t for t in map(self.meta, self.playlists.get(a, [])) if t]
            empty = "This playlist is empty.  Drag songs onto it in the list on the left."
        elif kind == "playlists":
            rows = []
            empty = "Right-click Playlists to create one, then drag songs onto it."
        else:
            rows = sorted((t for t in self.tracks.values()
                           if (kind == "all" or t["artist"] == a)
                           and (kind != "album" or t["album"] == b)), key=sort_key)
            empty = "No tracks here.  Type /add to add a music folder."
        needle = self.filter.casefold().split()
        if needle:
            rows = [t for t in rows if all(
                w in f'{t["title"]} {t["artist"]} {t["track_artist"]} {t["album"]}'.casefold()
                for w in needle)]
        self.view = [t["path"] for t in rows]
        self.tracklist.empty_msg = empty
        self.tracklist.playing = self.current
        self.tracklist.set_rows(rows)
        self._update_header()

    def _update_header(self):
        kind, a, b = self._sel()
        parts = [("✻ ", "sym claude"), (APP_NAME, "claude bold")]
        if BUILD_TAG:
            parts += [(f"  {BUILD_TAG}", "yellow")]
        parts += [("   │  ", "faint"), (f"{len(self.tracks)} tracks", "dim")]
        if self.dl_pending:
            parts += [("   │  ", "faint"), (f"downloading {len(self.dl_pending)}…", "red")]
        for job, col in ((self.render_job, "blue"), (self.update_job, "green")):
            if job:                          # 3.4: render / update progress bar
                name, f = job
                k = max(0, min(12, round(f * 12)))
                parts += [("   │  ", "faint"), (name, col), ("  ", ""), ("█" * k, col),
                          ("░" * (12 - k), "faint"), (f" {round(f * 100)}%", col)]
        if self.scanning:
            parts += [("  scanning…", "yellow")]
        if kind == "history":
            parts += [("   │  ", "faint"), ("YouTube history", "red"),
                      (f"  {len(self.history_yt)}/{HISTORY_MAX}", "faint")]
        elif kind == "playlist":
            parts += [("   │  playlist ", "faint"), (a, "yellow")]
        if kind in ("artist", "album"):
            parts += [("   │  ", "faint"), (a, "cyan")]
        if kind == "album":
            parts += [("  ›  ", "faint"), (b, "purple")]
        if self.filter:
            parts += [("   │  filter ", "faint"), (f'"{self.filter}"', "yellow"),
                      (f"  {len(self.view)} shown", "dim")]
        if len(self.tracklist.sel) > 1:
            parts += [("   │  ", "faint"), (f"{len(self.tracklist.sel)} selected", "blue")]
        if self.up_next:
            parts += [("   │  ", "faint"), (f"{len(self.up_next)} queued", "pink")]
        self.header.set(parts)

    def reveal_current(self):
        if self.current and not self.tracklist.select_path(self.current):
            self.filter = ""
            self.tree.selection_set(YT_HISTORY if is_stream(self.current) else ALL_ARTISTS)
            self.refresh_tracks()
            self.tracklist.select_path(self.current)

    # ---- playback ------------------------------------------------------- #
    def play_path(self, path, record=True):
        if not self.meta(path):
            return
        if not is_stream(path) and not os.path.exists(path):
            yp = self._dl_local.get(os.path.normcase(path))
            if yp in self.yt:                   # downloaded file deleted: stream it instead
                self._download_lost(yp)
                self.queue_paths = [yp if q == path else q for q in self.queue_paths]
                return self.play_path(yp, record)
        try:
            self.engine.play(path)
        except Exception as e:
            name = self.meta(path)["title"] if is_stream(path) else Path(path).name
            self.err(f"Cannot play {name}: {e}")
            if self.up_next and self.up_next[0] == path:
                self.up_next.pop(0)
            return
        self._became_current(path, record)

    def _became_current(self, path, record=True):
        """Update UI state for a track that is now audible, and queue its successor."""
        t = self.meta(path)
        if not t:
            return
        if self.up_next and self.up_next[0] == path:
            self.up_next.pop(0)
        elif path in self.queue_paths:
            self.anchor = path
        if record and self.current and self.current != path:
            self.history.append(self.current)
            self.history = self.history[-200:]
        if path != self.current:
            self._apply_preset(path)        # restarting the same song keeps the tweaks
        self.current = path
        local = self.downloads.get(path) if is_stream(path) else path
        if local and os.path.exists(local):     # format and bitrate for the footer
            self.bg(lambda: audio_facts(local),
                    lambda res, e, p=path: (self._facts.update({p: res}), self._update_footer())
                    if res else None)
        if is_stream(path):
            self._record_history(path)
        self.verb = random.choice(VERBS)
        self.tracklist.set_playing(path)
        artist = t["track_artist"] or t["artist"]
        self.title(f"{t['title']} - {artist} — {APP_NAME}")
        self.len_lbl.configure(text=fmt_time(t["length"]) if t["length"] else "live")
        self._update_now()
        self._update_header()
        self._queue_next()

    def _following(self, path):
        """Track that should follow `path` automatically, or None to stop."""
        if self.repeat == "one" and path:
            return path
        if self.up_next:
            return self.up_next[0]
        q = self._context()
        if not q:
            return None
        if self.exp["flow"]:
            pick = self._flow_pick(path, q)
            if pick:
                return pick
        if self.shuffle:
            return random.choice([p for p in q if p != path] or q)
        ref = path if path in q else self.anchor
        try:
            i = q.index(ref) + 1
        except ValueError:
            i = 0
        if i >= len(q):
            if self.repeat == "off" or self._lone_stream(q):
                return None
            i = 0
        return q[i]

    def _lone_stream(self, q):
        """A single song /play'ed from YouTube ends like a bot's would (no endless loop)."""
        return len(q) == 1 and is_stream(q[0])

    def _queue_next(self):
        self.next_path = self._following(self.current) if self.current else None
        if self.engine.playing and self.current:
            self.engine.set_next(self.next_path)
            m = self.yt.get(self.next_path)
            if m and not (m.get("stream") and time.time() - m.get("at", 0) < STREAM_TTL):
                # look the stream up now so the hand-over is seamless
                self.bg(lambda: self.youtube.resolve(m), lambda r, e: None)
            self._plan_mix()
        self._update_status()

    def _context(self):
        return [p for p in (self.queue_paths or self.view) if self.meta(p)]

    def play_cursor(self):
        """Play the highlighted song in the context of the list shown; with several
        songs selected, play just those (starting at the highlighted one)."""
        p = self.tracklist.current_path()
        if not p:
            return
        sel = self.tracklist.selected_paths()
        if len(sel) > 1:
            self.queue_paths = sel
            p = p if p in sel else sel[0]
        else:
            self.queue_paths = list(self.view)
        self.anchor = p
        self.play_path(p)

    def play_or_restart(self):
        if self.current:
            self.play_path(self.current, record=False)
        elif self.tracklist.current_path():
            self.play_cursor()
        else:
            self._play_first()

    def _play_first(self):
        if self.view:
            self.queue_paths = list(self.view)
            p = random.choice(self.view) if self.shuffle else self.view[0]
            self.anchor = p
            self.play_path(p)

    def toggle_pause(self):
        if not self.engine.playing:
            return self.play_or_restart()
        self._resume() if self.engine.paused else self.engine.pause()
        self._update_now()

    def _resume(self):
        if self._device_changed:
            self._device_changed = False
            if sys.platform == "win32" and self.current:    # open the new default device
                pos = self.engine.position()
                self.engine.reopen_output()
                try:
                    self.engine.play(self.current, pos)
                except Exception as e:
                    return self.err(f"Cannot play on the new audio output: {e}")
                return self._queue_next()
        self.engine.resume()

    def _output_changed(self):
        """The default audio output changed (headphones unplugged, another device)."""
        if self.engine.playing and not self.engine.paused:
            self._device_changed = True
            self.engine.pause()
            self._update_now()
            self.say([("■ ", "yellow"), ("Audio output changed: paused.  ", "fg"),
                      ("Press space to carry on.", "dim")])
        elif self.engine.playing:
            self._device_changed = True
        else:
            self.engine.reopen_output()

    def stop(self):
        self.engine.stop()
        self.seekbar.set(0)
        self.pos_lbl.configure(text="0:00")
        self._update_now()

    def next(self):
        if self.up_next:
            return self.play_path(self.up_next[0])
        q = self._context()
        if not q or (self._lone_stream(q) and self.current == q[0]):
            return self.stop()
        if self.shuffle:
            return self.play_path(random.choice([p for p in q if p != self.current] or q))
        ref = self.current if self.current in q else self.anchor
        try:
            i = q.index(ref) + 1
        except ValueError:
            i = 0
        self.play_path(q[i % len(q)])

    def prev(self):
        if self.engine.playing and self.current and self.engine.position() > 3:
            return self.engine.seek(0, self.current)
        if self.shuffle and self.history:
            return self.play_path(self.history.pop(), record=False)
        q = self._context()
        if not q:
            return
        ref = self.current if self.current in q else self.anchor
        try:
            i = q.index(ref) - 1
        except ValueError:
            i = 0
        self.play_path(q[i % len(q)])

    def seek_to(self, secs):
        if self.engine.playing and self.current:
            length = self.meta(self.current)["length"]
            if not length:
                return              # live stream: nothing to seek in
            self.engine.seek(min(max(0, secs), max(0, length - 1)), self.current)
            self._queue_next()

    def seek_rel(self, delta):
        if self.engine.playing:
            self.seek_to(self.engine.position() + delta)

    def seek_fraction(self, frac):
        if self.engine.playing and self.current:
            self.seek_to(frac * self.meta(self.current)["length"])

    def set_volume(self, v):
        self.volume = max(0.0, min(1.0, v))
        self.engine.set_volume(self.volume)
        self._update_status()
        if getattr(self, "media", None) is not None:
            self.media.update(*self._media_state(), volume=self.volume)

    def toggle_mute(self):
        """3.7: M mutes; again brings the volume back."""
        if self.volume > 0:
            self._unmute_to = self.volume
            self.set_volume(0)
        else:
            self.set_volume(getattr(self, "_unmute_to", 0) or 0.5)

    # ---- media keys ----------------------------------------------------- #
    MEDIA_KEYSYMS = {"XF86AudioPlay": "play_pause", "XF86AudioPause": "pause",
                     "XF86AudioStop": "stop", "XF86AudioNext": "next",
                     "XF86AudioPrev": "prev"}

    def _bind_media_keys(self):
        """Media keys pressed while a Muzakk window has the focus (the fallback when the
        desktop or Windows does not hand them over system wide: see MediaKeys)."""
        for keysym, name in self.MEDIA_KEYSYMS.items():
            try:
                self.bind_all(f"<{keysym}>",
                              lambda e, n=name: (self.media_key(n, source="window"), "break")[1])
            except tk.TclError:             # this Tk does not know the keysym
                pass

    def _media_report(self):
        how = self.media.how
        self.sub("Media keys: " + (f"on everywhere ({how})." if how else
                                   "only while Muzakk has the focus."), "faint")

    def _media_state(self):
        t = self.meta(self.current) if self.current else None
        if not (self.engine.playing and t):
            return "Stopped", None
        return ("Paused" if self.engine.paused else "Playing"), t

    def media_key(self, name, *args, source="global"):
        """A media key of the keyboard, or a desktop media control (MPRIS)."""
        now = time.monotonic()
        last, last_src, when = self._last_media
        self._last_media = (name, source, now)
        if name == last and source != last_src and now - when < 0.3:
            return                          # one press seen twice (system wide and in-window)
        if name == "raise":
            w = self.front()
            w.deiconify()
            w.lift()
            w.focus_force()
            return
        if self.page == "editor" and self.editor is not None:
            ed = self.editor                # the editor has the speakers on its page
            playing = ed.stream is not None
            if name == "stop":
                ed.stop()
            elif name == "pause" or (name == "play_pause" and playing):
                ed.pause()
            elif name in ("play", "play_pause") and not playing:
                ed.play()
            return
        e = self.engine
        if name == "play_pause":
            self.toggle_pause()
        elif name == "play":
            if not e.playing or e.paused:
                self.toggle_pause()
        elif name == "pause":
            if e.playing and not e.paused:
                e.pause()
                self._update_now()
        elif name == "stop":
            if e.playing:
                self.c_stop()
        elif name == "next":
            self.c_skip()
        elif name == "prev":
            self.c_prev()
        elif name == "seek_by":
            self.seek_rel(args[0])
            self.media.seeked()
        elif name == "seek_to":
            self.seek_to(max(0.0, args[0]))
            self.media.seeked()
        elif name == "volume":
            self.set_volume(args[0])

    def set_fx(self, key, v):
        """Change one of the song's effects (speed, reverb, pitch, bass, treble)."""
        setattr(self, key, fx_clamp(key, v))
        self._push_fx()
        self._update_status()

    def _push_fx(self):
        """Send the effects to the engine; a control hidden in Settings is off."""
        for k in FX_KEYS:
            getattr(self.engine, "set_" + k)(getattr(self, k) if self.fx_shown.get(k, True)
                                             else FX_DEFAULTS[k])

    def set_speed(self, v):
        self.set_fx("speed", v)

    def set_reverb(self, v):
        self.set_fx("reverb", v)

    def set_pitch(self, v):
        self.set_fx("pitch", v)

    def set_bass(self, v):
        self.set_fx("bass", v)

    # ---- per-song presets (3.3; reset and render 3.4) -------------------- #
    def _fx_now(self):
        return {k: getattr(self, k) for k in FX_KEYS}

    def _preset_state(self):
        """None (nothing playing), "saved" (matches the song's preset), "changed"
        (differs from what this song would start with) or "none" (defaults, nothing saved)."""
        if not self.current:
            return None
        saved = self.presets.get(self.current)
        start = self._fx_from(saved or {})
        now = self._fx_now()
        same = all(abs(now[k] - start[k]) < 1e-6 for k in FX_KEYS)
        return ("saved" if saved else "none") if same else "changed"

    def _fx_summary(self, fx):
        return "  ".join(f"{FX[k][2]} {fx_text(k, fx.get(k, FX_DEFAULTS[k]), short=True)}"
                         for k in FX_KEYS)

    def save_preset(self):
        """Save the song's effects (no new file: the song just starts with them from
        now on). Saving the defaults forgets the preset."""
        p = self.current
        if not p:
            return self.err("Nothing is playing.")
        now = self._fx_now()
        title = (self.meta(p) or {}).get("title", Path(p).name)
        if now == FX_DEFAULTS:
            if self.presets.pop(p, None) is not None:
                self.ok(("Preset removed  ", "dim"), (title, "claude"),
                        ("  plays at the defaults again", "faint"))
        else:
            self.presets[p] = now
            self.ok(("Preset saved  ", "dim"), (title, "claude"),
                    ("   " + self._fx_summary(now), "faint"))
        save_json(PRESETS_FILE, self.presets)
        self._update_status()
        self.tracklist._schedule()          # the ● next to the song name

    def _can_reset(self):
        return bool(self.current) and (self.current in self.presets
                                       or self._fx_now() != FX_DEFAULTS)

    def reset_preset(self):
        """Every effect back to its default, and the song's saved preset (the ● in
        the list) is forgotten. Does nothing when the song is already reset."""
        p = self.current
        if not self._can_reset():
            return
        for k in FX_KEYS:
            setattr(self, k, FX_DEFAULTS[k])
        self._push_fx()
        title = (self.meta(p) or {}).get("title", Path(p).name)
        if self.presets.pop(p, None) is not None:
            save_json(PRESETS_FILE, self.presets)
            self.tracklist._schedule()
        self.ok(("Reset  ", "dim"), (title, "claude"), ("  plays at the defaults", "faint"))
        self._update_status()

    def render_preset(self, path=None):
        """Render a song's SAVED preset into a new file "<title> (rendered)" next to
        it (or in Muzakk Files for YouTube songs), added to the library. Progress
        shows in the title bar."""
        path = path or self.current
        if not path:
            return self.err("Nothing is playing.")
        pr = self.presets.get(path)
        t = self.meta(path) or {}
        title = t.get("title") or Path(path).stem
        if not pr:
            return self.err(f"{title} has no saved preset. Change it, click save, then render.")
        if self.render_job:
            return self.err("A song is already being rendered; wait for it to finish.")
        fx = {k: (float(pr.get(k, FX_DEFAULTS[k])) if self.fx_shown.get(k, True)
                  else FX_DEFAULTS[k]) for k in FX_KEYS}
        if fx == FX_DEFAULTS:
            return self.err("The saved preset only uses controls that are hidden in Settings.")
        local = self.downloads.get(path) if is_stream(path) else path
        if local and not os.path.exists(local):
            local = None
        if is_stream(path):
            artist = clean_artist(t.get("artist", ""))
            tags = {"title": clean_title(title, artist) + " (rendered)", "artist": artist,
                    "album_artist": artist, "album": ""}
        else:
            album = "" if t.get("album") in (None, "", "Unknown Album") else t["album"]
            tags = {"title": f"{title} (rendered)", "artist": t.get("track_artist") or t.get("artist", ""),
                    "album_artist": t.get("artist", ""), "album": album}
        if local and not is_stream(path):
            folder = Path(os.path.dirname(local))
        elif DOWNLOADS and self.muzakk_dir and os.path.isdir(self.muzakk_dir):
            folder = muzakk_folder(self.muzakk_dir, tags["album_artist"] or tags["artist"], tags["album"])
        elif local:
            folder = Path(os.path.dirname(local))
        else:
            folder = Path.home() / "Music"
        ext = os.path.splitext(local or "")[1].lower()
        fmt = {".flac": "flac", ".wav": "wav"}.get(ext, "mp3")
        depth = 24 if fmt == "flac" and (t.get("bits") or 16) > 16 else 16
        out = str(unique_path(folder / (safe_name(tags["title"]) + "." + fmt)))
        label = "rendering " + (title if len(title) <= 28 else title[:27] + "…")
        self.render_job = (label, 0.0)
        self._update_header()
        self.ok(("Rendering  ", "dim"), (title, "claude"), ("   " + self._fx_summary(fx), "faint"))
        meta = dict(t)

        def progress(f):
            self.ui_q.put((lambda _r, _e, f=f: self._render_progress(label, f), None, None))

        def work():
            if local:
                data, sr = decode_audio(local)
            else:
                url, headers = self.youtube.resolve(meta)
                data, sr = decode_url(url, headers)
            progress(0.05)
            data = render_fx(data, sr, fx, lambda f: progress(0.05 + 0.85 * f))
            os.makedirs(os.path.dirname(out), exist_ok=True)
            encode_audio(data, sr, out, fmt, tags, depth, 320)
            return out

        def done(res, e):
            self.render_job = None
            self._update_header()
            if e:
                return self.err(f"Render failed: {e}")
            self.ok(("Rendered  ", "green"), (os.path.basename(res), "fg"))
            self.add_saved_track(res, label="Rendered")
        self.bg(work, done)

    def _render_progress(self, title, f):
        if self.render_job:
            self.render_job = (title, max(self.render_job[1], f))
            self._update_header()

    @staticmethod
    def _fx_from(pr):
        """A saved preset as full effect values: anything missing or unreadable is the
        default (older versions had no bass/treble; their echo is ignored)."""
        out = {}
        for k in FX_KEYS:
            try:
                out[k] = fx_clamp(k, pr.get(k, FX_DEFAULTS[k]))
            except (TypeError, ValueError):
                out[k] = FX_DEFAULTS[k]
        return out

    def _apply_preset(self, path):
        """A different song became current: its preset, else the defaults."""
        for k, v in self._fx_from(self.presets.get(path) or {}).items():
            setattr(self, k, v)
        self._push_fx()

    def toggle_shuffle(self):
        self.shuffle = not self.shuffle
        self._queue_next()

    def cycle_repeat(self):
        i = self.REPEAT_MODES.index(self.repeat)
        self.repeat = self.REPEAT_MODES[(i + 1) % len(self.REPEAT_MODES)]
        self._queue_next()

    # ---- now playing / status ------------------------------------------ #
    def _update_now(self):
        parts = self._now_parts()
        self.now_line.set(parts)
        self._update_footer()
        if getattr(self, "media", None) is not None:
            self.media.update(*self._media_state(), volume=self.volume)
        if self.mini is not None:
            self.mini.sync(parts)

    def _update_footer(self):
        """Footer: format and bitrate of the playing song, and Muzakk's own memory use."""
        sep = ("   │   ", "faint")
        t = self.meta(self.current) if self.current and self.engine.playing else None
        fmt, kbps = "", 0
        if t:
            fmt, kbps = self._facts.get(self.current) or (
                t.get("fmt") or ("stream" if is_stream(self.current) else ""),
                t.get("bitrate") or 0)
        parts = [("format ", "faint"), (fmt or "—", "cyan" if fmt else "dim"), sep,
                 ("bitrate ", "faint"), (f"{kbps} kbps" if kbps else "—",
                                         "yellow" if kbps else "dim"), sep,
                 ("RAM ", "faint"), (f"{self._ram / 1048576:.0f} MB" if self._ram else "—",
                                     "green")]
        self.footer.set(parts)

    def _footer_tick(self):
        self._ram = process_ram()
        self._update_footer()
        self.after(2000, self._footer_tick)

    def _now_parts(self):
        t = self.meta(self.current) if self.current else None
        if not (self.engine.playing and t):
            return [("○ ", "faint"), ("Not playing", "dim"),
                    ("   press ", "faint"), ("enter", "claude_hi"),
                    (" on a track or type ", "faint"), ("/play", "purple")]
        if self.engine.paused:
            lead, tail = [("■ ", "yellow")], [("   paused", "yellow")]
        elif not self.engine.started:
            lead = [(SPINNER[self.spin_i % len(SPINNER)] + " ", "sym yellow")]
            tail = [("   loading…", "yellow")]
        else:
            lead = [(SPINNER[self.spin_i % len(SPINNER)] + " ", "sym claude")]
            tail = [(f"   {self.verb}…", "claude")]
        return lead + self._track_parts(t) + tail

    def _update_status(self):
        self.status.set(self._status_parts(fit=self.status))
        self.preset_line.set(self._preset_parts())
        if self.mini is not None:
            self.mini.fx_sync()

    def _status_parts(self, fit=None):
        """3.6: the bars are twice as long, the volume bar 4x. fit: the RichLine it
        goes in; when the window is too narrow for that, the bars get shorter (down to
        the 3.5 length and below) so nothing is cut off."""
        many = sum(self.fx_shown.values()) > 3
        base = 3 if many else 6                  # narrower bars with more controls
        room = fit.winfo_width() - 2 * fit._geo["padx"] if fit is not None else 0
        if room <= 40:                           # not laid out yet: full length
            return self._status_bars(base, many)
        for W in range(base, 0, -1):
            parts = self._status_bars(W, many)
            if fit.text_width(parts) <= room:
                return parts
        return parts

    def _status_bars(self, W, many):
        gap = "  " if many else "   "

        def bar(label, frac, col, tag, value, lit_on=True, scale=1):
            w = W * scale
            k = max(0, min(w, round(frac * w)))
            return [(f"{gap}{label} ", "dim " + tag), ("█" * k, col + " " + tag),
                    ("░" * (w - k), "faint " + tag),
                    (" " + value, (col if lit_on else "faint") + " " + tag)]
        parts = [("● shuffle" if self.shuffle else "○ shuffle",
                  ("green" if self.shuffle else "faint") + " c_shuffle"),
                 (gap, ""),
                 ("repeat ", ("dim" if self.repeat != "off" else "faint") + " c_repeat"),
                 (self.repeat, ("blue bold" if self.repeat != "off" else "faint") + " c_repeat")]
        parts += bar("vol", self.volume, "pink", "c_vol", f"{round(self.volume * 100)}%",
                     scale=4)
        for k in FX_KEYS:
            if self.fx_shown.get(k, True):
                _, label, short, lo, hi, dflt, _, col = FX[k]
                if many and k != "bass":
                    label = short
                v = getattr(self, k)
                txt = fx_text(k, v, short=many and k in ("bass", "treble"))
                parts += bar(label, (v - lo) / (hi - lo), col, "c_" + k, txt,
                             k == "speed" or v != dflt, scale=2)
        short = {"bpmmatch": "bpm", "flow": "flow", "karaoke": "kar", "8d": "8d"}
        on = [short[n] for n in short if self.exp[n]]
        if on:
            parts += [("   exp ", "dim"), ("·".join(on), "yellow")]
        if self._flash:
            parts = [("✗ ", "sym red"), (self._flash[0], "red bold"), ("    ", "")] + parts
        return parts

    def _preset_parts(self):
        """Save this song's settings, reset them, render the saved preset (3.4)."""
        state = self._preset_state()
        if not state:
            return []
        parts = [{"saved": ("● saved", "yellow c_save"),
                  "changed": ("○ save", "claude_hi bold c_save"),
                  "none": ("○ save", "faint c_save")}[state],
                 ("  ", ""), ("reset", ("claude_hi" if self._can_reset() else "faint") + " c_reset")]
        if self.current in self.presets:
            parts += [("  ", ""), ("render", ("faint" if self.render_job else "blue") + " c_render")]
        return parts

    # ---- loops ---------------------------------------------------------- #
    def tick(self):
        self._drain_scan()
        try:
            while True:
                done, result, error = self.ui_q.get_nowait()
                try:
                    done(result, error)
                except Exception as e:
                    self.err(f"Internal error: {e}")
        except queue.Empty:
            pass
        try:
            while True:
                kind, path = self.engine.events.get_nowait()
                if kind == "track":            # seamless transition already happened
                    self._became_current(path)
                elif kind == "mix":            # experimental BPM-matched blend started
                    if path:
                        self.sub(path)
                elif kind == "fallback":       # downloaded copy gone: streaming instead
                    self._download_lost(path)
                elif kind == "error":          # a stream failed; playback moves on
                    p, msg = path
                    self.err(f'Stream failed: {(self.meta(p) or {}).get("title", p)}')
                    self.sub(msg[:200])
                    self.sub("If this keeps happening, try /ytupdate.")
                elif path:                     # couldn't chain (e.g. sample-rate change)
                    self.play_path(path)
                else:                          # end of list, repeat off
                    self.stop()
        except queue.Empty:
            pass
        if self._flash and time.time() > self._flash[1]:
            self._flash = None
            self._update_status()
        if self.engine.playing and self.current:
            pos = self.engine.position()
            length = (self.meta(self.current) or {}).get("length", 0) or 1
            self.pos_lbl.configure(text=fmt_time(pos))
            self.seekbar.set(min(1.0, pos / length))
        self.after(250, self.tick)

    def spin(self):
        if self.engine.playing and not self.engine.paused:
            self.spin_i += 1
            self._update_now()
        self.after(120, self.spin)

    def _save_settings(self):
        save_json(SETTINGS_FILE, {"volume": self.volume, "shuffle": self.shuffle,
                                  "repeat": self.repeat, "last_dir": self.last_dir,
                                  "yt_checked": self.yt_checked, "folders": self.folders,
                                  "yt_client": list(YouTube._good) if YouTube._good else None,
                                  "muzakk_dir": self.muzakk_dir, "theme": self.theme,
                                  "custom_theme": self.custom_base, "alpha": self.alpha,
                                  "setup_done": self.setup_done,
                                  "backgrounds": self.backgrounds, "bg_dims": self.bg_dims,
                                  "bg_dir": self.bg_dir, "mini_pinned": self.mini_pinned,
                                  "mini_pos": self.mini_pos,
                                  "export_choice": self.export_choice, "font": self.font_pick,
                                  "font_sizes": self.font_sizes,
                                  "fx_controls": self.fx_shown,
                                  "visualizer": self.vis_index,
                                  "visualizer_name": VISUALIZERS[self.vis_index].name,
                                  "vis_mods": self.vis_mods,
                                  "window": self._window_state(),
                                  "experimental": {"bpmmatch": self.exp["bpmmatch"],
                                                   "flow": self.exp["flow"]}})

    # ---- window size (3.6) ---------------------------------------------- #
    def _is_zoomed(self):
        try:
            if sys.platform == "win32" or self.tk.call("tk", "windowingsystem") == "aqua":
                return self.state() == "zoomed"
            return bool(int(self.attributes("-zoomed")))
        except (tk.TclError, ValueError):
            return False

    def _set_zoomed(self, on):
        try:
            if sys.platform == "win32" or self.tk.call("tk", "windowingsystem") == "aqua":
                self.state("zoomed" if on else "normal")
            else:
                self.attributes("-zoomed", bool(on))
        except tk.TclError:
            pass

    def _window_resized(self, e):
        """Remember the window's normal size and whether it is maximized; full
        screen (the visualizer), the mini player and minimizing don't count."""
        if e.widget is not self:
            return
        try:
            if self.state() != "normal" and self.state() != "zoomed":
                return                              # withdrawn (mini player) or minimized
            if self.attributes("-fullscreen"):
                return
        except tk.TclError:
            return
        self.win_max = self._is_zoomed()
        if not self.win_max and e.width >= 200 and e.height >= 200:
            self.win_size = (e.width, e.height)

    def _window_state(self):
        w, h = self.win_size or (1120, 740)
        return {"w": int(w), "h": int(h), "max": bool(self.win_max)}

    def on_close(self):
        if self.editor is not None:
            if not self.editor.close():         # unsaved edits and the user said no
                return
        self._crawl = None
        self._save_settings()
        if self._ana_dirty:
            save_json(ANALYSIS_FILE, self.analysis)
        save_json(LIBRARY_FILE, list(self.tracks.values()))
        self.watch.stop()
        self.media.stop()
        try:
            self.engine.stop()
        finally:
            self.destroy()


def yt_selftest(query="daft punk around the world"):
    """Diagnostics for a packaged build (no console): search, resolve and decode 3 s
    of a YouTube track, writing the outcome to DATA_DIR/yt-selftest.txt."""
    lines, yt = [], YouTube()
    try:
        lines.append(f"ffmpeg: {find_tool('ffmpeg')}\ndeno: {find_tool('deno')}\n"
                     f"yt-dlp: {yt.version()}  problem: {yt.problem()}")
        t = time.time()
        m = yt.lookup(query)[0]
        lines.append(f"lookup {time.time() - t:.1f}s: {m['title']} (client {YouTube._good})")
        e = Engine()
        e.source = lambda p: yt.resolve(m)
        got, gen = 0, e._ffmpeg(m["path"], 0, 48000)
        for raw in gen:
            got += len(raw)
            if got >= 48000 * 8 * 3:
                break
        gen.close()
        lines.append(f"decoded {got / (48000 * 8):.1f}s of audio")
    except Exception as ex:
        lines.append(f"FAILED: {type(ex).__name__}: {ex}")
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    (DATA_DIR / "yt-selftest.txt").write_text("\n".join(lines), "utf-8")


def main():
    if "--yt-selftest" in sys.argv:
        return yt_selftest()
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # crisp text on HiDPI Windows
    except Exception:
        pass
    app = Muzak()
    args = [a for a in sys.argv[1:] if os.path.exists(a)]
    if args:                     # files/folders on the command line join the library
        app._scan(args)
    app.mainloop()


if __name__ == "__main__":
    main()
