"""The editor's "Key mapping" window: every action with its keys.

The description of the focused row is shown next to the list (the skin reads
the row's "info" property), so moving through the list explains each key
without extra presses. "Change keys..." opens the Assign keys list right here
(not Kodi's add-on settings: that would start a second copy of the add-on
next to the editor, with two temporary keymaps fighting over the same keys,
and changed keys would only work after reopening the editor).
"""

from __future__ import annotations

import xbmcgui

from tvcutter.keys import KeyBindings

from . import layout as L
from .common import tr
from .keys_dialog import mapping_rows
from .uicache import UiCache

ACTION_PREVIOUS_MENU, ACTION_NAV_BACK = 10, 92


class KeyMappingDialog(xbmcgui.WindowXMLDialog):
    """Set ``bindings``, ``remote_layout`` and ``on_change`` (returns the new
    bindings after the Assign keys list), then ``doModal()``."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.bindings = KeyBindings()
        self.remote_layout = True
        self.on_change = None
        self.ui = UiCache(self)

    def onInit(self):
        self.ui.reset()
        self.ui.label(L.MAPPING_HEADING, tr(32220))
        self.ui.label(L.MAPPING_CHANGE, tr(32221))
        self.ui.label(L.MAPPING_CLOSE, tr(32222))
        self.fill()
        self.setFocusId(L.MAPPING_LIST)

    def fill(self):
        ctl = self.ui.control(L.MAPPING_LIST)
        pos = ctl.getSelectedPosition()
        items = []
        for name, keys, info in mapping_rows(self.bindings, self.remote_layout):
            item = xbmcgui.ListItem(name, keys)
            item.setProperty("info", info)
            items.append(item)
        ctl.reset()
        ctl.addItems(items)
        if pos > 0:
            ctl.selectItem(pos)

    def onClick(self, control_id):
        if control_id == L.MAPPING_CHANGE and self.on_change is not None:
            self.bindings = self.on_change()
            self.fill()
        elif control_id == L.MAPPING_CLOSE:
            self.close()

    def onAction(self, action):
        if action.getId() in (ACTION_PREVIOUS_MENU, ACTION_NAV_BACK):
            self.close()
