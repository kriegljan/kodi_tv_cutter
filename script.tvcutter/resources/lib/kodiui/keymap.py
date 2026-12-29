"""Temporary keymaps: keys -> notifications to TV Cutter instead of Kodi.

An add-on window cannot stop Kodi from handling a key: Kodi's global player
actions (Play/Pause/Stop/FastForward/Skip...) act on whatever Kodi plays, even
behind the editor. After Stop, for example, the Play key made Kodi resume its
current playlist (e.g. the music played before the editor was opened).
And Kodi's player collects digits as a "jump to time" code that the pause key
confirms ("9" + pause -> 00:00:09).

Editor keymap (while the editor is open): player keys, number keys and the
user's own keys (settings > Assign keys) -> ``NotifyAll(script.tvcutter,<command>)``,
so Kodi itself never receives them. Kodi's text input dialogs use only their
own keymap section, so typing is not affected.

Capture keymap (while "press a key" is shown): every named key of Kodi's
global keymap sections plus all remote / common keyboard key names ->
``NotifyAll(script.tvcutter,learn:<device>:<name>)``. Without it the pressed
key would also do its normal job (measured: Play paused the music behind the
dialog, Red opened Kodi's TV window on top of it). Arrows, OK and Back are
left alone (navigation, Back cancels): Kodi stays usable whatever happens.

Safety: both are removed when their window closes; the service removes a
stale one (add-on crashed) once the heartbeat stops.
"""

from __future__ import annotations

import os
import time
import xml.etree.ElementTree as ET

import xbmc
import xbmcgui
import xbmcvfs

from tvcutter import fsutil
from tvcutter.keys import NAVIGATION, Key

FILE = "special://profile/keymaps/script.tvcutter.editor.xml"
CAPTURE_FILE = "special://profile/keymaps/script.tvcutter.capture.xml"
HEARTBEAT = "script.tvcutter.editor.heartbeat"
NAMES = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine"]
KEYMAP_DIRS = ["special://xbmc/system/keymaps", "special://profile/keymaps"]


def _path(file: str = FILE) -> str:
    return xbmcvfs.translatePath(file)


# Kodi's default player keys (system/keymaps keyboard.xml, remote.xml, appcommand.xml,
# <global> sections) -> editor command. (key, modifiers) for the keyboard.
PLAYER_KEYS = {
    "keyboard": [("space", "", "pause"), ("p", "", "pause"), ("play_pause", "", "pause"),
                 ("p", "ctrl", "pause"), ("p", "ctrl,shift", "pause"),
                 ("x", "", "stop"), ("stop", "", "stop"), ("s", "ctrl,shift", "stop"),
                 ("f", "", "forward"), ("fastforward", "", "forward"), ("f", "ctrl,shift", "forward"),
                 ("r", "", "rewind"), ("rewind", "", "rewind"), ("b", "ctrl,shift", "rewind"),
                 ("period", "", "next"), ("next_track", "", "next"), ("f", "ctrl", "next"),
                 ("comma", "", "prev"), ("prev_track", "", "prev"), ("b", "ctrl", "prev"),
                 ("q", "", "none"), ("left", "ctrl", "none"), ("right", "ctrl", "none")],
    "remote": [("play", "", "pause"), ("pause", "", "pause"),
               ("stop", "", "stop"), ("forward", "", "forward"), ("reverse", "", "rewind"),
               ("skipplus", "", "next"), ("skipminus", "", "prev")],
    "appcommand": [("play_pause", "", "pause"), ("play", "", "pause"), ("pause", "", "pause"),
                   ("stop", "", "stop"), ("browser_stop", "", "stop"), ("fastforward", "", "forward"),
                   ("rewind", "", "rewind"), ("next_track", "", "next"), ("prev_track", "", "prev")],
}
COMMANDS = {"pause", "stop", "forward", "rewind", "next", "prev", "none", "prevcut", "nextcut"}

# All key names of Kodi's remote translator (CIRTranslator) - checked against Kodi 21's
# log (names unknown to Kodi are logged as "Can't find button") - and common keyboard names. In the
# capture keymap they give every key a readable name, also keys Kodi has no action for.
REMOTE_NAMES = (
    "left right up down select enter back menu info display title play pause reverse forward "
    "skipplus skipminus stop zero one two three four five six seven eight nine power mytv "
    "mymusic mypictures myvideo record start volumeplus volumeminus channelplus channelminus "
    "pageplus pageminus mute recordedtv guide livetv liveradio epgsearch star hash clear "
    "playlist teletext red green yellow blue subtitle language eject contentsmenu rootmenu "
    "topmenu dvdmenu print").split()
KEYBOARD_NAMES = (
    [chr(c) for c in range(ord("a"), ord("z") + 1)] + NAMES + ["numpad" + n for n in NAMES]
    + [f"f{i}" for i in range(1, 13)]
    + ("space tab home end pageup pagedown insert delete printscreen menu minus plus equals period "
       "comma forwardslash backslash semicolon quote leftbracket rightbracket numpaddivide numpadtimes "
       "numpadminus numpadplus numpadperiod play_pause stop next_track prev_track fastforward rewind "
       "record volume_up volume_down volume_mute browser_forward browser_refresh browser_stop "
       "browser_search browser_favorites browser_home launch_mail launch_media_select "
       "launch_app1_pc_icon launch_app2_pc_icon launch_file_browser launch_media_center "
       "sleep").split())


def _mods(mod: str) -> tuple:
    return tuple(sorted(m.strip().lower() for m in mod.split(",") if m.strip()))


def _xml(body: str, comment: str) -> str:
    return ("<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n"
            f"<!-- {comment}; removed automatically -->\n"
            f"<keymap><global>{body}</global></keymap>\n")


