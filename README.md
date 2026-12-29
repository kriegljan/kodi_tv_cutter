# TV Cutter

A Kodi add-on for cutting the commercials out of TV recordings, right on the TV
with the remote control. No PC and no extra software needed.

Watch the recording, press OK at the start and at the end of each ad break, and TV
Cutter writes a clean copy of the movie, losslessly and accurate to the frame.

## Features

- **Recordings** from TVHeadend and/or a local folder, newest first.
- **Marking with the remote**: while playing, skip by seconds; when paused, step
  frame by frame, with a strip of the exact frames around the current position.
  Cut lists are saved, so you can stop and continue later.
- **Help with finding the cut**: TV Cutter offers to move a mark to the nearest scene
  cut, and it notices when the movie repeats a few seconds after the break.
- **Lossless cutting with ffmpeg**: the default mode re-encodes only a few frames
  around each cut and copies the rest, so the cuts are frame-exact. A faster mode
  cuts at keyframes only.
- **In the background** (Kodi stays usable) or **in the foreground** with progress and
  Cancel. Kodi doesn't shut down by itself while a cut is running.
- **Sound check**: after every cut TV Cutter compares the sound of the movie with the
  recording and warns if it seems to be missing (and then doesn't offer to delete
  the recording).
- **Naming**: suggests the recording's title. With the optional
  [TMDB](https://www.themoviedb.org) search you pick the movie from a list, and TV
  Cutter names it `Title (Year)`, the name Kodi's movie library recognises reliably.
- **Output** next to the recording, into any folder, or onto a network share
  (smb://, nfs://), optionally with a folder per movie. Afterwards TV Cutter can
  delete the original recording.
- **Your keys**: arrows/OK/skip or number-key layout, your own key for every action,
  and a key overview inside the editor.
- English and German.

## Requirements

- Kodi 21 "Omega" (developed on LibreELEC 12.2 and desktop Kodi 21.3).
- ffmpeg and ffprobe. On LibreELEC and CoreELEC, TV Cutter offers to install the
  **FFmpeg Tools** add-on when it starts. On a desktop, ffmpeg on the PATH is
  enough, or you can set its path in the settings.
- Recordings as MPEG-TS (`.ts`, e.g. from TVHeadend), MPEG-2 or H.264.

## Installation

Install TV Cutter through its Kodi repository, so Kodi keeps it up to date by itself.

1. Download **`repository.tvcutter-1.0.0.zip`** from the
   [latest release](https://github.com/kriegljan/kodi_tv_cutter/releases/latest) and copy
   it to a place Kodi can open (USB stick, network share, or the device's Downloads
   folder).
2. In Kodi, turn on Settings > System > Add-ons > *Unknown sources*.
3. Add-ons > *Install from zip file*, then pick the zip. Kodi reports "TV Cutter
   Repository" as installed.
4. Add-ons > *Install from repository* > TV Cutter Repository > Program add-ons >
   **TV Cutter** > Install.

New TV Cutter versions then arrive as Kodi add-on updates.

To build the add-on zip yourself instead (no automatic updates), run
`python3 devtools/pack.py` (Python 3.11 or newer, no extra packages) and install
`dist/script.tvcutter-<version>.zip` from zip.

## Quick start

1. Programs > Add-ons > **TV Cutter**, then choose a recording.
2. Find the start of an ad break and press **OK** on the last frame you want to keep.
   Press **OK** again on the last frame of the ads. Do the same for every break.
3. Choose **Cut**, pick or search a name, and confirm.

The **Key mapping** button in the editor lists every key. All options are in the
add-on settings. On slow devices (e.g. a Raspberry Pi 3), turn off the scene cut
search there (Editor > Scene cuts).

## Problems?

Settings > Help > *Send logs to the developer* uploads TV Cutter's logs to
paste.kodi.tv (Team Kodi's paste service) and shows a link. Please report it as an
[issue](https://github.com/kriegljan/kodi_tv_cutter/issues) together with that link;
the QR code in the dialog opens a new issue on your phone with the link filled in.
Anyone with the link can read the logs: they contain names of recordings and folder
paths, but no passwords.

## TMDB

The movie search is optional and needs your own free TMDB API key. The add-on's
settings (Output > *What is it for, how do I get a key?*) explain how to get one.

This product uses the TMDB API but is not endorsed or certified by TMDB.

## Development

Pure Python. In Kodi it uses `script.module.pyqrcode` (installed automatically from
Kodi's official repository) for the QR code of the log link. To run the tests:
`tests/run_tests.sh`.

## License

GPL-2.0-or-later
