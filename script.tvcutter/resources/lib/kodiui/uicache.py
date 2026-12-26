"""Cheap control updates for the editor window.

Every call into a Kodi control (including ``getControl``) waits for Kodi's GUI
lock, which the render thread holds while it draws. Measured in the editor: a
key press that refreshed ~70 controls took up to 0.5 s, a frame strip up to
0.7 s, while ffmpeg needed 0.06 s for the frames. So controls are looked up
once, and a setter only calls Kodi when the value actually changes.

Usable from several threads (key handling, frame worker, background tick).
Kodi's ``Window.getControl`` itself is not: it searches the window's list of
control wrappers without a lock and appends a new wrapper on the first lookup -
two threads looking up controls at once crashed Kodi (segfault in
``Window::GetControlById``, Kodi 21.3, editor with four threads). So lookups
are serialised here; ``getControl`` must not be called directly.
"""

from __future__ import annotations

import threading


class UiCache:
    def __init__(self, window):
        self.window = window
        self._controls = {}
        self._state = {}
        self._lock = threading.Lock()
        self._lookup = threading.Lock()   # one Window.getControl at a time (see above)

    def reset(self):
        """Forget everything: Kodi reloads the skin (fresh controls) on every window init."""
        with self._lookup, self._lock:
            self._controls.clear()
            self._state.clear()

    def control(self, cid: int):
        ctl = self._controls.get(cid)
        if ctl is None:
            with self._lookup:
                ctl = self._controls.get(cid)
                if ctl is None:
                    ctl = self._controls[cid] = self.window.getControl(cid)
        return ctl

    def _changed(self, cid: int, what: str, value) -> bool:
        key = (cid, what)
        with self._lock:
            if key in self._state and self._state[key] == value:
                return False
            self._state[key] = value
            return True

    def get(self, cid: int, what: str, default=None):
        return self._state.get((cid, what), default)

    def label(self, cid: int, text: str):
        if self._changed(cid, "label", text):
            self.control(cid).setLabel(text)

    def image(self, cid: int, path: str):
        if self._changed(cid, "image", path):
            self.control(cid).setImage(path, False)

    def visible(self, cid: int, visible: bool):
        if self._changed(cid, "visible", bool(visible)):
            self.control(cid).setVisible(bool(visible))

    def position(self, cid: int, x: int, y: int):
        if self._changed(cid, "position", (x, y)):
            self.control(cid).setPosition(x, y)

    def width(self, cid: int, w: int):
        if self._changed(cid, "width", w):
            self.control(cid).setWidth(w)
