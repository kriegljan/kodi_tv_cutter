"""Own keys (settings > Assign keys): key identity, bindings, keymaps, capture dialog, list."""

import os
import sys
import tempfile
import threading
import time
import unittest
import xml.etree.ElementTree as ET

import helpers

STUBS = os.path.join(os.path.dirname(__file__), "kodistubs")
if STUBS not in sys.path:
    sys.path.insert(0, STUBS)

import xbmc  # noqa: E402  (stub)
import xbmcgui  # noqa: E402  (stub)
import xbmcvfs  # noqa: E402  (stub)

from tvcutter.keys import ACTIONS, ACTION_IDS, Key, KeyBindings  # noqa: E402
from kodiui import keymap  # noqa: E402
from kodiui import keys_dialog as KD  # noqa: E402
from kodiui import layout as L  # noqa: E402

RED = Key("remote", "red")
F12 = Key(code=61595)


class KeyTest(unittest.TestCase):
    def test_learn_message_round_trip(self):
        for key in (RED, Key("keyboard", "p", ("ctrl", "shift")), Key("remote", "play", ("longpress",)), F12):
            self.assertTrue(Key.from_learn(key.learn_message()).same_key(key))
        self.assertNotIn(",", Key("keyboard", "p", ("ctrl", "shift")).learn_message())  # builtin params

    def test_bad_learn_messages(self):
        for msg in ("learn", "learn:remote", "learn::red", "learn:remote:", "key5", "learncode:x", "learncode:0"):
            self.assertIsNone(Key.from_learn(msg), msg)

    def test_identity_ignores_the_code_of_named_keys(self):
        self.assertTrue(Key("remote", "red", (), 251).same_key(RED))
        self.assertFalse(Key("keyboard", "red").same_key(RED))
        self.assertTrue(Key(code=61595).same_key(F12))
        self.assertFalse(Key(code=61594).same_key(F12))

    def test_labels(self):
        self.assertEqual(RED.label(), "Red (remote)")
        self.assertEqual(Key("remote", "skipplus").short_label(), "Skip +")
        self.assertEqual(Key("keyboard", "p", ("ctrl", "shift")).label(), "Ctrl+Shift+P (keyboard)")
        self.assertEqual(Key("keyboard", "f12").short_label(), "F12")
        self.assertEqual(F12.label(), "Key code 61595")
        self.assertEqual(Key("remote", "five").short_label(), "5")

    def test_navigation(self):
        for key in (Key("remote", "left"), Key("remote", "select"), Key("remote", "back"),
                    Key("keyboard", "escape"), Key("keyboard", "return")):
            self.assertTrue(key.is_navigation, key)
        for key in (RED, Key("keyboard", "left", ("ctrl",)), F12):
            self.assertFalse(key.is_navigation, key)

    def test_keymap_entries(self):
        self.assertEqual(RED.keymap_entry("X"), ("remote", "<red>X</red>"))
        self.assertEqual(Key("keyboard", "p", ("ctrl", "shift")).keymap_entry("X"),
                         ("keyboard", '<p mod="ctrl,shift">X</p>'))
        self.assertEqual(F12.keymap_entry("X"), ("keyboard", '<key id="61595">X</key>'))


class BindingsTest(unittest.TestCase):
    def test_a_key_belongs_to_one_action(self):
        b = KeyBindings()
        b.assign("undo", RED)
        b.assign("nextmark", Key("remote", "red", (), 251))
        self.assertIsNone(b.get("undo"))
        self.assertEqual(b.action_for(RED), "nextmark")
        b.remove("nextmark")
        self.assertEqual(b.keys, {})
        with self.assertRaises(ValueError):
            b.assign("no-such-action", RED)

    def test_entries_in_action_order_with_commands(self):
        b = KeyBindings()
        b.assign("leave", F12)
        b.assign("undo", RED)
        self.assertEqual(b.entries(), [(RED, "key2"), (F12, "stop")])

    def test_json_round_trip_and_bad_files(self):
        b = KeyBindings()
        b.assign("undo", Key("remote", "red", (), 251))
        b.assign("leave", Key("keyboard", "q", ("ctrl",)))
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "sub", "keys.json")
            b.save(path)
            loaded = KeyBindings.load(path)
            self.assertEqual(loaded.keys, b.keys)
            for bad in ("", "{", "[]", '{"keys": 5}', '{"keys": {"undo": "x"}}'):
                with open(path, "w") as f:
                    f.write(bad)
                self.assertEqual(KeyBindings.load(path).keys, {}, bad)
            self.assertEqual(KeyBindings.load(os.path.join(tmp, "missing.json")).keys, {})

    def test_own_key_of_the_removed_preview_is_dropped(self):
        text = ('{"keys": {"preview": {"device": "remote", "name": "blue"}, '
                '"undo": {"device": "remote", "name": "red"}}}')
        self.assertEqual(KeyBindings.from_json(text).keys, {"undo": RED})

    def test_load_drops_unknown_actions_and_navigation_keys(self):
        text = ('{"keys": {"undo": {"device": "remote", "name": "left"}, "bogus": {"device": "remote", '
                '"name": "red"}, "mark": {"device": "remote", "name": "green"}}}')
        self.assertEqual(KeyBindings.from_json(text).keys, {"mark": Key("remote", "green")})


