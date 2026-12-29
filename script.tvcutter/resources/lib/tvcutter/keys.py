"""User-assigned keys for the editor's actions (no Kodi dependency).

A key is identified the way Kodi's keymaps name it: device ("remote",
"keyboard", "appcommand"), key name and modifiers - e.g. remote "red" or
keyboard ctrl+shift+"p". A key Kodi has no name for (seen only as a button
code in the capture dialog) is identified by its code; keymaps address it as
``<keyboard><key id="CODE">`` (works for every device: Kodi keeps one map per
window for all of them - tested with remote and keyboard codes in Kodi 21).

Each editor action can have one own key in addition to the built-in ones of
the key layout. An own key that is also a built-in key replaces the built-in
meaning while the editor is open.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass

from . import fsutil

# (action, editor command sent by the keymap, string id of its name)
# The commands are those of the temporary keymap: keyN = number key N of the
# editor (see tvcutter.editor), pause = play/pause, stop = leave, prevcut /
# nextcut = jump to the previous / next scene cut (no built-in key).
ACTIONS = [
    ("mark", "key5", 32170),
    ("undo", "key2", 32171),
    ("nextmark", "key0", 32172),
    ("playpause", "pause", 32173),
    ("back_small", "key1", 32174),
    ("fwd_small", "key3", 32175),
    ("back_medium", "key4", 32176),
    ("fwd_medium", "key6", 32177),
    ("back_large", "key7", 32178),
    ("fwd_large", "key9", 32179),
    ("prev_cut", "prevcut", 32200),
    ("next_cut", "nextcut", 32201),
    ("leave", "stop", 32181),
]
COMMAND = {a: c for a, c, _ in ACTIONS}
ACTION_IDS = [a for a, _, _ in ACTIONS]

# keys that move the focus / confirm / go back: the editor needs them for the
# cut list and the buttons, the capture dialog for cancelling - never assignable
NAVIGATION = {
    "remote": {"up", "down", "left", "right", "select", "enter", "back"},
    "keyboard": {"up", "down", "left", "right", "return", "enter", "numpadenter", "escape", "backspace",
                 "browser_back"},
    "appcommand": {"browser_back"},
}

MODIFIERS = ("ctrl", "shift", "alt", "super", "meta", "longpress")

# display names (Kodi's key names are short and lower case)
_PRETTY = {
    "skipplus": "Skip +", "skipminus": "Skip -", "forward": "Fast forward", "reverse": "Rewind",
    "fastforward": "Fast forward", "play_pause": "Play/Pause", "next_track": "Next track",
    "prev_track": "Previous track", "volumeplus": "Volume +", "volumeminus": "Volume -",
    "channelplus": "Channel +", "channelminus": "Channel -", "pageplus": "Page +", "pageminus": "Page -",
    "volume_up": "Volume +", "volume_down": "Volume -", "volume_mute": "Mute",
    "select": "OK", "star": "*", "hash": "#", "period": ".", "comma": ",", "minus": "-", "plus": "+",
    "contentsmenu": "Contents menu", "rootmenu": "Root menu", "topmenu": "Top menu", "dvdmenu": "DVD menu",
    "livetv": "Live TV", "liveradio": "Live radio", "mytv": "My TV", "recordedtv": "Recorded TV",
    "epgsearch": "EPG search", "mymusic": "My music", "myvideo": "My videos", "mypictures": "My pictures",
    "pageup": "Page up", "pagedown": "Page down",
}
_DIGITS = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine"]
_PRETTY.update({n: str(d) for d, n in enumerate(_DIGITS)})
_PRETTY.update({"numpad" + n: f"Numpad {d}" for d, n in enumerate(_DIGITS)})


# device names for labels (the UI passes translated ones)
DEVICES = {"remote": "remote", "keyboard": "keyboard", "appcommand": "media key",
           "code": "Key code {}", "long": " (long)"}


def pretty_name(name: str, names: dict | None = None) -> str:
    """Display name of a Kodi key name; *names*: translated names (UI language)."""
    if names and name in names:
        return names[name]
    if name in _PRETTY:
        return _PRETTY[name]
    if len(name) == 1 or (name[:1] == "f" and name[1:].isdigit()):
        return name.upper()           # a, f12
    return name.replace("_", " ").capitalize()


@dataclass(frozen=True)
class Key:
    device: str = ""                  # "" = known only by its button code
    name: str = ""
    mods: tuple = ()                  # sorted, from MODIFIERS
    code: int = 0                     # Kodi button code (0 = not seen)

    @property
    def identity(self) -> tuple:
        return (self.device, self.name, self.mods) if self.name else ("code", self.code)

    def same_key(self, other: "Key") -> bool:
        return self.identity == other.identity

    @property
    def is_navigation(self) -> bool:
        return bool(self.name) and not self.mods and self.name in NAVIGATION.get(self.device, ())

    # "learn" message of the capture keymap: NotifyAll(<addon>,learn:remote:red).
    # No commas: Kodi splits builtin parameters at commas -> modifiers joined by "+".
    def learn_message(self) -> str:
        if not self.name:
            return f"learncode:{self.code}"
        return f"learn:{self.device}:{'+'.join(self.mods + (self.name,))}"

    @classmethod
    def from_learn(cls, message: str) -> "Key | None":
        if message.startswith("learncode:"):
            code = message[len("learncode:"):]
            return cls(code=int(code)) if code.isdigit() and int(code) > 0 else None
        parts = message.split(":", 2)
        if len(parts) != 3 or parts[0] != "learn" or not parts[1] or not parts[2]:
            return None
        *mods, name = parts[2].split("+")
        if not name:
            return None
        return cls(parts[1], name, tuple(sorted(m for m in mods if m)))

    def keymap_entry(self, action: str) -> tuple[str, str]:
        """(device section, XML element) mapping this key to *action* (a builtin)."""
        if not self.name:
            return "keyboard", f'<key id="{self.code}">{action}</key>'
        mod = f' mod="{",".join(self.mods)}"' if self.mods else ""
        return self.device, f"<{self.name}{mod}>{action}</{self.name}>"

    def short_label(self, devices: dict | None = None) -> str:
        """e.g. "Red", "Ctrl+Shift+P", "Key code 61595"."""
        devices = devices or DEVICES
        if not self.name:
            return devices["code"].format(self.code)
        mod_names = devices.get("mods") or {}
        mods = "".join(mod_names.get(m, m.capitalize()) + "+" for m in self.mods if m != "longpress")
        text = mods + pretty_name(self.name, devices.get("names"))
        return text + (devices["long"] if "longpress" in self.mods else "")

    def label(self, devices: dict | None = None) -> str:
        """e.g. "Red (remote)", "Ctrl+Shift+P (keyboard)", "Key code 61595"."""
        devices = devices or DEVICES
        text = self.short_label(devices)
        return f"{text} ({devices.get(self.device, self.device)})" if self.name else text

    def to_dict(self) -> dict:
        return {"device": self.device, "name": self.name, "mods": list(self.mods), "code": self.code}

    @classmethod
    def from_dict(cls, d: dict) -> "Key":
        return cls(str(d.get("device", "")), str(d.get("name", "")),
                   tuple(sorted(str(m) for m in d.get("mods", ()))), int(d.get("code", 0)))


class KeyBindings:
    """Own keys of the editor actions: one key per action, a key used once."""

    def __init__(self, keys: dict | None = None):
        self.keys = dict(keys or {})          # action -> Key

    def get(self, action: str) -> "Key | None":
        return self.keys.get(action)

    def action_for(self, key: Key) -> "str | None":
        for action, k in self.keys.items():
            if k.same_key(key):
                return action
        return None

    def assign(self, action: str, key: Key) -> None:
        """Give *action* the key; another action that had it loses it."""
        if action not in COMMAND:
            raise ValueError(action)
        for other in [a for a, k in self.keys.items() if k.same_key(key)]:
            del self.keys[other]
        self.keys[action] = key

    def remove(self, action: str) -> None:
        self.keys.pop(action, None)

    def clear(self) -> None:
        self.keys.clear()

    def entries(self) -> list:
        """[(Key, editor command)] in action order (for the editor's keymap)."""
        return [(self.keys[a], COMMAND[a]) for a in ACTION_IDS if a in self.keys]

    def to_json(self) -> str:
        return json.dumps({"version": 1, "keys": {a: k.to_dict() for a, k in self.keys.items()}},
                          indent=1, sort_keys=True)

    @classmethod
    def from_json(cls, text: str) -> "KeyBindings":
        data = json.loads(text)
        keys = {}
        for action, d in (data.get("keys") or {}).items():
            if action in COMMAND:
                key = Key.from_dict(d)
                if (key.name or key.code) and not key.is_navigation:
                    keys[action] = key
        return cls(keys)

    @classmethod
    def load(cls, path: str) -> "KeyBindings":
        """Missing or broken file -> no own keys (the editor must always open)."""
        try:
            return cls.from_json(fsutil.read_text(path))
        except (OSError, ValueError, TypeError, AttributeError):
            return cls()

    def save(self, path: str) -> None:
        fsutil.makedirs(os.path.dirname(path))
        fsutil.write_text(path, self.to_json(), atomic=True)
