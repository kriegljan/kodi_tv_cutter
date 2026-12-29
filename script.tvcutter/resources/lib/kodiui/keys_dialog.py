"""Settings > Editor > Assign keys...: the editor's actions with their keys.

Select an action, press the new key (like VS Code's keyboard shortcuts).
While the "press a key" dialog is open, the capture keymap sends the keys to
TV Cutter instead of Kodi (see keymap.py), so e.g. Play does not resume the
music behind the settings. The key is recognised twice: the dialog sees its
button code (every key, also keys Kodi has no name for), the capture keymap's
notification tells its name ("remote: red").

Own keys are stored in the add-on's profile (keys.json) and go into the
editor's keymap. An own key that is a built-in key takes over (after asking).
"""

from __future__ import annotations

import threading
import time

import xbmc
import xbmcgui

from tvcutter.keys import ACTION_IDS, ACTIONS, Key, KeyBindings

from . import keymap
from . import layout as L
from .uicache import UiCache
from .common import ADDON, ADDON_ID, ADDON_NAME, ADDON_PATH, KEYS_FILE, log, tr

CAPTURE_SECONDS = 10
NAME_WAIT = 2.0          # s: the capture keymap's notification follows the key (measured: ~40 ms)
CODE_ONLY_WAIT = 0.2     # s: a key outside the capture keymap: no name will come
PAIR_WAIT = 0.5          # s: a name without a key press in this dialog is stale (see learned)

ACTION_PREVIOUS_MENU, ACTION_NAV_BACK = 10, 92
ACTION_BUILT_IN_FUNCTION = 122                    # the key went through the capture keymap
NAVIGATION_ACTIONS = {1, 2, 3, 4, 7}              # left right up down select
KEY_MOUSE = 0xE000

_STRING = {a: sid for a, _, sid in ACTIONS}
_STEPS = {"back_small": 0, "fwd_small": 0, "back_medium": 1, "fwd_medium": 1, "back_large": 2, "fwd_large": 2}
_STEP_SETTINGS = (("second_step_small", "frame_step_small", 10, 1),
                  ("second_step_medium", "frame_step_medium", 30, 5),
                  ("second_step_large", "frame_step_large", 120, 25))

# built-in keys of the editor -> action (keymap commands + the number keys' meaning)
_COMMAND_ACTION = {"pause": "playpause", "stop": "leave", "forward": "fwd_medium", "rewind": "back_medium",
                   "next": "fwd_large", "prev": "back_large", "none": None}
_DIGIT_ACTION = {0: "nextmark", 1: "back_small", 2: "undo", 3: "fwd_small", 4: "back_medium", 5: "mark",
                 6: "fwd_medium", 7: "back_large", 8: "playpause", 9: "fwd_large"}


# key names shown in the UI (Kodi's names -> string ids; English = the names keys.py shows)
KEY_NAMES = {
    "play": 32300, "pause": 32301, "stop": 32302, "forward": 32303, "fastforward": 32303,
    "reverse": 32304, "rewind": 32304, "skipplus": 32305, "skipminus": 32306,
    "red": 32307, "green": 32308, "yellow": 32309, "blue": 32310, "info": 32311, "menu": 32312,
    "title": 32313, "display": 32314, "record": 32315, "subtitle": 32316, "language": 32317,
    "teletext": 32318, "guide": 32319, "mute": 32320, "volume_mute": 32320, "volumeplus": 32321,
    "volume_up": 32321, "volumeminus": 32322, "volume_down": 32322, "channelplus": 32323,
    "channelminus": 32324, "pageplus": 32325, "pageminus": 32326, "select": 32327, "up": 32328,
    "down": 32329, "left": 32194, "right": 32195, "back": 32196, "playlist": 32330, "eject": 32331,
    "power": 32332, "livetv": 32333, "recordedtv": 32334, "epgsearch": 32335, "clear": 32336,
    "enter": 32337, "start": 32338, "liveradio": 32339, "space": 32340, "play_pause": 32341,
    "next_track": 32342, "prev_track": 32343, "pageup": 32344, "pagedown": 32345, "home": 32346,
    "end": 32347, "insert": 32348, "delete": 32349, "tab": 32350, "escape": 32351, "backspace": 32352,
    "return": 32353, "printscreen": 32354,
}
MOD_NAMES = {"ctrl": 32360, "shift": 32361, "alt": 32362, "super": 32363, "meta": 32364}