class EditorKeymapTest(unittest.TestCase):
    def test_own_key_replaces_the_builtin_entry(self):
        text = keymap.content("script.tvcutter", digits=True,
                              custom=[(Key("remote", "skipplus"), "key2"), (RED, "key5"), (F12, "key0")])
        ET.fromstring(text)
        self.assertNotIn("<skipplus>NotifyAll(script.tvcutter,next)</skipplus>", text)
        self.assertIn("<skipplus>NotifyAll(script.tvcutter,key2)</skipplus>", text)
        self.assertIn("<red>NotifyAll(script.tvcutter,key5)</red>", text)
        self.assertIn('<key id="61595">NotifyAll(script.tvcutter,key0)</key>', text)
        self.assertIn("<skipminus>NotifyAll(script.tvcutter,prev)</skipminus>", text)   # others stay
        self.assertEqual(text.count("<skipplus>"), 1)

    def test_own_digit_key_without_digit_blocking(self):
        text = keymap.content("script.tvcutter", digits=False, custom=[(Key("remote", "one"), "key2")])
        self.assertIn("<one>NotifyAll(script.tvcutter,key2)</one>", text)
        self.assertNotIn("key9", text)

    def test_modifier_keys_match_whatever_order(self):
        text = keymap.content("script.tvcutter", custom=[(Key("keyboard", "p", ("ctrl", "shift")), "key2")])
        self.assertIn('<p mod="ctrl,shift">NotifyAll(script.tvcutter,key2)</p>', text)
        self.assertNotIn('<p mod="ctrl,shift">NotifyAll(script.tvcutter,pause)</p>', text)
        self.assertIn('<p mod="ctrl">NotifyAll(script.tvcutter,pause)</p>', text)


class CaptureKeymapTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dirs = [os.path.join(self.tmp.name, "system"), os.path.join(self.tmp.name, "profile")]
        for d in self.dirs:
            os.makedirs(d)
        with open(os.path.join(self.dirs[0], "remote.xml"), "w") as f:
            f.write("<keymap><global><remote><red>ActivateWindow(TVChannels)</red><left>Left</left>"
                    "<select mod='longpress'>ContextMenu</select></remote>"
                    "<keyboard><h mod='Ctrl, Alt'>Home</h><key id='0xF0A0'>X</key><Escape>Back</Escape></keyboard>"
                    "<gamepad><a>Select</a></gamepad></global>"
                    "<Home><remote><blue>X</blue></remote></Home></keymap>")
        with open(os.path.join(self.dirs[1], "broken.xml"), "w") as f:
            f.write("<keymap><global>")
        with open(os.path.join(self.dirs[1], "script.tvcutter.editor.xml"), "w") as f:
            f.write("<keymap><global><remote><yellow>X</yellow></remote></global></keymap>")

    def tearDown(self):
        self.tmp.cleanup()

    def test_global_keys_of_all_keymaps(self):
        keys = keymap.global_keys(self.dirs)
        self.assertIn(Key("remote", "red"), keys)
        self.assertIn(Key("keyboard", "h", ("alt", "ctrl")), keys)
        self.assertIn(Key(code=0xF0A0), keys)
        self.assertIn(Key("keyboard", "escape"), keys)
        self.assertNotIn(Key("remote", "blue"), keys)       # window section: not global
        self.assertNotIn(Key("remote", "yellow"), keys)     # TV Cutter's own keymap
        self.assertFalse(any(k.device == "gamepad" for k in keys))

    def test_capture_keys_leave_navigation_alone(self):
        keys = keymap.capture_keys(self.dirs)
        self.assertEqual(len(keys), len({k.identity for k in keys}))
        for k in (Key("remote", "red"), Key("remote", "play"), Key("remote", "star"), Key("keyboard", "f12"),
                  Key("keyboard", "p", ("ctrl",)), Key("keyboard", "left", ("ctrl",)), Key(code=0xF0A0),
                  Key("keyboard", "h", ("alt", "ctrl"))):
            self.assertTrue(any(c.same_key(k) for c in keys), k)
        for k in (Key("remote", "left"), Key("remote", "select"), Key("remote", "back"),
                  Key("keyboard", "escape"), Key("remote", "select", ("longpress",))):
            self.assertFalse(any(c.same_key(k) for c in keys), k)

    def test_capture_content(self):
        text = keymap.capture_content("script.tvcutter", keymap.capture_keys(self.dirs))
        ET.fromstring(text)
        self.assertIn("<red>NotifyAll(script.tvcutter,learn:remote:red)</red>", text)
        self.assertIn('<h mod="alt,ctrl">NotifyAll(script.tvcutter,learn:keyboard:alt+ctrl+h)</h>', text)
        self.assertIn('<key id="61600">NotifyAll(script.tvcutter,learncode:61600)</key>', text)

    def test_install_and_remove_capture_keymap(self):
        old = xbmcvfs.SPECIAL_ROOT[0]
        xbmcvfs.SPECIAL_ROOT[0] = self.tmp.name
        try:
            keymap.install_capture("script.tvcutter")
            path = os.path.join(self.tmp.name, "profile", "keymaps", "script.tvcutter.capture.xml")
            self.assertTrue(os.path.exists(path))
            ET.parse(path)
            self.assertFalse(keymap.remove_if_stale())
            xbmcgui.Window(10000).setProperty(keymap.HEARTBEAT, "0")
            self.assertTrue(keymap.remove_if_stale())       # add-on gone -> removed
            self.assertFalse(os.path.exists(path))
            keymap.install_capture("script.tvcutter")
            keymap.remove_capture()
            self.assertFalse(os.path.exists(path))
        finally:
            xbmcvfs.SPECIAL_ROOT[0] = old


class MappingRowsTest(unittest.TestCase):
    def test_rows(self):
        rows = KD.mapping_rows(KeyBindings({"undo": RED, "next_cut": Key("keyboard", "p")}), True)
        self.assertEqual(len(rows), len(ACTION_IDS) + 2)              # + moving around, cut list
        by_name = {name: (keys, info) for name, keys, info in rows}
        self.assertEqual(by_name["Set mark"][0], "OK, 5")
        self.assertEqual(by_name["Undo"][0], "2  +  Red")
        self.assertIn("Own key: Red (remote)", by_name["Undo"][1])
        self.assertIn("Built in: 2", by_name["Undo"][1])
        self.assertEqual(by_name["Jump to the next scene cut"][0], "P")        # own key only
        self.assertEqual(by_name["Jump to the previous scene cut"][0], "-")
        self.assertIn("Own key: -", by_name["Set mark"][1])
        self.assertIn("Playing: jumps 120 s forward. Paused: goes 25 frames forward.",
                      by_name["Big step forward (120 s, paused 25 frames)"][1])
        self.assertEqual(by_name["Moving around"][0], "Arrows, OK, Back")
        self.assertIn("delete", by_name["Cut list"][1])
        for name, keys, info in rows:
            self.assertTrue(name and keys and info, name)

    def test_number_layout(self):
        rows = {name: keys for name, keys, _ in KD.mapping_rows(KeyBindings(), False)}
        self.assertEqual(rows["Set mark"], "5")
        self.assertEqual(rows["Small step back (10 s, paused 1 frame)"], "1")

    def test_every_action_has_a_description(self):
        for action in ACTION_IDS:
            self.assertTrue(KD.description(action), action)


class CaptureSkinTest(unittest.TestCase):
    def test_capture_dialog_has_all_controls(self):
        path = helpers.ROOT / "script.tvcutter/resources/skins/default/1080i/script-tvcutter-keycapture.xml"
        ids = {int(c.get("id")) for c in ET.parse(path).iter("control") if c.get("id")}
        self.assertEqual({L.CAPTURE_TITLE, L.CAPTURE_ACTION, L.CAPTURE_COUNTDOWN, L.CAPTURE_MESSAGE,
                          L.CAPTURE_HINT} - ids, set())
        focusable = [c for c in ET.parse(path).iter("control") if c.get("type") in ("button", "list")]
        self.assertEqual(focusable, [])          # every key goes to onAction


