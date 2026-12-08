# Muzakk Player changelog

## 3.7
- Visualizers: Oscilloscope is now first in the list.
- Mini player: shows just "song - artist", Previous / Play / Next as text buttons, and the song's progress (4:56/5:05) on the right; scroll it to skip forward or back. The hint now sits inside the command box, and the × button is gone (Full player does the same).
- Simplified keyboard navigation.
- Mini player: the ✻ animation is back, beside the song name; it no longer makes long names stutter as they scroll.
- Effects: treble removed. Songs saved with a treble setting now play with treble at 0; their other saved effects are kept.

## 3.6
- Status line: the volume bar is 4x longer and the effect bars twice as long. In a narrow window they shorten as needed so nothing is cut off.
- Mini player: the spinning ✻ before the song name is gone, so long names scroll smoothly.
- The window opens at the size you left it (and maximized if it was).

## 3.5
- Settings: "Check for updates" now answers right there ("Up to date", or "New version found" with an Update now button) instead of closing the settings.
- Settings: this changelog, under the Changelog button.
- Mini player: no window border (drag it by any empty spot to move it), a × button to close it, and long song names scroll from right to left.
- Mini player: the volume is now a number like the effects (vol spd rvb ...); scroll it to change it.
- Visualizers: the Edit button in the visualizer's bottom bar (or the E key) opens its modifiers: speed (how fast it moves), density (how much of it there is) and variance (extra shapes in contrasting colours). Drag or scroll a slider, double-click it to reset it. "save" keeps them for that visualizer. Press Edit again (or Esc) to close them.
- Visualizers: the ▲ next to the visualizer's name opens a list of all of them.
- New visualizer: Hacker Terminal, a fake hacking screen that types code by itself (faster when the music is loud). Variance turns it from green-on-black to the colours of a code website. Text that scrolls off the screen is deleted, so it can run for hours.

## 3.4
- Effects: echo removed; bass and treble added (-12 to +12 dB).
- Settings (gear button): choose which song controls are shown; check for updates from GitHub. Updating never touches your themes, playlists, presets or settings.
- Presets row: save, reset and render (bakes a song's effects into a new file).
- Visualizers: 10 of them (Spectrum Bars, Oscilloscope, Ambience Swirl, Warp Tunnel, Starfield, Radial Spectrum, Fire Waves, Particle Fountain, Stereo Lissajous, Glitch Art). Full screen with F, F11 or a double-click.
- Theme editor: changes show in its preview until you press Apply theme.
- Mini player remembers where you moved it.
- "Open file location" in the song right-click menu.

## 3.3
- Pitch slider (semitones, same tempo) and per-song settings: every song starts at the defaults; "save" keeps a preset for that song (marked ●).
- Mini player shows the effects as numbers you can scroll.
- Experimental commands: /bpm, BPM-matched crossfade, /flow and more (listed in /help).
- Editor: Smart Extend makes a song longer by looping its own bars.

## 3.1
- Font sizes per player area in the theme editor, with a live preview.
- Keyboard media keys work everywhere.

## 3.0
- Pictures behind the whole window, and everything opens inside the one Muzakk window.
- WAV support, format and bitrate in the footer, Export dialog in the editor.
- Mini player.
- Pauses when the audio output changes (for example, headphones unplugged).