def devices() -> dict:
    """Translated device, key and modifier names for Key.label() / short_label()."""
    return {"remote": tr(32188), "keyboard": tr(32189), "appcommand": tr(32190), "code": tr(32191),
            "long": tr(32192), "names": {k: tr(s) for k, s in KEY_NAMES.items()},
            "mods": {k: tr(s) for k, s in MOD_NAMES.items()}}


def _int_setting(key: str, default: int) -> int:
    try:
        value = ADDON.getSettingInt(key)
        return value if value > 0 else default
    except Exception:
        return default


def _step(action: str) -> tuple:
    """(seconds, "N frames") of a step action, from the settings."""
    sec, frm, sec_default, frm_default = _STEP_SETTINGS[_STEPS[action]]
    frames = _int_setting(frm, frm_default)
    return _int_setting(sec, sec_default), f"{frames} {tr(32045) if frames == 1 else tr(32193)}"


def action_name(action: str) -> str:
    text = tr(_STRING[action])
    return text.format(*_step(action)) if action in _STEPS else text


# what an action does (Key mapping window)
_DESCRIPTION = {"mark": 32230, "undo": 32231, "nextmark": 32232, "playpause": 32233,
                "back_small": 32234, "back_medium": 32234, "back_large": 32234,
                "fwd_small": 32235, "fwd_medium": 32235, "fwd_large": 32235,
                "prev_cut": 32236, "next_cut": 32237, "leave": 32238}


def description(action: str) -> str:
    text = tr(_DESCRIPTION[action])
    return text.format(*_step(action)) if action in _STEPS else text


def mapping_rows(bindings: KeyBindings, remote_layout: bool) -> list:
    """Rows of the Key mapping window: [(name, keys, info)] - every action with its
    built-in keys (+ own key), then how to move around and the cut list."""
    names = devices()
    rows = []
    for action in ACTION_IDS:
        builtin = builtin_text(action, remote_layout)
        own = bindings.get(action)
        keys = "  +  ".join(k for k in (builtin, own.short_label(names) if own else "") if k)
        info = "\n\n".join([description(action),
                             tr(32166).format(builtin or "-") + "\n"
                             + tr(32224).format(own.label(names) if own else "-")])
        rows.append((action_name(action), keys or "-", info))
    rows.append((tr(32225), tr(32241), tr(32239)))
    rows.append((tr(32223), tr(32242), tr(32240)))
    return rows


def builtin_keys() -> list:
    """[(Key, action or None)]: the editor's built-in keys (None = only blocked, e.g. "q")."""
    out = []
    for device, entries in keymap.PLAYER_KEYS.items():
        for name, mod, command in entries:
            out.append((Key(device, name, keymap._mods(mod)), _COMMAND_ACTION.get(command)))
    for d, n in enumerate(keymap.NAMES):
        for device, name in (("remote", n), ("keyboard", n), ("keyboard", "numpad" + n)):
            out.append((Key(device, name), _DIGIT_ACTION[d]))
    return out


def builtin_action(key: Key) -> "str | None":
    for k, action in builtin_keys():
        if k.same_key(key):
            return action
    return None


def builtin_text(action: str, remote_layout: bool) -> str:
    """Short list of the built-in keys of *action* for the list (remote keys + number)."""
    labels = devices()
    nav = {"mark": "select", "back_small": "left", "fwd_small": "right"}
    names = []
    if remote_layout and action in nav:
        names.append(Key("remote", nav[action]).short_label(labels))
    for key, a in builtin_keys():
        if a == action and key.device == "remote":
            names.append(key.short_label(labels))
    if action == "leave":
        names.append(Key("remote", "back").short_label(labels))
    return ", ".join(dict.fromkeys(names))