class BuiltinTest(unittest.TestCase):
    def test_builtin_actions(self):
        self.assertEqual(KD.builtin_action(Key("remote", "skipplus")), "fwd_large")
        self.assertEqual(KD.builtin_action(Key("remote", "play")), "playpause")
        self.assertEqual(KD.builtin_action(Key("keyboard", "numpadfive")), "mark")
        self.assertEqual(KD.builtin_action(Key("remote", "eight")), "playpause")
        self.assertEqual(KD.builtin_action(Key("remote", "stop")), "leave")
        self.assertIsNone(KD.builtin_action(Key("keyboard", "q")))       # only blocked
        self.assertIsNone(KD.builtin_action(RED))

    def test_builtin_text(self):
        self.assertEqual(KD.builtin_text("mark", True), "OK, 5")
        self.assertEqual(KD.builtin_text("mark", False), "5")
        self.assertEqual(KD.builtin_text("fwd_large", True), "Skip +, 9")
        self.assertEqual(KD.builtin_text("playpause", True), "Play, Pause, 8")
        self.assertEqual(KD.builtin_text("back_small", True), "Left, 1")
        self.assertEqual(KD.builtin_text("next_cut", True), "")       # own keys only
        self.assertEqual(KD.builtin_text("prev_cut", False), "")

    def test_cut_actions_go_into_the_keymap(self):
        from kodiui import keymap
        b = KeyBindings()
        b.assign("next_cut", Key("remote", "green"))
        b.assign("prev_cut", Key("remote", "red"))
        text = keymap.content("script.tvcutter", custom=b.entries())
        self.assertIn("<green>NotifyAll(script.tvcutter,nextcut)</green>", text)
        self.assertIn("<red>NotifyAll(script.tvcutter,prevcut)</red>", text)
        self.assertIn("nextcut", keymap.COMMANDS)

    def test_action_names_and_strings(self):
        for _, _, sid in ACTIONS:
            xbmc_addon_string = KD.tr(sid)          # raises if missing in strings.po
            self.assertTrue(xbmc_addon_string)
        self.assertEqual(KD.action_name("back_small"), "Small step back (10 s, paused 1 frame)")
        self.assertEqual(KD.action_name("fwd_large"), "Big step forward (120 s, paused 25 frames)")


def dialog():
    d = KD.CaptureDialog("script-tvcutter-keycapture.xml", str(helpers.ROOT / "script.tvcutter"))
    d.title = "Undo"
    d.onInit()
    return d


class CaptureDialogTest(unittest.TestCase):
    def test_key_through_the_capture_keymap(self):
        d = dialog()
        d.onAction(xbmcgui.Action(KD.ACTION_BUILT_IN_FUNCTION, 251))
        self.assertFalse(d.finished(time.monotonic()))           # waits for the name
        d.learned("learn:remote:red")
        self.assertTrue(d.finished(time.monotonic()))
        self.assertEqual(d.result(), Key("remote", "red", (), 251))

    def test_name_before_code(self):
        d = dialog()
        d.learned("learn:remote:green")
        self.assertFalse(d.finished(time.monotonic()))          # waits for the key press
        d.onAction(xbmcgui.Action(KD.ACTION_BUILT_IN_FUNCTION, 252))
        self.assertTrue(d.finished(time.monotonic()))
        self.assertEqual(d.result(), Key("remote", "green", (), 252))

    def test_name_without_a_key_press_is_stale(self):
        """Seen in Kodi: the previous capture's key name arrived again in the next dialog."""
        d = dialog()
        d.learned("learn:remote:red")
        self.assertFalse(d.finished(time.monotonic() + KD.PAIR_WAIT + 0.01))
        self.assertIsNone(d.key)                                  # dropped
        self.assertIsNone(d.result())
        d.onAction(xbmcgui.Action(KD.ACTION_BUILT_IN_FUNCTION, 252))   # the real key
        d.learned("learn:remote:green")
        self.assertTrue(d.finished(time.monotonic()))
        self.assertEqual(d.result(), Key("remote", "green", (), 252))

    def test_key_kodi_has_no_name_for(self):
        d = dialog()
        d.onAction(xbmcgui.Action(0, 61595))
        self.assertFalse(d.finished(time.monotonic()))
        self.assertTrue(d.finished(time.monotonic() + KD.CODE_ONLY_WAIT + 0.01))
        self.assertEqual(d.result(), F12)

    def test_name_lost_falls_back_to_the_code(self):
        d = dialog()
        d.onAction(xbmcgui.Action(KD.ACTION_BUILT_IN_FUNCTION, 251))
        self.assertFalse(d.finished(time.monotonic() + KD.CODE_ONLY_WAIT + 0.01))
        self.assertTrue(d.finished(time.monotonic() + KD.NAME_WAIT + 0.01))
        self.assertEqual(d.result(), Key(code=251))

    def test_back_cancels_and_navigation_is_refused(self):
        d = dialog()
        d.onAction(xbmcgui.Action(2, 0xF027))                      # right arrow
        self.assertIsNone(d.code)
        self.assertIn("another key", d.getControl(L.CAPTURE_MESSAGE).label)
        d.onAction(xbmcgui.Action(107, 0xE000))                    # mouse
        self.assertIsNone(d.code)
        d.onAction(xbmcgui.Action(KD.ACTION_NAV_BACK, 0xF008))
        self.assertTrue(d.finished(time.monotonic()))
        self.assertIsNone(d.result())

    def test_only_the_first_key_counts(self):
        d = dialog()
        d.onAction(xbmcgui.Action(0, 61595))
        d.onAction(xbmcgui.Action(0, 61594))
        d.onAction(xbmcgui.Action(KD.ACTION_NAV_BACK, 0xF008))
        self.assertEqual(d.result(), F12)