def _sections(entries) -> str:
    """entries: [(device, element)] -> <device>...</device> sections in a fixed order."""
    order = ["keyboard", "remote", "appcommand"]
    by_device = {}
    for device, element in entries:
        by_device.setdefault(device, []).append(element)
    devices = order + sorted(d for d in by_device if d not in order)
    return "".join(f"<{d}>{''.join(by_device[d])}</{d}>" for d in devices if d in by_device)


def content(addon_id: str, digits: bool = True, custom=()) -> str:
    """Editor keymap. *custom*: [(tvcutter.keys.Key, command)] - the user's own keys;
    one that is also a built-in key replaces the built-in entry."""
    def notify(command: str) -> str:
        return f"NotifyAll({addon_id},{command})"

    own = {key.identity for key, _ in custom}
    builtin = [(d, k, m, c) for d in PLAYER_KEYS for k, m, c in PLAYER_KEYS[d]]
    if digits:
        for d, n in enumerate(NAMES):
            builtin += [("keyboard", n, "", f"key{d}"), ("keyboard", "numpad" + n, "", f"key{d}"),
                        ("remote", n, "", f"key{d}")]
    entries = [Key(device, name, _mods(mod)).keymap_entry(notify(command))
               for device, name, mod, command in builtin
               if (device, name, _mods(mod)) not in own]
    entries += [key.keymap_entry(notify(command)) for key, command in custom]
    return _xml(_sections(entries), "installed by TV Cutter while its editor is open")


def global_keys(dirs=None) -> set:
    """Keys of the <global> sections of all keymaps Kodi loads (system + profile,
    without TV Cutter's own): the keys that would act globally while a key is
    being captured. Broken files are skipped."""
    found = set()
    for d in dirs if dirs is not None else [xbmcvfs.translatePath(p) for p in KEYMAP_DIRS]:
        try:
            files = sorted(os.listdir(d))
        except OSError:
            continue
        for f in files:
            if not f.lower().endswith(".xml") or f.startswith("script.tvcutter."):
                continue
            try:
                root = ET.parse(os.path.join(d, f)).getroot()
            except (ET.ParseError, OSError):
                continue
            for section in root:
                if section.tag.lower() != "global":
                    continue
                for device in section:
                    dev = device.tag.lower()
                    if dev not in ("keyboard", "remote", "appcommand"):
                        continue
                    for button in device:
                        name = button.tag.lower()
                        if name == "key":
                            code = button.get("id", "")
                            try:
                                found.add(Key(code=int(code, 0)))
                            except ValueError:
                                pass
                        else:
                            found.add(Key(dev, name, _mods(button.get("mod", ""))))
    return found


def capture_keys(dirs=None) -> list:
    """Keys the capture keymap redirects: Kodi's global keys, TV Cutter's built-in
    keys, all remote and common keyboard names - not the navigation keys."""
    keys = set(global_keys(dirs))
    keys |= {Key("remote", n) for n in REMOTE_NAMES}
    keys |= {Key("keyboard", n) for n in KEYBOARD_NAMES}
    keys |= {Key(d, k, _mods(m)) for d in PLAYER_KEYS for k, m, _ in PLAYER_KEYS[d]}
    # navigation keys stay untouched, also held down (e.g. OK held = context menu)
    keys = [k for k in keys if not (k.name in NAVIGATION.get(k.device, ()) and set(k.mods) <= {"longpress"})]
    return sorted(keys, key=lambda k: (k.device, k.name, k.mods, k.code))


def capture_content(addon_id: str, keys) -> str:
    entries = [k.keymap_entry(f"NotifyAll({addon_id},{k.learn_message()})") for k in keys]
    return _xml(_sections(entries), "installed by TV Cutter while it waits for a key")


def _write(file: str, text: str) -> None:
    path = _path(file)
    fsutil.makedirs(os.path.dirname(path))
    fsutil.write_text(path, text)
    heartbeat()
    xbmc.executebuiltin("Action(reloadkeymaps)")


def install(addon_id: str, digits: bool = True, custom=()) -> None:
    _write(FILE, content(addon_id, digits, custom))


def install_capture(addon_id: str) -> None:
    _write(CAPTURE_FILE, capture_content(addon_id, capture_keys()))


def remove(file: str = FILE) -> None:
    path = _path(file)
    if fsutil.exists(path):
        try:
            fsutil.remove(path)
        except OSError:
            return
        xbmc.executebuiltin("Action(reloadkeymaps)")
    if not any(fsutil.exists(_path(f)) for f in (FILE, CAPTURE_FILE)):
        xbmcgui.Window(10000).clearProperty(HEARTBEAT)


def remove_capture() -> None:
    remove(CAPTURE_FILE)


def suspend() -> "str | None":
    """Take the editor keymap out while a key is being captured (it would win over the
    capture keymap: loaded later, same keys). Returns it for resume(); None if none."""
    path = _path(FILE)
    if not fsutil.exists(path):
        return None
    text = fsutil.read_text(path)
    fsutil.remove(path)       # Kodi reloads with the capture keymap right after
    return text


def resume(text: "str | None") -> None:
    if text is not None:
        _write(FILE, text)


def heartbeat() -> None:
    xbmcgui.Window(10000).setProperty(HEARTBEAT, str(time.time()))


def remove_if_stale(max_age: float = 15.0) -> bool:
    """Called by the service: remove the keymaps if nothing of TV Cutter is alive."""
    present = [f for f in (FILE, CAPTURE_FILE) if fsutil.exists(_path(f))]
    if not present:
        return False
    try:
        last = float(xbmcgui.Window(10000).getProperty(HEARTBEAT) or 0)
    except ValueError:
        last = 0.0
    if time.time() - last > max_age:
        for f in present:
            remove(f)
        return True
    return False