class CaptureDialog(xbmcgui.WindowXMLDialog):
    """"Press the key for: <action>" - records the first key (see module doc)."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.title = ""
        self.code = None          # button code from onAction
        self.code_time = 0.0
        self.via_keymap = False   # the key went through the capture keymap: its name follows
        self.key = None           # Key from the capture keymap's notification
        self.key_time = 0.0
        self.cancelled = False
        self.monitor = None       # created by the waiting thread
        self.ui = UiCache(self)   # GUI thread and waiting thread update labels (see uicache.py)

    def onInit(self):
        self.ui.label(L.CAPTURE_TITLE, tr(32161))
        self.ui.label(L.CAPTURE_ACTION, self.title)
        self.ui.label(L.CAPTURE_HINT, tr(32162))
        self.ui.label(L.CAPTURE_MESSAGE, "")
        self.ui.label(L.CAPTURE_COUNTDOWN, str(CAPTURE_SECONDS))

    def onAction(self, action):
        aid, code = action.getId(), action.getButtonCode()
        log(f"capture: action {aid} code {code}", xbmc.LOGDEBUG)
        if self.cancelled or self.code is not None:
            return
        if aid in (ACTION_PREVIOUS_MENU, ACTION_NAV_BACK):
            self.cancelled = True
        elif aid in NAVIGATION_ACTIONS:
            self.ui.label(L.CAPTURE_MESSAGE, tr(32163))
        elif code and not KEY_MOUSE <= code < KEY_MOUSE + 0x1000:
            self.via_keymap = aid == ACTION_BUILT_IN_FUNCTION
            self.code_time = time.monotonic()
            self.code = code

    def learned(self, message: str):
        """The capture keymap's notification: the key's name. It only counts together
        with a key press seen by this dialog (every key of the capture keymap also
        arrives as an action, measured). Measured in Kodi: right after one key was
        captured, the next capture dialog got that key's name again 50 ms after
        opening, without any key press - it took the previous key."""
        key = Key.from_learn(message)
        if key is not None and self.key is None and not self.cancelled:
            self.key, self.key_time = key, time.monotonic()

    def finished(self, now: float) -> bool:
        if self.cancelled:
            return True
        if self.code is None:
            if self.key is not None and now - self.key_time > PAIR_WAIT:
                log(f"capture: ignored {self.key} - no key press in this dialog", xbmc.LOGWARNING)
                self.key = None
            return False
        if self.key is not None:
            return True
        return now - self.code_time > (NAME_WAIT if self.via_keymap else CODE_ONLY_WAIT)

    def result(self) -> "Key | None":
        if self.cancelled or not self.code:
            return None
        if self.key is not None:
            k = self.key
            return Key(k.device, k.name, k.mods, self.code)
        return Key(code=self.code)


class _LearnMonitor(xbmc.Monitor):
    def __init__(self, dialog):
        super().__init__()
        self.dialog = dialog

    def onNotification(self, sender, method, data):
        if sender == ADDON_ID and method.startswith("Other.learn"):
            self.dialog.learned(method[len("Other."):])


def _wait(dialog: CaptureDialog, stop: threading.Event, seconds: float):
    """Own thread (the GUI thread is in doModal): notifications are delivered to the
    thread that created the Monitor. Closes the dialog when done."""
    dialog.monitor = _LearnMonitor(dialog)
    start, shown = time.monotonic(), None
    try:
        while not stop.is_set():
            if dialog.monitor.waitForAbort(0.05):
                dialog.cancelled = True
                break
            now = time.monotonic()
            left = max(0, int(seconds - (now - start) + 0.999))
            if left != shown:
                shown = left
                keymap.heartbeat()
                dialog.ui.label(L.CAPTURE_COUNTDOWN, str(left))
            if dialog.finished(now) or left == 0:
                break
    finally:
        dialog.close()


def capture(title: str) -> "Key | None":
    """Show "press the key for <title>"; the key, or None (Back / nothing pressed).

    From the editor (Key mapping > Change keys) the editor's keymap is active: it maps
    the player keys too and would win over the capture keymap. It is taken out while
    waiting for the key and put back afterwards."""
    editor_keymap = keymap.suspend()
    keymap.install_capture(ADDON_ID)
    try:
        dialog = CaptureDialog("script-tvcutter-keycapture.xml", ADDON_PATH, "default", "1080i")
        dialog.title = title
        stop = threading.Event()
        waiter = threading.Thread(target=_wait, args=(dialog, stop, CAPTURE_SECONDS), daemon=True)
        waiter.start()
        dialog.doModal()
        stop.set()
        waiter.join(2)
        key = dialog.result()
        cancelled = dialog.cancelled
        del dialog
    finally:
        keymap.resume(editor_keymap)
        keymap.remove_capture()
    if key is None and not cancelled:
        xbmcgui.Dialog().notification(ADDON_NAME, tr(32165), xbmcgui.NOTIFICATION_INFO, 3000)
    log(f"captured key for {title!r}: {key}")
    return key


def _confirm(bindings: KeyBindings, action: str, key: Key) -> bool:
    """Ask before a key changes its meaning. False: keep everything as it is."""
    label, name = key.label(devices()), action_name(action)
    other = bindings.action_for(key)
    if other == action:
        return False
    if other is not None:
        return xbmcgui.Dialog().yesno(ADDON_NAME, tr(32184).format(label, action_name(other), name))
    built = builtin_action(key)
    if built == action:
        xbmcgui.Dialog().notification(ADDON_NAME, tr(32186).format(label, name), xbmcgui.NOTIFICATION_INFO, 4000)
        return False
    if built is not None:
        built_name = action_name(built)
        return xbmcgui.Dialog().yesno(ADDON_NAME, tr(32185).format(label, built_name, name, built_name))
    return True


def run():
    """The "Assign keys" list until Back."""
    try:
        remote_layout = ADDON.getSettingInt("key_layout") == 0       # 0 = remote, 1 = numbers
    except Exception:
        remote_layout = True
    bindings = KeyBindings.load(KEYS_FILE)
    pos = 0
    while True:
        items = []
        for action in ACTION_IDS:
            own = bindings.get(action)
            builtin = builtin_text(action, remote_layout)
            items.append(xbmcgui.ListItem(f"{action_name(action)}:   {own.label(devices()) if own else '-'}",
                                          tr(32166).format(builtin) if builtin else ""))
        items.append(xbmcgui.ListItem(tr(32167), ""))
        choice = xbmcgui.Dialog().select(tr(32160), items, preselect=pos, useDetails=True)
        if choice < 0:
            return
        pos = choice
        if choice == len(ACTION_IDS):
            if bindings.keys and xbmcgui.Dialog().yesno(ADDON_NAME, tr(32168)):
                bindings.clear()
                bindings.save(KEYS_FILE)
            continue
        action = ACTION_IDS[choice]
        if bindings.get(action) is not None:
            sub = xbmcgui.Dialog().select(action_name(action), [tr(32169), tr(32183)])
            if sub < 0:
                continue
            if sub == 1:
                bindings.remove(action)
                bindings.save(KEYS_FILE)
                continue
        key = capture(action_name(action))
        if key is None or not _confirm(bindings, action, key):
            continue
        bindings.assign(action, key)
        bindings.save(KEYS_FILE)
        xbmcgui.Dialog().notification(ADDON_NAME, tr(32187).format(action_name(action), key.label(devices())),
                                      xbmcgui.NOTIFICATION_INFO, 3000)