class _LiveMonitor:
    """Monitor whose waitForAbort really waits (the stub returns 'abort' at once)."""

    def __enter__(self):
        self.old = xbmc.Monitor.waitForAbort
        xbmc.Monitor.waitForAbort = lambda self, timeout=0: time.sleep(timeout) or False
        return self

    def __exit__(self, *exc):
        xbmc.Monitor.waitForAbort = self.old


class CaptureTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_root = xbmcvfs.SPECIAL_ROOT[0]
        xbmcvfs.SPECIAL_ROOT[0] = self.tmp.name
        self.capture_file = os.path.join(self.tmp.name, "profile", "keymaps", "script.tvcutter.capture.xml")
        self.editor_file = os.path.join(self.tmp.name, "profile", "keymaps", "script.tvcutter.editor.xml")
        self.old_modal = KD.CaptureDialog.doModal
        xbmcgui.NOTIFICATIONS.clear()

    def tearDown(self):
        KD.CaptureDialog.doModal = self.old_modal
        xbmcvfs.SPECIAL_ROOT[0] = self.old_root
        self.tmp.cleanup()

    def simulate(self, press):
        """doModal: blocks until the dialog is closed (like Kodi); *press(dialog)* plays the user."""
        test = self

        def do_modal(d):
            test.keymap_during = os.path.exists(test.capture_file)
            test.editor_keymap_during = os.path.exists(test.editor_file)
            d.onInit()
            for _ in range(200):
                if d.monitor is not None:
                    break
                time.sleep(0.01)
            press(d)
            for _ in range(500):
                if d.closed:
                    return
                time.sleep(0.01)
            test.fail("capture dialog not closed")
        KD.CaptureDialog.doModal = do_modal

    def test_capture_red(self):
        def press(d):
            d.onAction(xbmcgui.Action(KD.ACTION_BUILT_IN_FUNCTION, 251))
            d.monitor.onNotification("script.tvcutter", "Other.learn:remote:red", "")
            d.monitor.onNotification("other.addon", "Other.learn:remote:blue", "")
        self.simulate(press)
        with _LiveMonitor():
            key = KD.capture("Undo")
        self.assertEqual(key, Key("remote", "red", (), 251))
        self.assertTrue(self.keymap_during)
        self.assertFalse(os.path.exists(self.capture_file))        # removed afterwards

    def test_editor_keymap_is_out_while_capturing(self):
        """From the editor (Key mapping > Change keys): its keymap would win over the capture keymap."""
        keymap.install("script.tvcutter", custom=[(RED, "key2")])
        with open(self.editor_file, encoding="utf-8") as f:
            before = f.read()

        def press(d):
            d.onAction(xbmcgui.Action(KD.ACTION_BUILT_IN_FUNCTION, 252))
            d.monitor.onNotification("script.tvcutter", "Other.learn:remote:green", "")
        self.simulate(press)
        with _LiveMonitor():
            self.assertEqual(KD.capture("Undo"), Key("remote", "green", (), 252))
        self.assertTrue(self.keymap_during)
        self.assertFalse(self.editor_keymap_during)
        with open(self.editor_file, encoding="utf-8") as f:
            self.assertEqual(f.read(), before)                     # back, unchanged
        self.assertFalse(os.path.exists(self.capture_file))

    def test_nothing_pressed(self):
        self.simulate(lambda d: None)
        old = KD.CAPTURE_SECONDS
        KD.CAPTURE_SECONDS = 0.3
        try:
            with _LiveMonitor():
                self.assertIsNone(KD.capture("Undo"))
        finally:
            KD.CAPTURE_SECONDS = old
        self.assertIn(KD.tr(32165), xbmcgui.NOTIFICATIONS)
        self.assertFalse(os.path.exists(self.capture_file))

    def test_kodi_exits_while_waiting(self):
        self.simulate(lambda d: None)                             # stub monitor: abort at once
        self.assertIsNone(KD.capture("Undo"))
        self.assertFalse(os.path.exists(self.capture_file))


class AssignListTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_file, self.old_capture = KD.KEYS_FILE, KD.capture
        KD.KEYS_FILE = os.path.join(self.tmp.name, "keys.json")
        self.captured = []
        KD.capture = lambda title: self.captured.pop(0) if self.captured else None
        xbmcgui.SELECT_ANSWERS.clear()
        xbmcgui.SELECT_CALLS.clear()
        xbmcgui.YESNO_ANSWERS.clear()
        xbmcgui.NOTIFICATIONS.clear()

    def tearDown(self):
        KD.KEYS_FILE, KD.capture = self.old_file, self.old_capture
        xbmcgui.SELECT_ANSWERS.clear()
        xbmcgui.YESNO_ANSWERS.clear()
        self.tmp.cleanup()

    def bindings(self):
        return KeyBindings.load(KD.KEYS_FILE).keys

    def run_list(self, answers, keys=(), yesno=()):
        xbmcgui.SELECT_ANSWERS.extend(list(answers) + [-1])
        self.captured.extend(keys)
        xbmcgui.YESNO_ANSWERS.extend(yesno)
        KD.run()

    def test_assign_shows_and_saves(self):
        undo = ACTION_IDS.index("undo")
        self.run_list([undo, undo], keys=[RED])
        self.assertEqual(self.bindings(), {"undo": RED})
        heading, items = xbmcgui.SELECT_CALLS[-1]
        self.assertEqual(items[undo].label, "Undo:   Red (remote)")
        self.assertEqual(items[undo].label2, "Built in: 2")
        self.assertEqual(len(items), len(ACTION_IDS) + 1)

    def test_key_of_another_action_asks(self):
        KeyBindings({"undo": RED}).save(KD.KEYS_FILE)
        nextmark = ACTION_IDS.index("nextmark")
        self.run_list([nextmark], keys=[RED], yesno=[False])
        self.assertEqual(self.bindings(), {"undo": RED})
        self.run_list([nextmark], keys=[RED], yesno=[True])
        self.assertEqual(self.bindings(), {"nextmark": RED})

    def test_builtin_key_asks(self):
        undo = ACTION_IDS.index("undo")
        self.run_list([undo], keys=[Key("remote", "skipplus")], yesno=[False])
        self.assertEqual(self.bindings(), {})
        self.run_list([undo], keys=[Key("remote", "skipplus")], yesno=[True])
        self.assertEqual(self.bindings(), {"undo": Key("remote", "skipplus")})

    def test_builtin_key_of_the_same_action_is_not_stored(self):
        self.run_list([ACTION_IDS.index("playpause")], keys=[Key("remote", "play")])
        self.assertEqual(self.bindings(), {})
        self.assertTrue(any("already a key" in n for n in xbmcgui.NOTIFICATIONS))

    def test_replace_remove_and_reset(self):
        KeyBindings({"undo": RED, "mark": Key("remote", "green")}).save(KD.KEYS_FILE)
        undo = ACTION_IDS.index("undo")
        self.run_list([undo, 0], keys=[Key("remote", "yellow")])          # "press a new key"
        self.assertEqual(self.bindings()["undo"], Key("remote", "yellow"))
        self.run_list([undo, 1])                                           # "remove own key"
        self.assertNotIn("undo", self.bindings())
        self.run_list([len(ACTION_IDS)], yesno=[True])                    # remove all
        self.assertEqual(self.bindings(), {})

    def test_cancelled_capture_changes_nothing(self):
        self.run_list([ACTION_IDS.index("undo")], keys=[None])
        self.assertEqual(self.bindings(), {})


if __name__ == "__main__":
    unittest.main()
