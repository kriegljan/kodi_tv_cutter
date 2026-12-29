"""Smoke tests of the Kodi layer against fake xbmc* modules (tests/kodistubs).

They catch API misuse, typos and wiring errors without a running Kodi; real
behaviour (rendering, remote keys) still has to be checked in Kodi itself.
"""

import json
import os
import re
import runpy
import sys
import tempfile
import time
import unittest
from fractions import Fraction

import helpers

STUBS = os.path.join(os.path.dirname(__file__), "kodistubs")
if STUBS not in sys.path:
    sys.path.insert(0, STUBS)

import xbmc  # noqa: E402  (stub)
import xbmcaddon  # noqa: E402  (stub)
import xbmcgui  # noqa: E402  (stub)

ADDON_DIR = helpers.ROOT / "script.tvcutter"

from kodiui import layout as L  # noqa: E402
from kodiui.editor_window import EditorWindow, REMOTE_0, ACTION_PAUSE, ACTION_NAV_BACK  # noqa: E402
from tvcutter.probe import MediaInfo  # noqa: E402
from tvcutter.store import CutListStore  # noqa: E402
from tvcutter.cutlist import CutList  # noqa: E402
from tvcutter.cutdetect import CutFinder  # noqa: E402
from test_cutdetect import scene  # noqa: E402
import kodiui.naming_dialog as _nd  # noqa: E402

# no admin key in the tests (the dev add-on has a symlink to the owner's key file)
_nd.BUNDLED_KEY = os.path.join(tempfile.gettempdir(), "tvcutter-no-such-key")
_nd.KEPT_KEY = os.path.join(tempfile.gettempdir(), "tvcutter-no-such-kept-key")


class FakeFrames:
    """Frame cache stand-in: every frame is cached unless listed in *uncached*.
    decode() produces frames one by one (on_frame) and honours cancelled();
    *gate(frame)* lets a test hold production at a frame."""
    nice = 5

    def __init__(self):
        self.requests = []      # (first, count, finished)
        self.uncached = set()
        self.gate = None

    def path(self, frame):
        return f"/cache/f{frame:07d}.jpg"

    def has(self, frame):
        return frame not in self.uncached

    def missing(self, lo, hi):
        return [f for f in range(max(0, lo), hi + 1) if not self.has(f)]

    def decode(self, first, count, on_frame=None, cancelled=None, nice=None):
        for f in range(first, first + count):
            if self.gate:
                self.gate(f)
            if cancelled and cancelled():
                self.requests.append((first, count, False))
                return False
            self.uncached.discard(f)
            if on_frame:
                on_frame(f, self.path(f))
        self.requests.append((first, count, True))
        return True

    def ensure(self, frame, radius=5, last_frame=None):
        return [self.path(f) for f in range(frame - radius, frame + radius + 1)]


class FakeVideo:
    """Decoder stand-in for the scene cut detection: synthetic frames with scene
    changes at *cuts* (frame indices); counts the decoded frames."""

    def __init__(self, cuts):
        self.cuts = sorted(cuts)
        self.decoded = 0

    def decode(self, first, count, cancelled=None):
        out = []
        for f in range(first, first + count):
            if cancelled and cancelled():
                return None
            starts = [0] + [c for c in self.cuts if c <= f]
            out.append(scene(len(starts), f - starts[-1]))
        self.decoded += len(out)
        return out


class A(int):
    """Raw Kodi action id (plain ints passed to press() are remote digits)."""


PAUSE, BACK = A(ACTION_PAUSE), A(ACTION_NAV_BACK)


def press(win, *keys):
    for k in keys:
        aid = int(k) if isinstance(k, A) else REMOTE_0 + k
        win.onAction(xbmcgui.Action(aid))


class EditorWindowTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        import xbmcvfs
        self._special = xbmcvfs.SPECIAL_ROOT[0]
        xbmcvfs.SPECIAL_ROOT[0] = self.tmp.name           # the editor installs its keymap there
        self.rec = os.path.join(self.tmp.name, "Cinderella.ts")
        open(self.rec, "wb").close()
        xbmc.STATE.playing_file = None
        xbmc.STATE.paused = False
        xbmc.STATE.audio = False
        xbmc.STATE.modal = False
        xbmc.STATE.time = 100.0
        xbmc.STATE.reported_time = None
        xbmc.STATE.seeks.clear()
        xbmcgui.SELECT_ANSWERS.clear()
        xbmcgui.INPUT_ANSWERS.clear()
        xbmcgui.YESNO_ANSWER[0] = True
        xbmcgui.YESNO_ANSWERS.clear()
        self.store = CutListStore(os.path.join(self.tmp.name, "store"))
        self.win = self.make_window()
        self.at(100.0)
        self.wait_until(lambda: self.win.keys is not None, "key listener thread")

    def make_window(self):
        info = MediaInfo(path=self.rec, duration=3600.0, start_time=0.1, fps=Fraction(25),
                         width=720, height=576, video_codec="mpeg2video", video_start_time=0.152)
        win = EditorWindow.create(str(ADDON_DIR), self.rec, "Cinderella", info, CutList(),
                                  self.store, {"ffmpeg": "ffmpeg", "ffprobe": "ffprobe"},
                                  os.path.join(self.tmp.name, "frames"))
        win.frames = FakeFrames()
        win.keyframes.add([0.0])
        win.doModal()
        return win

    def tearDown(self):
        import xbmcvfs
        self.win.close()
        xbmcvfs.SPECIAL_ROOT[0] = self._special
        self.tmp.cleanup()

    def at(self, t):
        """Place the player at *t* as if playback got there legitimately."""
        xbmc.STATE.time = t
        self.win.position.reset()

    def wait_for_strip(self, frame):
        for _ in range(100):
            if self.win.getControl(L.BIG_IMAGE).image.endswith(f"f{frame:07d}.jpg"):
                return
            time.sleep(0.01)
        self.fail(f"frame {frame} not shown")

    def boxes(self):
        return [self.win.getControl(L.THUMB_CUT_BASE + i).visible for i in range(L.STRIP_COUNT)]

    def wait_until(self, cond, what):
        for _ in range(300):
            if cond():
                return
            time.sleep(0.01)
        self.fail(what)

    def image(self, cid):
        return self.win.getControl(cid).image

    # ------------------------------------------------ key layout "remote" (default)
    def test_remote_layout_focus_on_video(self):
        self.assertEqual(self.win.getFocusId(), L.EDIT_FOCUS)
        self.assertEqual(self.win.getControl(L.BUTTON_KEYS).label, "Key mapping")
        self.assertEqual(self.win.getControl(L.CUT_LIST_LABEL).label, "Cut list")

    def test_arrows_on_video_while_playing_skip_small(self):
        press(self.win, A(2))                    # right
        self.assertEqual(xbmc.STATE.seeks[-1], 110.0)
        self.at(110.0)
        press(self.win, A(1))                    # left
        self.assertEqual(xbmc.STATE.seeks[-1], 100.0)

    def test_arrows_on_video_while_paused_step_frames(self):
        self.win.onClick(L.BUTTON_PLAY)          # pause at frame 2500
        press(self.win, A(2), A(2), A(1))
        self.assertEqual(self.win.editor.frame, 2501)
        self.wait_for_strip(2501)

    def test_arrow_that_moves_focus_onto_video_does_not_step(self):
        self.win.onClick(L.BUTTON_PLAY)          # pause at 2500
        self.win.setFocusId(L.BUTTON_CUT)        # (Kodi: "down" moved the focus)
        press(self.win, A(4))                    # down
        self.win.setFocusId(L.EDIT_FOCUS)        # (Kodi: "left" on Cut moved the focus to the video)
        press(self.win, A(1))                    # ... and then hands "left" to the add-on
        self.assertEqual(self.win.editor.frame, 2500)
        press(self.win, A(1))                    # now on the video: steps
        self.assertEqual(self.win.editor.frame, 2499)

    def test_arrows_on_buttons_navigate_only(self):
        self.win.setFocusId(L.BUTTON_CUT)
        self.win.onClick(L.BUTTON_PLAY)          # pause
        frame, seeks = self.win.editor.frame, list(xbmc.STATE.seeks)
        press(self.win, A(1), A(2))
        self.assertEqual(self.win.editor.frame, frame)
        self.assertEqual(xbmc.STATE.seeks, seeks)

    def test_ok_on_video_marks(self):
        self.win.onClick(L.BUTTON_PLAY)          # pause at 100 s = frame 2500
        self.win.onClick(L.EDIT_FOCUS)           # OK = 5
        self.assertAlmostEqual(self.win.editor.cutlist.pending_start, 2501 / 25)

    def test_back_from_panel_returns_to_video_then_leaves(self):
        self.win.setFocusId(L.BUTTON_ABORT)
        press(self.win, BACK)
        self.assertFalse(self.win.closed)
        self.assertEqual(self.win.getFocusId(), L.EDIT_FOCUS)
        xbmcgui.YESNO_ANSWER[0] = True
        press(self.win, BACK)
        self.assertTrue(self.win.closed)

    def test_number_layout_keeps_old_behaviour(self):
        self.win.close()
        xbmcaddon.SETTINGS["key_layout"] = 1
        try:
            self.win = self.make_window()
        finally:
            xbmcaddon.SETTINGS["key_layout"] = 0
        self.assertEqual(self.win.getFocusId(), L.BUTTON_PLAY)
        press(self.win, A(2))                    # right on the buttons: navigation only
        self.assertEqual(xbmc.STATE.seeks, [])
        xbmcgui.YESNO_ANSWER[0] = True
        press(self.win, BACK)                    # back leaves at once
        self.assertTrue(self.win.closed)

    # ------------------------------------------------ responsiveness
    def test_paused_keys_do_not_wait_for_kodi(self):
        self.win.onClick(L.BUTTON_PLAY)
        xbmc.STATE.audio = True                  # Kodi reports no video (seeking) ...
        t0 = time.monotonic()
        press(self.win, 3, 3)
        self.assertLess(time.monotonic() - t0, 0.5)
        self.assertEqual(self.win.editor.frame, 2502)
        xbmc.STATE.audio = False

    def test_kodi_follows_paused_steps_lazily(self):
        self.win.onClick(L.BUTTON_PLAY)
        seeks = len(xbmc.STATE.seeks)
        press(self.win, 3, 3, 3)
        self.win._tick()
        self.assertEqual(len(xbmc.STATE.seeks), seeks)          # still stepping: no Kodi seek
        time.sleep(0.3)
        self.win._tick()
        self.assertEqual(len(xbmc.STATE.seeks), seeks + 1)      # once, to the final frame
        self.assertAlmostEqual(xbmc.STATE.seeks[-1], 2503 / 25)
        self.assertFalse(self.win.position.pending)              # not tracked: pause correction stays on
        self.win.onClick(L.BUTTON_PLAY)                         # resume: exact seek at once
        self.assertAlmostEqual(xbmc.STATE.seeks[-1], 2503 / 25)

    def test_frame_steps_do_not_save(self):
        saves = []
        orig = self.store.save
        self.store.save = lambda *a: saves.append(a) or orig(*a)
        self.win.onClick(L.BUTTON_PLAY)
        n = len(saves)
        press(self.win, 3, 3, 1)
        self.assertEqual(len(saves), n)
        press(self.win, 5)
        self.assertEqual(len(saves), n + 1)

    def test_strip_fills_piece_by_piece(self):
        import threading
        frames = self.win.frames
        frames.uncached = set(range(2400, 2600))
        hold = threading.Event()
        frames.gate = lambda f: hold.wait(5) if f == 2500 else None
        self.win.onClick(L.BUTTON_PLAY)          # pause at 2500: strip 2495..2505
        self.wait_until(lambda: self.image(L.THUMB_BASE + 4).endswith("f0002499.jpg"), "first frames")
        self.assertEqual(self.image(L.THUMB_BASE + 5), "")       # current frame not decoded yet
        self.assertEqual(self.image(L.BIG_IMAGE), "")            # Kodi's picture shows through
        self.assertEqual(self.win.getControl(L.STATUS_LABEL).label, "Decoding frames...")
        self.assertEqual(self.win.getControl(L.THUMB_LABEL_BASE + 5).label, "01:40.00")
        hold.set()
        self.wait_for_strip(2500)
        self.wait_until(lambda: self.image(L.THUMB_BASE + 10).endswith("f0002505.jpg"), "last frame")
        self.assertEqual(self.win.getControl(L.STATUS_LABEL).label, "")

    def test_moving_away_cancels_decoding(self):
        import threading
        frames = self.win.frames
        frames.uncached = set(range(2000, 3000))
        hold = threading.Event()
        frames.gate = lambda f: hold.wait(5) if f == 2498 else None
        self.win.onClick(L.BUTTON_PLAY)          # strip 2495..2505 starts decoding, held at 2498
        self.wait_until(lambda: self.image(L.THUMB_BASE + 2).endswith("f0002497.jpg"), "decoding started")
        press(self.win, 9, 9)                    # +50 frames: the new strip needs none of these
        frames.gate = None
        hold.set()
        self.wait_for_strip(2550)
        self.assertIn((2495, 11, False), frames.requests)           # old job cancelled
        self.assertIn((2545, 11, True), frames.requests)            # new strip decoded

    def test_prefetch_in_stepping_direction(self):
        frames = self.win.frames
        frames.uncached = set(range(2000, 3000))
        self.win.onClick(L.BUTTON_PLAY)
        self.wait_until(lambda: any(r[0] > 2505 for r in frames.requests), "prefetch after the strip")
        press(self.win, 3)                       # stepping forward
        self.wait_until(lambda: frames.has(2560), "prefetch ahead")

    def test_plays_windowed(self):
        self.assertTrue(xbmc.STATE.windowed)
        self.assertEqual(xbmc.STATE.playing_file, self.rec)
        self.assertEqual(self.win.getControl(L.BUTTON_CUT).label, "Cut")
        self.assertEqual(self.win.getControl(L.TITLE_LABEL).label, "Cinderella")
        self.assertFalse(self.win.getControl(L.BIG_IMAGE).visible)

    def test_skip_while_playing(self):
        press(self.win, 9)
        self.assertEqual(xbmc.STATE.seeks[-1], 220.0)

    def test_pause_after_quick_skip_uses_seek_target(self):
        """Regression: Kodi still reports the old time right after a seek."""
        xbmc.STATE.reported_time = 20.0          # stale
        self.at(20.0)
        press(self.win, 9, 9)                    # 20 -> 140 -> 260 (Kodi still says 20)
        self.win.onClick(L.BUTTON_PLAY)          # pause
        self.assertTrue(self.win.editor.paused)
        self.assertAlmostEqual(self.win.editor.frame / 25, 260.0, delta=1.0)

    def test_pause_button_and_frame_steps_and_mark(self):
        self.at(130.2)                  # frame 3255 = 02:10.05
        self.win.onClick(L.BUTTON_PLAY)
        self.assertTrue(xbmc.STATE.paused)
        self.assertEqual(self.win.getControl(L.BUTTON_PLAY).label, "Play")
        self.wait_for_strip(3255)
        press(self.win, 3, 3, 1)
        self.wait_for_strip(3256)
        self.assertEqual(self.win.getControl(L.THUMB_LABEL_BASE + 5).label, "02:10.06")
        press(self.win, 5)                       # last kept frame = 3256
        self.assertIn("02:10.06", self.win.getControl(L.STATUS_LABEL).label)
        self.assertEqual(self.win.getControl(L.CUT_LIST).items[-1].label, "1.  00:02:10.06  >>  ...")
        self.wait_for_strip(3256)
        self.assertEqual(self.boxes(), [False] * 11)   # open cut: no red boxes yet
        press(self.win, 9, 9)
        press(self.win, 5)                       # last frame of the ad = 3306: cut at the bar after it
        cuts = self.store.load(self.rec).cuts
        self.assertEqual(len(cuts), 1)
        self.assertAlmostEqual(cuts[0].start, 3257 / 25)
        self.assertAlmostEqual(cuts[0].end, 3307 / 25)
        self.assertEqual(self.win.getControl(L.CUT_LIST).items[0].label, "1.  00:02:10.06  >>  00:02:12.07")
        self.assertIn("00:02:12.07", self.win.getControl(L.STATUS_LABEL).label)   # kept again from
        for _ in range(100):                     # strip shows frames 3301..3311: 3301..3306 boxed
            if self.boxes() == [True] * 6 + [False] * 5:
                break
            time.sleep(0.01)
        self.assertEqual(self.boxes(), [True] * 6 + [False] * 5)
        press(self.win, PAUSE)                   # resume at exact frame
        self.assertFalse(xbmc.STATE.paused)
        self.assertAlmostEqual(xbmc.STATE.seeks[-1], 3306 / 25)

    def test_cut_closes_open_cut_and_uses_suggestion(self):
        press(self.win, 5)                       # open cut at 100 s
        xbmcaddon.SETTINGS["output_subfolder"] = True
        try:
            xbmcgui.SELECT_ANSWERS.append(0)     # name: cleaned recording title "Cinderella"
            xbmcgui.YESNO_ANSWERS.append(True)   # "Save as ..." -> Cut
            self.win.onClick(L.BUTTON_CUT)
        finally:
            xbmcaddon.SETTINGS["output_subfolder"] = False
        self.assertEqual(self.win.result, "cut")
        self.assertTrue(self.win.closed)
        self.assertEqual(self.win.output_path, os.path.join(self.tmp.name, "Cinderella", "Cinderella.ts"))
        self.assertEqual(self.win.editor.cutlist.cuts[0].end, None)   # cut to the end
        self.assertIsNone(self.win.editor.cutlist.pending_start)

    def test_cut_manual_name_into_movie_folder(self):
        press(self.win, 5)
        self.at(200.0)
        press(self.win, 5)
        out_dir = os.path.join(self.tmp.name, "Filme")
        xbmcaddon.SETTINGS.update(output_folder=out_dir, output_subfolder=True)
        try:
            xbmcgui.SELECT_ANSWERS.append(1)     # [suggestion, Enter name...] (no TMDB key)
            xbmcgui.INPUT_ANSWERS.append("Cinderella Story (2004)")
            xbmcgui.YESNO_ANSWERS.append(True)
            self.win.onClick(L.BUTTON_CUT)
        finally:
            xbmcaddon.SETTINGS.update(output_folder="", output_subfolder=False)
        self.assertEqual(self.win.output_path, os.path.join(out_dir, "Cinderella Story (2004)",
                                                            "Cinderella Story (2004).ts"))

    def test_cut_into_network_folder(self):
        """Output folder on a share (smb://, only Kodi's VFS reaches it): the existence
        check goes through the VFS, the confirmation shows no password."""
        import xbmcvfs
        press(self.win, 5)
        self.at(200.0)
        press(self.win, 5)
        xbmcvfs.REMOTE_ROOT[0] = os.path.join(self.tmp.name, "nas")
        os.makedirs(os.path.join(self.tmp.name, "nas", "nas", "share", "Filme", "Cinderella Story (2004)"))
        open(os.path.join(self.tmp.name, "nas", "nas", "share", "Filme", "Cinderella Story (2004)",
                          "Cinderella Story (2004).ts"), "wb").close()
        xbmcaddon.SETTINGS.update(output_folder="smb://tv:secret@nas/share/Filme/", output_subfolder=True)
        try:
            xbmcgui.SELECT_ANSWERS.append(1)
            xbmcgui.INPUT_ANSWERS.append("Cinderella Story (2004)")
            xbmcgui.YESNO_ANSWERS.append(True)
            self.win.onClick(L.BUTTON_CUT)
        finally:
            xbmcaddon.SETTINGS.update(output_folder="", output_subfolder=False)
            xbmcvfs.REMOTE_ROOT[0] = None
        self.assertEqual(self.win.output_path,
                         "smb://tv:secret@nas/share/Filme/Cinderella Story (2004)/Cinderella Story (2004).ts")
        confirm = xbmcgui.NOTIFICATIONS[-1]
        self.assertIn("smb://nas/share/Filme/Cinderella Story (2004)/", confirm)
        self.assertNotIn("secret", confirm)
        self.assertIn("already exists", confirm)                 # found through the VFS

    def test_cut_tmdb_search(self):
        press(self.win, 5)
        self.at(200.0)
        press(self.win, 5)
        import kodiui.naming_dialog as nd
        from tvcutter.naming import Movie
        orig = nd.tmdb_search
        nd.tmdb_search = lambda q, key, lang: [Movie(1, "Cinderella Story", "A Cinderella Story", "2004", "", "")]
        xbmcaddon.SETTINGS["tmdb_key"] = "k"
        try:
            xbmcgui.SELECT_ANSWERS.extend([1, 0])          # [suggestion, TMDB, manual] -> TMDB -> 1st movie
            xbmcgui.INPUT_ANSWERS.append("Cinderella Story")   # search text
            xbmcgui.YESNO_ANSWERS.append(True)
            self.win.onClick(L.BUTTON_CUT)
        finally:
            nd.tmdb_search = orig
            xbmcaddon.SETTINGS["tmdb_key"] = ""
        self.assertTrue(self.win.output_path.endswith("Cinderella Story (2004).ts"))

    def test_cut_tmdb_only_with_own_key(self):
        """TV Cutter ships no key: without one in the settings there is no TMDB entry;
        the key typed with the remote is used without stray spaces."""
        press(self.win, 5)
        self.at(200.0)
        press(self.win, 5)
        from tvcutter.naming import Movie
        keys = []
        orig = _nd.tmdb_search
        _nd.tmdb_search = lambda q, key, lang: keys.append(key) or [Movie(1, "Cinderella Story", "", "2004", "", "")]
        try:
            xbmcgui.SELECT_CALLS.clear()
            xbmcgui.SELECT_ANSWERS.append(-1)             # no key: just look at the choices, cancel
            self.win.onClick(L.BUTTON_CUT)
            self.assertEqual(len(xbmcgui.SELECT_CALLS[-1][1]), 2)      # [suggestion, Enter name...]
            xbmcaddon.SETTINGS["tmdb_key"] = " 0123456789abcdef 0123456789abcdef "
            xbmcgui.SELECT_ANSWERS.extend([1, 0])          # [suggestion, TMDB, manual] -> TMDB -> 1st movie
            xbmcgui.INPUT_ANSWERS.append("Cinderella Story")
            xbmcgui.YESNO_ANSWERS.append(True)
            self.win.onClick(L.BUTTON_CUT)
        finally:
            _nd.tmdb_search = orig
            xbmcaddon.SETTINGS["tmdb_key"] = ""
        self.assertEqual(keys, ["0123456789abcdef0123456789abcdef"])
        self.assertTrue(any("TMDB" in n for n in xbmcgui.NOTIFICATIONS))  # attribution
        self.assertTrue(os.path.isfile(_nd.TMDB_LOGO))
        self.assertTrue(self.win.output_path.endswith("Cinderella Story (2004).ts"))

    def test_cut_tmdb_with_admin_key(self):
        """Admin build: the bundled key file serves when the setting is empty."""
        press(self.win, 5)
        self.at(200.0)
        press(self.win, 5)
        from tvcutter.naming import Movie
        keys = []
        orig, orig_bundled, orig_kept = _nd.tmdb_search, _nd.BUNDLED_KEY, _nd.KEPT_KEY
        _nd.tmdb_search = lambda q, key, lang: keys.append(key) or [Movie(1, "Cinderella Story", "", "2004", "", "")]
        _nd.BUNDLED_KEY = os.path.join(self.tmp.name, "tmdb_token")
        _nd.KEPT_KEY = os.path.join(self.tmp.name, "addon_data", "tmdb_token")
        with open(_nd.BUNDLED_KEY, "w") as f:
            f.write("eyJadmin.x.y\n")
        try:
            xbmcgui.SELECT_ANSWERS.extend([1, 0])          # TMDB offered without a key in the settings
            xbmcgui.INPUT_ANSWERS.append("Cinderella Story")
            xbmcgui.YESNO_ANSWERS.append(True)
            self.win.onClick(L.BUTTON_CUT)
            kept = os.path.isfile(_nd.KEPT_KEY)
        finally:
            _nd.tmdb_search, _nd.BUNDLED_KEY, _nd.KEPT_KEY = orig, orig_bundled, orig_kept
        self.assertEqual(keys, ["eyJadmin.x.y"])
        self.assertTrue(kept)                              # survives an update from the repository
        self.assertTrue(self.win.output_path.endswith("Cinderella Story (2004).ts"))

    def test_cut_tmdb_wrong_key_or_offline(self):
        """401 = TMDB doesn't know the key (typo) -> says so; other errors -> network.
        Either way the name can still be chosen."""
        import io
        import urllib.error
        press(self.win, 5)
        self.at(200.0)
        press(self.win, 5)
        orig = _nd.tmdb_search
        rejected = urllib.error.HTTPError("https://api.themoviedb.org/3/search/movie", 401, "Unauthorized", {},
                                          io.BytesIO(b'{"status_code": 7}'))
        self.addCleanup(rejected.close)
        errors = [rejected, urllib.error.URLError("Name or service not known")]

        def failing(q, key, lang):
            raise errors.pop(0)
        _nd.tmdb_search = failing
        xbmcaddon.SETTINGS["tmdb_key"] = "wrong"
        try:
            xbmcgui.SELECT_ANSWERS.extend([1, 1, 2])       # TMDB (401), TMDB (offline), Enter name...
            xbmcgui.INPUT_ANSWERS.extend(["Cinderella Story", "Cinderella Story", "Cinderella Story (2004)"])
            xbmcgui.YESNO_ANSWERS.append(True)
            self.win.onClick(L.BUTTON_CUT)
        finally:
            _nd.tmdb_search = orig
            xbmcaddon.SETTINGS["tmdb_key"] = ""
        messages = [n for n in xbmcgui.NOTIFICATIONS if "TMDB" in n or "Movie Database" in n]
        self.assertTrue(any("did not accept the API key" in n for n in messages), messages)
        self.assertTrue(any("could not be reached - check the network" in n for n in messages), messages)
        self.assertTrue(self.win.output_path.endswith("Cinderella Story (2004).ts"))

    def test_cut_same_name_as_recording_refused(self):
        press(self.win, 5)
        xbmcgui.SELECT_ANSWERS.extend([0, -1])   # suggestion = "Cinderella" -> same file -> refused
        self.win.onClick(L.BUTTON_CUT)
        self.assertFalse(self.win.closed)
        self.assertIn("must differ", xbmcgui.NOTIFICATIONS[-1])

    def test_cut_change_then_cancel_stays(self):
        press(self.win, 5)
        self.at(200.0)
        press(self.win, 5)
        xbmcgui.SELECT_ANSWERS.extend([0, -1])   # suggestion, "Change", then cancel the menu
        xbmcgui.YESNO_ANSWERS.append(False)
        self.win.onClick(L.BUTTON_CUT)
        self.assertFalse(self.win.closed)

    def test_cut_refuses_original_name(self):
        press(self.win, 5)
        self.at(200.0)
        press(self.win, 5)
        xbmcgui.SELECT_ANSWERS.extend([1, 1])
        xbmcgui.INPUT_ANSWERS.extend(["Cinderella", "Cinderella new"])
        xbmcgui.YESNO_ANSWERS.append(True)
        self.win.onClick(L.BUTTON_CUT)
        self.assertTrue(self.win.output_path.endswith("Cinderella new.ts"))

    def test_digit_from_keymap_notification(self):
        self.win.keys.onNotification("script.tvcutter", "Other.key9", "")
        self.assertEqual(xbmc.STATE.seeks[-1], 220.0)

    def notify(self, command):
        self.win.keys.onNotification("script.tvcutter", f"Other.{command}", "")

    def test_player_keys_from_keymap(self):
        self.notify("pause")                         # play/pause/playpause key
        self.assertTrue(self.win.editor.paused)
        self.assertTrue(xbmc.STATE.paused)
        self.notify("pause")
        self.assertFalse(self.win.editor.paused)
        self.assertFalse(xbmc.STATE.paused)
        self.notify("next")                          # skip+ = "9" (big step)
        self.assertEqual(xbmc.STATE.seeks[-1], 220.0)
        self.notify("none")                          # e.g. "q" (queue): swallowed
        self.notify("other")                         # unknown: ignored
        self.assertFalse(self.win.closed)

    def test_own_keys_go_into_the_keymap_and_the_help(self):
        import kodiui.editor_window as EW
        from tvcutter.keys import Key, KeyBindings
        path = os.path.join(self.tmp.name, "keys.json")
        KeyBindings({"undo": Key("remote", "red"), "fwd_large": Key("remote", "skipminus")}).save(path)
        old = EW.KEYS_FILE
        EW.KEYS_FILE = path
        try:
            self.win.close()
            self.win = self.make_window()
        finally:
            EW.KEYS_FILE = old
        keymap_file = os.path.join(self.tmp.name, "profile", "keymaps", "script.tvcutter.editor.xml")
        with open(keymap_file, encoding="utf-8") as f:
            text = f.read()
        self.assertIn("<red>NotifyAll(script.tvcutter,key2)</red>", text)
        self.assertIn("<skipminus>NotifyAll(script.tvcutter,key9)</skipminus>", text)
        self.assertNotIn("<skipminus>NotifyAll(script.tvcutter,prev)</skipminus>", text)
        self.wait_until(lambda: self.win.keys is not None, "key listener thread")
        self.at(100.0)
        self.notify("key9")                       # what Skip- sends now: the big step forward
        self.assertEqual(xbmc.STATE.seeks[-1], 220.0)

    def test_info_line_without_frame_number(self):
        info = self.win.getControl(L.INFO_LABEL).label
        self.assertNotIn("frame", info)
        self.assertIn("PLAYING", info)
        self.assertEqual(self.win.getControl(L.STATE_LABEL).label, "frame 2500 PLAYING")   # devtools
        press(self.win, PAUSE)
        self.assertEqual(self.win.getControl(L.STATE_LABEL).label, "frame 2500 PAUSED")

    def open_key_mapping(self, during=None):
        """Press the Key mapping button; *during(dialog)* runs while it is open."""
        import kodiui.key_mapping as KM
        seen = {}

        def do_modal(dialog):
            dialog.onInit()
            seen["dialog"] = dialog
            seen["editor_keys_blocked"] = self.win._dialog_open
            if during:
                during(dialog)
        old = KM.KeyMappingDialog.doModal
        KM.KeyMappingDialog.doModal = do_modal
        try:
            self.win.onClick(L.BUTTON_KEYS)
        finally:
            KM.KeyMappingDialog.doModal = old
        return seen

    def test_key_mapping_window(self):
        seen = self.open_key_mapping(lambda d: self.notify("key9"))     # Skip+ while it is open
        rows = seen["dialog"].getControl(L.MAPPING_LIST).items
        self.assertTrue(seen["editor_keys_blocked"])
        self.assertFalse(self.win._dialog_open)
        self.assertEqual(xbmc.STATE.seeks, [])                       # the key did not reach the editor
        self.assertEqual((rows[0].label, rows[0].label2), ("Set mark", "OK, 5"))
        self.assertIn("red bar", rows[0].props["info"])
        self.assertIn("Built in: OK, 5", rows[0].props["info"])
        self.assertEqual(seen["dialog"].getControl(L.MAPPING_CHANGE).label, "Change keys...")

    def test_change_keys_from_the_key_mapping_window(self):
        import kodiui.editor_window as EW
        import kodiui.keys_dialog as KD
        from tvcutter.keys import Key, KeyBindings
        path = os.path.join(self.tmp.name, "keys.json")
        old_ew, old_run = EW.KEYS_FILE, KD.run
        EW.KEYS_FILE = path
        KD.run = lambda: KeyBindings({"undo": Key("remote", "yellow")}).save(path)   # the Assign keys list
        try:
            seen = self.open_key_mapping(lambda d: d.onClick(L.MAPPING_CHANGE))
        finally:
            EW.KEYS_FILE, KD.run = old_ew, old_run
        self.assertEqual(self.win.bindings.get("undo"), Key("remote", "yellow"))
        rows = seen["dialog"].getControl(L.MAPPING_LIST).items
        undo = next(r for r in rows if r.label == "Undo")
        self.assertEqual(undo.label2, "2  +  Yellow")                # list refreshed
        keymap_file = os.path.join(self.tmp.name, "profile", "keymaps", "script.tvcutter.editor.xml")
        with open(keymap_file, encoding="utf-8") as f:
            self.assertIn("<yellow>NotifyAll(script.tvcutter,key2)</yellow>", f.read())   # works at once

    def test_stop_key_asks_instead_of_stopping(self):
        xbmcgui.YESNO_ANSWER[0] = True
        self.notify("stop")
        self.assertTrue(self.win.closed)
        self.assertEqual(self.win.result, "abort")

    def test_pause_key_works_while_kodi_shows_its_spinner(self):
        xbmc.STATE.modal = True                      # busy dialog during a slow seek
        xbmc.STATE.busy = True
        try:
            self.notify("pause")
        finally:
            xbmc.STATE.busy = False
        self.assertTrue(self.win.editor.paused)
        self.assertTrue(xbmc.STATE.paused)

    def test_pause_key_while_player_reports_not_playing(self):
        """Like the on-screen button: no waiting for / depending on Kodi's state."""
        xbmc.STATE.audio = True                      # Kodi: odd state for a moment while seeking
        self.notify("pause")
        xbmc.STATE.audio = False
        self.assertTrue(self.win.editor.paused)
        self.assertTrue(xbmc.STATE.paused)

    def test_pause_key_equals_button(self):
        self.notify("pause")
        key_state = (self.win.editor.paused, xbmc.STATE.paused, self.win.editor.frame)
        self.notify("pause")
        self.win.onClick(L.BUTTON_PLAY)
        self.assertEqual((self.win.editor.paused, xbmc.STATE.paused, self.win.editor.frame), key_state)

    def test_keys_ignored_while_dialog_open(self):
        xbmc.STATE.modal = True                      # e.g. the naming dialog is in front
        self.notify("pause")
        self.notify("key9")
        self.assertFalse(self.win.editor.paused)
        self.assertFalse(xbmc.STATE.paused)
        self.assertEqual(xbmc.STATE.seeks, [])

    def test_foreign_playback_is_replaced(self):
        self.win._tick()                             # recording plays at 100 s
        plays = xbmc.STATE.plays
        xbmc.STATE.playing_file, xbmc.STATE.audio = "/music/song.mp3", True   # e.g. via a remote app
        self.win._tick()
        self.win._tick()
        self.assertEqual(xbmc.STATE.plays, plays)        # < 1 s: tolerated
        self.win._tick()
        self.assertEqual(xbmc.STATE.plays, plays + 1)
        self.assertEqual(xbmc.STATE.playing_file, self.rec)
        self.assertFalse(xbmc.STATE.audio)
        self.assertTrue(self.win.editor.paused)
        self.assertAlmostEqual(self.win.editor.frame_time(self.win.editor.frame), 100.0, delta=0.1)

    def test_other_video_is_replaced(self):
        self.win._tick()                             # recording plays
        plays = xbmc.STATE.plays
        xbmc.STATE.playing_file = "/videos/other.mkv"
        for _ in range(3):
            self.win._tick()
        self.assertEqual(xbmc.STATE.plays, plays + 1)
        self.assertEqual(xbmc.STATE.playing_file, self.rec)

    def test_recording_reported_as_audio_while_seeking_is_kept(self):
        self.win._tick()
        plays = xbmc.STATE.plays
        xbmc.STATE.audio = True                      # Kodi: "audio only" for a moment during a seek
        self.win._tick()
        self.win._tick()
        xbmc.STATE.audio = False
        self.win._tick()
        self.assertEqual(xbmc.STATE.plays, plays)

    def test_lingering_playback_at_start_is_ignored(self):
        """Right after opening, Kodi may still play the old music: neither restart
        nor take its time as the editor's position."""
        self.win._recording_seen = False
        xbmc.STATE.playing_file, xbmc.STATE.audio, xbmc.STATE.time = "/music/song.mp3", True, 6.1
        plays = xbmc.STATE.plays
        self.win._tick()
        self.assertEqual(xbmc.STATE.plays, plays)
        self.assertEqual(self.win._player_time(), 0.0)

    def test_tick_error_does_not_kill_the_loop(self):
        calls = []
        def boom():
            calls.append(1)
            if len(calls) == 1:
                raise ValueError("boom")
            self.win._closing = True
        self.win._tick = boom
        self.win._closing = False
        orig = self.win.monitor.waitForAbort
        self.win.monitor.waitForAbort = lambda t: False
        try:
            self.win._ticker()
        finally:
            self.win.monitor.waitForAbort = orig
        self.assertEqual(len(calls), 2)

    def test_pause_mismatch_is_corrected(self):
        xbmc.STATE.paused = True                 # Kodi paused although the editor plays
        self.win.position._pending = None
        self.win._tick()
        self.assertTrue(xbmc.STATE.paused)       # one tick: tolerated (could be a seek)
        self.win._tick()
        self.assertFalse(xbmc.STATE.paused)      # lasting mismatch: corrected

    def test_recording_is_the_only_playlist_item(self):
        pl = xbmc.STATE.playlist
        self.assertEqual(pl.id, xbmc.PLAYLIST_VIDEO)
        self.assertEqual([url for url, _ in pl.items], [self.rec])   # nothing to continue with at the end

    def test_short_stop_does_not_restart(self):
        plays = xbmc.STATE.plays
        xbmc.STATE.playing_file = None
        self.win._tick()
        self.win._tick()
        self.assertEqual(xbmc.STATE.plays, plays)     # < 1 s: Kodi is probably seeking
        self.win._tick()
        self.assertEqual(xbmc.STATE.plays, plays + 1)

    def test_abort_asks_to_save(self):
        press(self.win, 5)
        xbmcgui.YESNO_ANSWER[0] = True
        self.win.onClick(L.BUTTON_ABORT)
        self.assertTrue(self.win.closed)
        self.assertEqual(self.win.result, "abort")
        self.assertTrue(self.store.has(self.rec))

    def test_back_without_saving_deletes_cut_list(self):
        press(self.win, 5)
        xbmcgui.YESNO_ANSWER[0] = False
        press(self.win, BACK)
        self.assertTrue(self.win.closed)
        self.assertFalse(self.store.has(self.rec))

    def test_end_of_movie_pauses_instead_of_ending(self):
        self.at(3599.5)
        self.win._tick()
        self.assertTrue(self.win.editor.paused)
        self.assertTrue(xbmc.STATE.paused)
        self.assertEqual(self.win.editor.frame, 3599 * 25)   # duration - END_GUARD

    def test_kodi_time_code_jump_on_pause_key(self):
        """Regression: Kodi handles '9' + pause key as 'jump to 00:00:09' before we see it."""
        self.at(180.0)
        self.win._player_time()                  # trusted reading at 3:00
        xbmc.STATE.time = 9.0                    # Kodi jumped by itself
        press(self.win, PAUSE)
        self.assertTrue(self.win.editor.paused)
        self.assertAlmostEqual(self.win.editor.frame / 25, 180.0, delta=0.5)
        self.assertAlmostEqual(xbmc.STATE.seeks[-1], 180.0, delta=0.5)   # Kodi moved back

    def test_leaves_kodi_fullscreen_immediately(self):
        """Regression: in Kodi's fullscreen player '9' + OK jumps to 00:00:09."""
        xbmc.BUILTINS.clear()
        xbmc.STATE.fullscreen = True
        try:
            self.win._tick()
        finally:
            xbmc.STATE.fullscreen = False
        self.assertIn("Action(FullScreen)", xbmc.BUILTINS)

    def test_playback_runs_through_cuts(self):
        """No preview mode (removed): playing never skips the marked cuts."""
        press(self.win, 5)
        self.at(200.0)
        press(self.win, 5)                       # cut 100.04 .. 200.04 (after frame 5000)
        seeks = list(xbmc.STATE.seeks)
        self.at(150.0)
        self.win.position._pending = None
        self.notify("preview")                   # an old own key: ignored
        self.win._tick()
        self.assertEqual(xbmc.STATE.seeks, seeks)
        self.assertFalse(self.win.editor.paused)
        self.assertNotIn("[", self.win.getControl(L.INFO_LABEL).label)

    def test_recover_when_playback_stopped(self):
        plays = xbmc.STATE.plays
        xbmc.STATE.playing_file = None           # movie ended / stopped
        self.win._recover_playback()
        self.assertEqual(xbmc.STATE.plays, plays + 1)
        self.assertTrue(xbmc.STATE.windowed)
        self.assertTrue(self.win.editor.paused)

    def test_cut_list_jumps_show_the_frame_before_the_cut(self):
        press(self.win, 5)                       # cut after frame 2500
        self.at(200.0)
        press(self.win, 5)                       # ... until after frame 5000
        self.win.getControl(L.CUT_LIST).selected = 0
        xbmcgui.SELECT_ANSWERS.append(1)         # go to the end of the cut
        self.win.onClick(L.CUT_LIST)
        self.assertTrue(self.win.editor.paused)
        self.assertEqual(self.win.editor.frame, 5000)   # the cut bar between 5000 and 5001
        xbmcgui.SELECT_ANSWERS.append(0)         # go to the start of the cut
        self.win.onClick(L.CUT_LIST)
        self.assertEqual(self.win.editor.frame, 2500)

    def test_repeat_answer_shows_the_frame_before_the_new_end(self):
        import kodiui.editor_window as EW
        from tvcutter.repeat import RepeatResult
        old = EW.detect_repeat
        EW.detect_repeat = lambda *a, **k: RepeatResult(new_end_frame=10385, repeat_seconds=81.0, score=0.9)
        try:
            press(self.win, 5)
            self.at(334.76)                      # frame 8369: last frame of the ad
            press(self.win, 5)
            xbmcgui.YESNO_ANSWERS.append(True)
            self.win._detect_repeat(self.win.editor.cutlist.cuts[0])
        finally:
            EW.detect_repeat = old
        self.assertAlmostEqual(self.win.editor.cutlist.cuts[0].end, 10385 / 25)
        self.assertEqual(self.win.editor.frame, 10384)

    def test_cut_list_click_delete(self):
        press(self.win, 5)
        self.at(200.0)
        press(self.win, 5)
        self.win.getControl(L.CUT_LIST).selected = 0
        xbmcgui.SELECT_ANSWERS.append(2)         # delete
        self.win.onClick(L.CUT_LIST)
        self.assertEqual(self.win.editor.cutlist.cuts, [])

    # ------------------------------------------------ scene cuts (snap, previous / next cut)
    def use_cuts(self, cuts, snap=False, skip=True):
        self.video = FakeVideo(cuts)
        self.win.cuts = CutFinder(25, self.win.editor.last_frame, self.video.decode)
        self.win.snap_marks, self.win.cut_skipping = snap, skip

    def test_cut_keys_paused_step_exactly(self):
        self.use_cuts([2600, 2700])
        self.at(100.0)                                   # frame 2500
        press(self.win, PAUSE)
        self.notify("nextcut")                           # the frame before the cut: bar on the cut
        self.wait_until(lambda: self.win.editor.frame == 2599, "jump to the next cut")
        self.wait_for_strip(2599)
        self.notify("nextcut")
        self.wait_until(lambda: self.win.editor.frame == 2699, "next cut again")
        self.notify("prevcut")
        self.assertEqual(self.win.editor.frame, 2599)    # known by now: at once
        press(self.win, 3)                               # one frame after the cut: bar behind it
        self.notify("prevcut")
        self.assertEqual(self.win.editor.frame, 2599)
        self.assertTrue(self.win.editor.paused)

    def test_cut_key_while_playing_seeks_and_plays_on(self):
        self.use_cuts([2600, 2700])
        self.at(100.0)
        self.notify("nextcut")
        self.wait_until(lambda: xbmc.STATE.seeks and xbmc.STATE.seeks[-1] == 103.96, "seek to the cut")
        self.assertFalse(self.win.editor.paused)
        self.notify("nextcut")                           # Kodi still reports ~100 s: goes on from 2600
        self.wait_until(lambda: xbmc.STATE.seeks[-1] == 107.96, "seek to the next cut")

    def test_cut_key_pressed_twice_while_searching(self):
        self.use_cuts([2600, 2700, 2800])
        self.at(100.0)
        press(self.win, PAUSE)
        with self.win._lock:                             # keep the worker out until both presses are in
            self.notify("nextcut")
            self.notify("nextcut")
        self.wait_until(lambda: self.win.editor.frame == 2699, "two cuts further")

    def test_other_key_cancels_the_search(self):
        self.use_cuts([2600])
        self.at(100.0)
        press(self.win, PAUSE)
        with self.win._lock:
            self.notify("nextcut")
            press(self.win, 3)                           # a frame step comes first
        time.sleep(0.5)
        self.assertEqual(self.win.editor.frame, 2501)

    def test_no_cut_found(self):
        self.use_cuts([])
        self.win.cuts.jump_limit = 250                   # 10 s
        self.at(100.0)
        press(self.win, PAUSE)
        self.notify("nextcut")
        self.wait_until(lambda: self.win.getControl(L.STATUS_LABEL).label == "No scene cut found", "message")
        self.assertEqual(self.win.editor.frame, 2500)

    def test_cut_keys_switched_off(self):
        self.use_cuts([2600], skip=False)
        self.notify("nextcut")
        self.assertIn("switched off", self.win.getControl(L.STATUS_LABEL).label)

    def test_prefetch_only_with_cut_skipping(self):
        self.use_cuts([2600, 2700], skip=False)
        self.at(100.0)
        press(self.win, PAUSE)
        time.sleep(0.8)
        self.assertEqual(self.video.decoded, 0)
        self.win.cut_skipping = True
        self.wait_until(lambda: self.win.cuts.index.next_stop(2501, +1, 10 ** 6) == (2600, True), "prefetch")

    def test_mark_asks_to_snap_to_the_cut_and_undo_moves_it_back(self):
        self.use_cuts([2600], snap=True, skip=False)
        self.at(103.4)                                   # frame 2585, 15 frames before the cut
        press(self.win, PAUSE)
        xbmcgui.NOTIFICATIONS.clear()
        xbmcgui.YESNO_ANSWERS.append(True)
        press(self.win, 5)                               # last kept frame 2585
        ed = self.win.editor
        self.wait_until(lambda: ed.time_frame(ed.cutlist.pending_start) == 2600, "snapped start")
        question = [n for n in xbmcgui.NOTIFICATIONS if "Scene cut" in n]
        self.assertEqual(len(question), 1)
        self.assertIn("+14 frames", question[0])
        self.assertIn("between 00:01:43.24 and 00:01:44.00", question[0])
        self.wait_until(lambda: ed.frame == 2599, "cut bar on the cut")
        self.assertTrue(ed.paused)
        self.assertIn("moved", self.win.getControl(L.STATUS_LABEL).label)
        self.assertIn("01:43.24", self.win.getControl(L.CUT_LIST).items[-1].label)
        press(self.win, 2)                               # undo: back to the user's mark
        self.assertEqual(ed.time_frame(ed.cutlist.pending_start), 2586)
        self.assertIn("cut after 00:01:43.10", self.win.getControl(L.STATUS_LABEL).label)
        press(self.win, 2)
        self.assertIsNone(ed.cutlist.pending_start)

    def test_mark_stays_when_the_snap_is_declined(self):
        self.use_cuts([2600], snap=True, skip=False)
        self.at(103.4)
        press(self.win, PAUSE)
        xbmcgui.NOTIFICATIONS.clear()
        xbmcgui.YESNO_ANSWERS.append(False)
        press(self.win, 5)
        self.wait_until(lambda: any("Scene cut" in n for n in xbmcgui.NOTIFICATIONS), "question")
        time.sleep(0.3)
        ed = self.win.editor
        self.assertEqual(ed.time_frame(ed.cutlist.pending_start), 2586)
        self.assertEqual(ed.frame, 2585)

    def test_no_question_when_the_mark_is_on_the_cut(self):
        self.use_cuts([2600], snap=True, skip=False)
        self.at(103.96)                                  # frame 2599: bar on the cut already
        xbmcgui.NOTIFICATIONS.clear()
        press(self.win, 5)
        self.wait_until(lambda: self.video.decoded > 0, "searched")
        time.sleep(0.3)
        self.assertFalse(any("Scene cut" in n for n in xbmcgui.NOTIFICATIONS))

    def test_end_mark_snaps_before_the_repeat_detection(self):
        self.use_cuts([2600, 5000], snap=True, skip=False)
        seen = []
        self.win._detect_repeat = seen.append
        old = xbmcaddon.SETTINGS["detect_repeat"]
        xbmcaddon.SETTINGS["detect_repeat"] = True
        try:
            self.at(103.96)                              # frame 2599: last kept, on the cut already
            press(self.win, 5)
            self.at(199.0)                               # frame 4975: end of the ad 24 frames early
            press(self.win, 5)
            self.wait_until(lambda: seen, "repeat detection started")
        finally:
            xbmcaddon.SETTINGS["detect_repeat"] = old
        self.assertAlmostEqual(seen[0].start, 2600 / 25)
        self.assertAlmostEqual(seen[0].end, 5000 / 25)  # with the snapped end
        self.assertAlmostEqual(self.store.load(self.rec).cuts[0].end, 5000 / 25)

    def test_no_snap_when_switched_off(self):
        self.use_cuts([2600], snap=False, skip=False)
        self.at(103.4)
        press(self.win, 5)
        time.sleep(0.5)
        self.assertEqual(self.win.editor.time_frame(self.win.editor.cutlist.pending_start), 2586)
        self.assertEqual(self.video.decoded, 0)


class DefaultScript(unittest.TestCase):
    def test_without_ffmpeg_reports(self):
        xbmcgui.NOTIFICATIONS.clear()
        old_path = os.environ.get("PATH", "")
        os.environ["PATH"] = ""
        try:
            runpy.run_path(str(ADDON_DIR / "default.py"), run_name="__main__")
        finally:
            os.environ["PATH"] = old_path
        self.assertIn("TV Cutter needs the programs ffmpeg and ffprobe", xbmcgui.NOTIFICATIONS[-1])
        self.assertIn("InstallAddon(tools.ffmpeg-tools)", xbmc.BUILTINS)   # offered first

    def test_tmdb_help_from_the_settings(self):
        """Settings > Output > "What is it for, how do I get a key?" =
        RunScript(script.tvcutter,tmdb): benefit, steps to the own key, attribution."""
        xbmcgui.NOTIFICATIONS.clear()
        old_argv = sys.argv
        sys.argv = ["default.py", "tmdb"]
        try:
            runpy.run_path(str(ADDON_DIR / "default.py"), run_name="__main__")
        finally:
            sys.argv = old_argv
        text = xbmcgui.NOTIFICATIONS[-1]
        self.assertIn("Title (Year)", text)                         # what it brings
        self.assertIn("www.themoviedb.org/settings/api", text)      # where the key comes from
        self.assertIn("Settings > Output > Your TMDB API key", text)
        self.assertIn("not endorsed, certified, or otherwise approved by TMDB", text)


class Browser(unittest.TestCase):
    def test_local_folder_listing(self):
        from kodiui import browser
        with tempfile.TemporaryDirectory() as d:
            for name in ("a.ts", "b.ts"):
                open(os.path.join(d, name), "wb").close()
            xbmcaddon.SETTINGS["local_folder"] = d
            try:
                xbmcgui.SELECT_ANSWERS.append(1)
                rec = browser.choose()
            finally:
                xbmcaddon.SETTINGS["local_folder"] = ""
            self.assertIn(rec.title, ("a", "b"))
            items = xbmcgui.SELECT_CALLS[-1][1]
            self.assertEqual(len(items), 2)
            self.assertIn("Local folder", items[0].label2)


class UiCacheTest(unittest.TestCase):
    def test_control_lookups_never_run_at_once(self):
        """Kodi's Window.getControl is not thread-safe (crashed Kodi): one lookup at a time."""
        import threading
        from kodiui.uicache import UiCache

        class Win:
            active = peak = lookups = 0
            guard = threading.Lock()

            def getControl(self, cid):
                with Win.guard:
                    Win.active += 1
                    Win.lookups += 1
                    Win.peak = max(Win.peak, Win.active)
                time.sleep(0.005)
                with Win.guard:
                    Win.active -= 1
                return object()

        ui = UiCache(Win())
        threads = [threading.Thread(target=lambda: [ui.control(c) for c in range(20)]) for _ in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(Win.peak, 1)
        self.assertEqual(Win.lookups, 20)                # still once per control

    def test_only_changes_reach_kodi(self):
        from kodiui.uicache import UiCache
        calls = []

        class Ctl:
            def __init__(self, cid):
                self.cid = cid

            def setLabel(self, t):
                calls.append(("label", self.cid, t))

            def setVisible(self, v):
                calls.append(("visible", self.cid, v))

        class Win:
            lookups = 0

            def getControl(self, cid):
                Win.lookups += 1
                return Ctl(cid)

        ui = UiCache(Win())
        ui.label(1, "a")
        ui.label(1, "a")
        ui.label(1, "b")
        ui.visible(2, True)
        ui.visible(2, 1)
        self.assertEqual(calls, [("label", 1, "a"), ("label", 1, "b"), ("visible", 2, True)])
        self.assertEqual(Win.lookups, 2)                 # each control looked up once
        self.assertEqual(ui.get(1, "label"), "b")
        ui.reset()                                       # window re-init: fresh controls
        ui.label(1, "b")
        self.assertEqual(calls[-1], ("label", 1, "b"))


class Keymap(unittest.TestCase):
    def setUp(self):
        import xbmcvfs
        self.tmp = tempfile.TemporaryDirectory()
        self.old = xbmcvfs.SPECIAL_ROOT[0]
        xbmcvfs.SPECIAL_ROOT[0] = self.tmp.name

    def tearDown(self):
        import xbmcvfs
        xbmcvfs.SPECIAL_ROOT[0] = self.old
        self.tmp.cleanup()

    def test_install_and_remove(self):
        from kodiui import keymap
        keymap.install("script.tvcutter")
        path = os.path.join(self.tmp.name, "profile", "keymaps", "script.tvcutter.editor.xml")
        text = open(path, encoding="utf-8").read()
        self.assertIn("<nine>NotifyAll(script.tvcutter,key9)</nine>", text)
        self.assertIn("<numpadzero>NotifyAll(script.tvcutter,key0)</numpadzero>", text)
        self.assertIn("<remote>", text)
        for player_key in ("<space>NotifyAll(script.tvcutter,pause)</space>",
                           "<play_pause>NotifyAll(script.tvcutter,pause)</play_pause>",
                           "<x>NotifyAll(script.tvcutter,stop)</x>",
                           '<p mod="ctrl">NotifyAll(script.tvcutter,pause)</p>',
                           "<play>NotifyAll(script.tvcutter,pause)</play>",
                           "<stop>NotifyAll(script.tvcutter,stop)</stop>",
                           "<skipplus>NotifyAll(script.tvcutter,next)</skipplus>",
                           "<appcommand>"):
            self.assertIn(player_key, text)
        import xml.etree.ElementTree as ET
        ET.fromstring(text)                                  # well-formed
        self.assertFalse(keymap.remove_if_stale())          # heartbeat is fresh
        xbmcgui.Window(10000).setProperty(keymap.HEARTBEAT, "0")
        self.assertTrue(keymap.remove_if_stale())           # editor gone -> removed
        self.assertFalse(os.path.exists(path))

    def test_player_keys_without_digits(self):
        from kodiui import keymap
        text = keymap.content("script.tvcutter", digits=False)
        self.assertIn("<play>NotifyAll(script.tvcutter,pause)</play>", text)
        self.assertNotIn("key9", text)


class Service(unittest.TestCase):
    def test_service_queues_only_own_jobs(self):
        ns = runpy.run_path(str(ADDON_DIR / "service.py"), run_name="service_under_test")
        svc = ns["Service"]()
        svc.jobs.put = lambda job, _q=svc.jobs: _q.queue.append(job)  # don't wake the worker
        svc.onNotification("script.tvcutter", "Other.tvcutter.cut",
                           json.dumps({"recording": "/x.ts", "cutlist": {"cuts": []}}))
        svc.onNotification("other.addon", "Other.tvcutter.cut", "{}")
        self.assertEqual(len(svc.jobs.queue), 1)


class FakeCheck:
    """Stand-in for tvcutter.audiocheck.AudioCheck."""

    def __init__(self, verdict="ok", score=60.0):
        self.verdict, self.score = verdict, score

    def lines(self, what):
        return [f"sound check of the {what}: {self.verdict.upper()} - fake"]


class CutJobTest(unittest.TestCase):
    """The cut job (kodiui/cutjob.py) in both modes, with a fake cutter: output on a
    network share (stub: a local folder), progress, cancel, idle shutdown, deleting
    the recording afterwards."""

    URL = "smb://tv:secret@nas/share/Filme/Movie (2004)/Movie (2004).ts"

    def setUp(self):
        import xbmcvfs
        from kodiui import cutjob
        self.vfs, self.cutjob = xbmcvfs, cutjob
        self.tmp = tempfile.TemporaryDirectory()
        self.recdir = os.path.join(self.tmp.name, "recordings", "Movie")    # TVHeadend: folder per title
        os.makedirs(self.recdir)
        self.rec = os.path.join(self.recdir, "Movie-3sat HD.ts")
        open(self.rec, "wb").close()
        xbmcvfs.REMOTE_ROOT[0] = os.path.join(self.tmp.name, "nas-disk")
        self.remote_file = os.path.join(self.tmp.name, "nas-disk", "nas", "share", "Filme", "Movie (2004)",
                                        "Movie (2004).ts")
        self.cut_output = []
        test = self

        class FakeCutter:
            def __init__(self, *a, **kw):
                pass

            def cut(self, segments, out, progress=None, should_cancel=None):
                test.cut_output.append(out)
                for i in range(4):
                    if should_cancel and should_cancel():
                        from tvcutter.ffmpeg import Cancelled
                        raise Cancelled()
                    progress((i + 1) / 4, f"part {i + 1}/4")
                with open(out, "wb") as f:
                    f.write(b"cut movie" * 1000)

        info = type("Info", (), {"duration": 60.0, "video_start_time": 0.0, "video_offset": 0.0,
                                 "summary": ["#1 0x40 audio ac3 deu"]})()
        self.saved = {k: getattr(cutjob, k) for k in ("find_tool", "probe", "KeyframeIndex", "SmartCutter",
                                                       "build_copy_plan", "run_plan", "check_audio", "PROFILE")}
        cutjob.find_tool, cutjob.probe = (lambda name: name), (lambda src, ffprobe: info)
        cutjob.KeyframeIndex, cutjob.SmartCutter = (lambda *a: None), FakeCutter
        cutjob.PROFILE = os.path.join(self.tmp.name, "profile")
        self.checks, self.check_calls = [], []          # sound check verdicts to hand out, calls seen

        def fake_check(src, info, kept, out, ffmpeg, ffprobe, decode=False, **kw):
            with open(out, "rb") as f:
                self.check_calls.append({"out": out, "decode": decode, "content": f.read()})
            check = self.checks.pop(0) if self.checks else FakeCheck()
            if isinstance(check, Exception):
                raise check
            return check
        cutjob.check_audio = fake_check
        self.settings = dict(xbmcaddon.SETTINGS)
        xbmcaddon.SETTINGS.update(local_folder=os.path.join(self.tmp.name, "recordings"))
        xbmc.LOG.clear()
        xbmc.BUILTINS.clear()
        xbmc.STATE.idle_inhibited = False
        for q in (xbmcgui.NOTIFICATIONS, xbmcgui.YESNO_ANSWERS, xbmcgui.YESNO_CALLS, xbmcgui.PROGRESS,
                  xbmcgui.PROGRESS_CANCEL):
            q.clear()
        xbmcgui.YESNO_ANSWER[0] = False                    # "Keep" the recording unless a test says so

    def tearDown(self):
        for k, v in self.saved.items():
            setattr(self.cutjob, k, v)
        xbmcaddon.SETTINGS.clear()
        xbmcaddon.SETTINGS.update(self.settings)
        self.vfs.REMOTE_ROOT[0] = None
        self.vfs.FAIL_WRITES[0] = False
        xbmcgui.YESNO_ANSWER[0] = True
        xbmcgui.PROGRESS_CANCEL.clear()
        self.tmp.cleanup()

    def job(self, output=None):
        return {"recording": self.rec, "cutlist": {"cuts": []}, "output": output or self.URL}

    def run_in_service(self, job=None):
        ns = runpy.run_path(str(ADDON_DIR / "service.py"), run_name="service_under_test")
        ns["Service"]()._run_job(job or self.job())

    # -- network folder
    def test_redact_and_is_url(self):
        from tvcutter import fsutil
        self.assertEqual(fsutil.redact(self.URL), "smb://nas/share/Filme/Movie (2004)/Movie (2004).ts")
        self.assertEqual(fsutil.redact("copy of smb://u:p@w@h/x failed"), "copy of smb://h/x failed")
        self.assertEqual(fsutil.redact("/storage/a@b.ts"), "/storage/a@b.ts")
        self.assertTrue(fsutil.is_url(self.URL))
        self.assertTrue(fsutil.is_url("nfs://nas/export/"))
        self.assertFalse(fsutil.is_url("/storage/recordings/x.ts"))

    def test_background_cut_is_copied_into_the_share(self):
        self.run_in_service()
        staged = self.cut_output[0]
        self.assertEqual(os.path.dirname(staged), self.recdir)              # same disk as the recording
        self.assertTrue(os.path.basename(staged).startswith("."))          # hidden while it exists
        with open(self.remote_file, "rb") as f:
            self.assertEqual(f.read(), b"cut movie" * 1000)
        self.assertEqual(sorted(os.listdir(self.recdir)), ["Movie-3sat HD.ts"])    # staged file removed
        self.assertFalse([m for _, m in xbmc.LOG if "secret" in m], "password in kodi.log")

    def test_copy_in_chunks_reports_progress(self):
        from kodiui import vfs
        src = os.path.join(self.recdir, "big.ts")
        with open(src, "wb") as f:
            f.write(b"x" * (2 * vfs.CHUNK + 5))
        seen = []
        vfs.copy(src, "smb://nas/share/big.ts", progress=seen.append)
        self.assertEqual(len(seen), 3)
        self.assertEqual(seen[-1], 1.0)
        self.assertEqual(os.path.getsize(os.path.join(self.tmp.name, "nas-disk", "nas", "share", "big.ts")),
                         2 * vfs.CHUNK + 5)

    def test_failed_copy_keeps_the_movie_next_to_the_recording(self):
        self.vfs.FAIL_WRITES[0] = True
        self.run_in_service()
        self.assertFalse(os.path.exists(self.remote_file))                 # partial copy deleted
        self.assertEqual(sorted(os.listdir(self.recdir)), ["Movie (2004).ts", "Movie-3sat HD.ts"])
        self.assertIn("recordings folder", xbmcgui.NOTIFICATIONS[-1])
        self.assertFalse(xbmcgui.YESNO_CALLS)                               # no delete question
        errors = [m for level, m in xbmc.LOG if level == xbmc.LOGERROR]
        self.assertTrue(errors and "smb://nas/share/" in errors[-1] and "secret" not in errors[-1], errors)

    def test_failed_cut_leaves_no_hidden_file(self):
        class BrokenCutter:
            def __init__(self, *a, **kw):
                pass

            def cut(self, segments, out, **kw):
                open(out, "wb").close()
                raise RuntimeError("ffmpeg broke")

        self.cutjob.SmartCutter = BrokenCutter
        self.cutjob.build_copy_plan = lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("also broke"))
        self.run_in_service()
        self.assertEqual(os.listdir(self.recdir), ["Movie-3sat HD.ts"])
        self.assertEqual(xbmcgui.NOTIFICATIONS[-1], "Cutting failed - see kodi.log")

    # -- progress, idle shutdown
    def test_idle_shutdown_blocked_while_working(self):
        self.run_in_service()
        self.assertEqual(xbmc.BUILTINS, ["InhibitIdleShutdown(true)", "InhibitIdleShutdown(false)"])

    def test_idle_shutdown_block_of_the_user_is_kept(self):
        xbmc.STATE.idle_inhibited = True                   # set in Kodi's power menu
        with self.cutjob.keep_awake(screensaver=True):
            pass
        self.assertEqual(xbmc.BUILTINS, ["InhibitScreensaver(true)", "InhibitScreensaver(false)"])

    def test_progress_text_with_time_left(self):
        now = [0.0]
        steps = self.cutjob.Steps(2, clock=lambda: now[0])
        steps.begin("Cutting")
        self.assertEqual(steps.text(0.0), "Cutting (1/2): 0 %")
        now[0] = 120.0
        self.assertEqual(steps.text(0.25), "Cutting (1/2): 25 %, about 6 min left")
        steps.begin("Copying to the network folder")
        now[0] = 150.0
        self.assertEqual(steps.text(0.9), "Copying to the network folder (2/2): 90 %, less than a minute left")
        one = self.cutjob.Steps(1, clock=lambda: 0.0)
        one.begin("Cutting")
        self.assertEqual(one.text(0.5), "Cutting: 50 %")

    # -- foreground mode
    def test_foreground_shows_progress_until_done(self):
        result = self.cutjob.run_foreground(self.job())
        self.assertEqual(result, self.cutjob.DONE)
        texts = [m for _, m in xbmcgui.PROGRESS]
        self.assertTrue(any("Cutting (1/2): 37 %" in m for m in texts), texts)   # cut half-way (then the check)
        self.assertTrue(any("Cutting (1/2): 100 %" in m for m in texts), texts)
        self.assertTrue(any("Copying to the network folder (2/2): 100 %" in m for m in texts), texts)
        self.assertTrue(all(m.startswith("Movie (2004)\n") for m in texts))
        self.assertIn("InhibitScreensaver(true)", xbmc.BUILTINS)
        self.assertTrue(os.path.isfile(self.remote_file))

    def test_foreground_cancel_asks_first(self):
        xbmcgui.PROGRESS_CANCEL.extend([False, True])      # Cancel pressed during the cut ...
        xbmcgui.YESNO_ANSWERS.append(False)                # ... "Stop cutting?" No: goes on
        self.assertEqual(self.cutjob.run_foreground(self.job()), self.cutjob.DONE)
        self.assertIn("Stop cutting?", xbmcgui.NOTIFICATIONS)

    def test_foreground_cancel(self):
        xbmcgui.PROGRESS_CANCEL.extend([False, True])
        xbmcgui.YESNO_ANSWERS.append(True)                 # "Stop cutting?" Yes
        self.assertEqual(self.cutjob.run_foreground(self.job()), self.cutjob.CANCELLED)
        self.assertEqual(xbmcgui.NOTIFICATIONS[-1], "Cutting cancelled")
        self.assertEqual(os.listdir(self.recdir), ["Movie-3sat HD.ts"])    # no half-cut leftovers
        self.assertFalse(os.path.exists(self.remote_file))
        self.assertEqual(xbmc.BUILTINS[-2:], ["InhibitIdleShutdown(false)", "InhibitScreensaver(false)"])

    def test_foreground_cancel_while_copying_keeps_the_movie(self):
        xbmcgui.PROGRESS_CANCEL.extend([False] * 4 + [True])   # 4 checks in the cut, then the copy
        xbmcgui.YESNO_ANSWERS.append(True)
        self.assertEqual(self.cutjob.run_foreground(self.job()), self.cutjob.COPY_CANCELLED)
        self.assertIn("Copying cancelled", xbmcgui.NOTIFICATIONS[-1])
        self.assertIn("Movie (2004).ts", os.listdir(self.recdir))

    def test_mode_setting(self):
        self.assertFalse(self.cutjob.foreground())
        xbmcaddon.SETTINGS["run_mode"] = 1
        self.assertTrue(self.cutjob.foreground())

    # -- deleting the recording afterwards
    def test_delete_question_after_the_cut(self):
        from tvcutter.store import CutListStore
        store = CutListStore(os.path.join(self.tmp.name, "profile", "cutlists"))
        store.save(self.rec, CutList())
        xbmcgui.YESNO_ANSWER[0] = True                     # "Delete"
        self.run_in_service()
        question = [m.replace("\\n", "\n") for m in xbmcgui.NOTIFICATIONS   # stub: \n not unescaped
                    if m.startswith("Finished: ")]
        self.assertEqual(question, ["Finished: Movie (2004)\nDelete the original recording?\nMovie-3sat HD.ts"])
        self.assertEqual(xbmcgui.YESNO_CALLS[-1], {"nolabel": "Keep", "yeslabel": "Delete",
                                                   "defaultbutton": xbmcgui.DLG_YESNO_NO_BTN})
        self.assertFalse(os.path.exists(self.recdir))                      # file and emptied folder
        self.assertTrue(os.path.isdir(os.path.join(self.tmp.name, "recordings")))   # never the root
        self.assertFalse(store.has(self.rec))
        self.assertEqual(xbmcgui.NOTIFICATIONS[-1], "Recording deleted")

    # -- sound check, keyframe cut for comparison, the job's log file
    def keyframe_cutter(self):
        """build_copy_plan/run_plan stand-ins: the keyframe cut writes b"keyframe cut"."""
        import types

        def plan(src, segments, out, **kw):
            return types.SimpleNamespace(segments=list(segments), output=out)

        def run(plan, **kw):
            with open(plan.output, "wb") as f:
                f.write(b"keyframe cut")
        self.cutjob.build_copy_plan, self.cutjob.run_plan = plan, run

    def local_job(self):
        return self.job(output=os.path.join(self.tmp.name, "movies", "Movie (2004).ts"))

    def test_sound_check_after_the_cut(self):
        self.run_in_service()
        self.assertEqual(len(self.check_calls), 1)
        self.assertEqual(self.check_calls[0]["content"], b"cut movie" * 1000)   # the finished smart cut
        self.assertFalse(self.check_calls[0]["decode"])                         # decode test off by default
        xbmcaddon.SETTINGS["audio_decode_check"] = True
        self.run_in_service()
        self.assertTrue(self.check_calls[1]["decode"])

    def test_suspect_smart_cut_loses_to_a_keyframe_cut_with_sound(self):
        self.keyframe_cutter()
        self.checks += [FakeCheck("suspect", 3.0), FakeCheck("ok", 40.0)]
        job = self.local_job()
        self.assertEqual(self.cutjob.run(job, lambda p, t: None, lambda: False), self.cutjob.DONE)
        out = job["output"]
        with open(out, "rb") as f:
            self.assertEqual(f.read(), b"keyframe cut")
        self.assertEqual(os.listdir(os.path.dirname(out)), ["Movie (2004).ts"])   # no ".smartcut" left over
        self.assertEqual([c["content"][:12] for c in self.check_calls], [b"cut moviecut", b"keyframe cut"])

    def test_sound_warning_when_neither_cut_has_sound(self):
        self.keyframe_cutter()
        self.checks += [FakeCheck("suspect", 3.0), FakeCheck("suspect", 1.0)]
        job = self.local_job()
        result = self.cutjob.run(job, lambda p, t: None, lambda: False)
        self.assertEqual(result, self.cutjob.SOUND_WARNING)
        with open(job["output"], "rb") as f:
            self.assertEqual(f.read(), b"cut movie" * 1000)           # the smart cut stays (more sound)
        self.cutjob.finish(job, result, in_foreground=False)
        self.assertIn("may have no sound", xbmcgui.NOTIFICATIONS[-1])
        self.assertFalse(xbmcgui.YESNO_CALLS)                         # no "delete the recording?"
        self.assertTrue(os.path.isfile(self.rec))

    def test_fast_mode_checks_the_keyframe_cut(self):
        self.keyframe_cutter()
        xbmcaddon.SETTINGS["cut_mode"] = 1
        self.checks.append(FakeCheck("suspect", 0.0))
        self.assertEqual(self.cutjob.run(self.local_job(), lambda p, t: None, lambda: False),
                         self.cutjob.SOUND_WARNING)
        self.assertEqual([c["content"] for c in self.check_calls], [b"keyframe cut"])

    def test_cancel_during_the_sound_check_leaves_nothing(self):
        from tvcutter.ffmpeg import Cancelled
        self.checks.append(Cancelled())
        job = self.local_job()
        self.assertEqual(self.cutjob.run(job, lambda p, t: None, lambda: False), self.cutjob.CANCELLED)
        self.assertFalse(os.path.exists(job["output"]))

    def test_cancel_during_the_comparison_leaves_nothing(self):
        from tvcutter.ffmpeg import Cancelled
        self.keyframe_cutter()
        self.checks += [FakeCheck("suspect", 3.0), Cancelled()]
        job = self.local_job()
        self.assertEqual(self.cutjob.run(job, lambda p, t: None, lambda: False), self.cutjob.CANCELLED)
        self.assertEqual(os.listdir(os.path.dirname(job["output"])), [])        # neither cut, no ".smartcut"

    def test_failing_sound_check_is_no_verdict(self):
        self.checks.append(RuntimeError("ffprobe broke"))
        self.assertEqual(self.cutjob.run(self.local_job(), lambda p, t: None, lambda: False), self.cutjob.DONE)
        self.assertTrue(any("sound check of the smart cut failed: ffprobe broke" in m for _, m in xbmc.LOG))

    def test_job_log_file(self):
        self.run_in_service()
        folder = os.path.join(self.tmp.name, "profile", "logs")
        names = os.listdir(folder)
        self.assertEqual(len(names), 1)
        self.assertRegex(names[0], r"^cut-\d{8}-\d{6}\.log$")
        with open(os.path.join(folder, names[0]), encoding="utf-8") as f:
            text = f.read()
        for expected in ("TV Cutter 0.0.0-test, Kodi 21.3 (stub)", "settings: cut mode exact", "recording ",
                         "#1 0x40 audio ac3 deu", "cut list {", "smart cut ", "sound check of the smart cut: OK",
                         "done: smb://nas/share/Filme/"):
            self.assertIn(expected, text)
        self.assertNotIn("secret", text)

    def test_only_the_newest_job_logs_stay(self):
        folder = os.path.join(self.tmp.name, "profile", "logs")
        os.makedirs(folder)
        for day in range(1, 13):
            open(os.path.join(folder, f"cut-202612{day:02d}-120000.log"), "w").close()
        open(os.path.join(folder, "notes.txt"), "w").close()        # not ours: stays
        self.run_in_service()
        names = sorted(os.listdir(folder))
        self.assertEqual(len([n for n in names if n.startswith("cut-")]), self.cutjob.KEEP_LOGS)
        self.assertNotIn("cut-20261201-120000.log", names)
        self.assertIn("notes.txt", names)

    def test_keep_recording(self):
        self.run_in_service()
        self.assertTrue(os.path.isfile(self.rec))
        self.assertTrue(any(m.startswith("Finished: ") for m in xbmcgui.NOTIFICATIONS))

    def test_no_question_when_switched_off(self):
        xbmcaddon.SETTINGS["ask_delete"] = False
        self.run_in_service()
        self.assertFalse(xbmcgui.YESNO_CALLS)
        self.assertEqual(xbmcgui.NOTIFICATIONS[-1], "Cutting finished")

    def test_delete_through_tvheadend(self):
        calls = []
        saved = self.cutjob.tvh_fetch_finished, self.cutjob.tvh_remove
        self.cutjob.tvh_fetch_finished = lambda **login: [{"uuid": "abc", "filename": "/srv" + self.rec}]

        def remove(uuid, **login):
            calls.append((uuid, login["user"]))
            os.remove(self.rec)                            # TVHeadend deletes the file itself

        self.cutjob.tvh_remove = remove
        xbmcaddon.SETTINGS.update(tvh_enabled=True, tvh_user="tv", tvh_path_remote="/srv", tvh_path_local="")
        try:
            self.cutjob.delete_recording(self.rec)
        finally:
            self.cutjob.tvh_fetch_finished, self.cutjob.tvh_remove = saved
        self.assertEqual(calls, [("abc", "tv")])
        self.assertFalse(os.path.exists(self.recdir))

    def test_delete_without_tvheadend_login_deletes_the_file(self):
        def refuse(**login):
            raise OSError("HTTP Error 401: Unauthorized")

        saved = self.cutjob.tvh_fetch_finished
        self.cutjob.tvh_fetch_finished = refuse
        xbmcaddon.SETTINGS["tvh_enabled"] = True
        try:
            self.cutjob.delete_recording(self.rec)
        finally:
            self.cutjob.tvh_fetch_finished = saved
        self.assertFalse(os.path.exists(self.rec))
        self.assertTrue(any("file missing" in m for level, m in xbmc.LOG if level == xbmc.LOGWARNING))


class SendLogsTest(unittest.TestCase):
    """Settings > Help > Send logs to the developer (kodiui/send_logs.py), with a fake upload."""

    def setUp(self):
        import xbmcvfs
        from kodiui import send_logs
        self.vfs, self.send_logs = xbmcvfs, send_logs
        self.tmp = tempfile.TemporaryDirectory()
        self.profile = os.path.join(self.tmp.name, "profile")
        os.makedirs(os.path.join(self.profile, "logs"))
        self.logpath = os.path.join(self.tmp.name, "special", "logpath")
        os.makedirs(self.logpath)
        self.saved = {k: getattr(send_logs, k) for k in ("PROFILE", "upload", "find_tool")}
        self.saved_root = xbmcvfs.SPECIAL_ROOT[0]
        xbmcvfs.SPECIAL_ROOT[0] = os.path.join(self.tmp.name, "special")
        self.uploads = []

        def fake_upload(text, user_agent, **kw):
            self.uploads.append((text, user_agent))
            return "https://paste.kodi.tv/abcdef"
        send_logs.PROFILE, send_logs.upload, send_logs.find_tool = self.profile, fake_upload, (lambda name: None)
        for q in (xbmcgui.NOTIFICATIONS, xbmcgui.YESNO_ANSWERS, xbmcgui.YESNO_CALLS):
            q.clear()
        xbmc.LOG.clear()

    def tearDown(self):
        for k, v in self.saved.items():
            setattr(self.send_logs, k, v)
        self.vfs.SPECIAL_ROOT[0] = self.saved_root
        sys.modules.pop("pyqrcode", None)
        self.tmp.cleanup()

    def write_logs(self):
        with open(os.path.join(self.profile, "logs", "cut-20261229-100000.log"), "w", encoding="utf-8") as f:
            f.write("10:00:00 copying to smb://tv:secret@nas/share/Filme/x.ts\n10:00:05 sound check: OK\n")
        with open(os.path.join(self.logpath, "kodi.log"), "w", encoding="utf-8") as f:
            f.write("2026-12-29 10:00:00.000 T:1 info <general>: [script.tvcutter] editing x.ts\n"
                    "2026-12-29 10:00:01.000 T:1 info <general>: [pvr.hts] other add-on\n"
                    "2026-12-29 10:00:02.000 T:1 error <general>: EXCEPTION Thrown (PythonToCppException)\n"
                    "Traceback (most recent call last):\n"
                    '  File "/storage/.kodi/addons/script.tvcutter/default.py", line 1\n'
                    "2026-12-29 10:00:03.000 T:1 info <general>: <pass>hunter2</pass> [script.tvcutter]\n")

    def test_asks_first(self):
        self.write_logs()
        xbmcgui.YESNO_ANSWERS.append(False)
        self.send_logs.run()
        self.assertEqual(self.uploads, [])
        self.assertIn("Anyone who has the link can read them", xbmcgui.NOTIFICATIONS[0])
        self.assertEqual(xbmcgui.YESNO_CALLS[-1], {"nolabel": "Cancel", "yeslabel": "Upload"})

    def test_uploads_cut_logs_and_the_kodi_log_entries(self):
        self.write_logs()
        xbmcgui.YESNO_ANSWERS.append(True)
        self.send_logs.run()
        text, agent = self.uploads[0]
        self.assertEqual(agent, "script.tvcutter: 0.0.0-test")
        self.assertIn("===== cut-20261229-100000.log", text)
        self.assertIn("sound check: OK", text)
        self.assertIn("[script.tvcutter] editing x.ts", text)
        self.assertIn('File "/storage/.kodi/addons/script.tvcutter/default.py"', text)   # the traceback too
        self.assertNotIn("pvr.hts", text)
        self.assertNotIn("secret", text)
        self.assertIn("smb://USER:PASSWORD@nas", text)
        self.assertNotIn("hunter2", text)
        # no pyqrcode in the test environment: the text alone - where to report, and the link
        self.assertEqual(xbmcgui.NOTIFICATIONS[-1].replace("\\n", "\n"),
                         "Please report it on github.com/kriegljan/kodi_tv_cutter/issues (a GitHub account is "
                         "needed) with this link:\nhttps://paste.kodi.tv/abcdef")

    def test_link_with_qr_code(self):
        import types
        made = []

        class Code:
            def __init__(self, url):
                self.url = url

            def png(self, path, scale=1):
                made.append((self.url, path))
                open(path, "wb").close()
        sys.modules["pyqrcode"] = types.SimpleNamespace(create=Code)
        shown = []
        original = self.send_logs.LinkDialog.onInit

        def capture(dialog):
            original(dialog)
            shown.append({cid: (c.label, c.image) for cid, c in dialog.controls.items()})
        self.send_logs.LinkDialog.onInit = capture
        try:
            self.send_logs.show_link("https://paste.kodi.tv/abcdef")
        finally:
            self.send_logs.LinkDialog.onInit = original
        # the code opens a new GitHub issue with the link filled in
        self.assertTrue(made[0][0].startswith("https://github.com/kriegljan/kodi_tv_cutter/issues/new?"), made)
        self.assertIn("https%3A%2F%2Fpaste.kodi.tv%2Fabcdef", made[0][0])
        controls = shown[0]
        self.assertEqual(controls[L.LINK_IMAGE][1], made[0][1])
        self.assertIn("https://paste.kodi.tv/abcdef", controls[L.LINK_TEXT][0])     # the link stays visible
        self.assertIn("github.com/kriegljan/kodi_tv_cutter/issues", controls[L.LINK_TEXT][0])
        self.assertIn("opens a new issue", controls[L.LINK_TEXT][0])
        self.assertEqual(controls[L.LINK_HEADING][0], "Send logs to the developer")
        self.assertFalse(os.path.exists(made[0][1]))                 # the picture is removed afterwards

    def test_upload_failure(self):
        self.write_logs()

        def offline(text, user_agent, **kw):
            raise OSError("Network is unreachable")
        self.send_logs.upload = offline
        xbmcgui.YESNO_ANSWERS.append(True)
        self.send_logs.run()
        self.assertIn("Uploading failed: Network is unreachable", xbmcgui.NOTIFICATIONS[-1])

    def test_nothing_to_send(self):
        xbmcgui.YESNO_ANSWERS.append(True)
        self.send_logs.run()
        self.assertEqual(self.uploads, [])
        self.assertEqual(xbmcgui.NOTIFICATIONS[-1], "There are no TV Cutter logs yet.")


class Resources(unittest.TestCase):
    def test_all_string_ids_exist(self):
        po = (ADDON_DIR / "resources/language/resource.language.en_gb/strings.po").read_text(encoding="utf-8")
        defined = set(int(x) for x in re.findall(r'msgctxt "#(\d+)"', po))
        used = set()
        for path in list(ADDON_DIR.rglob("*.py")):
            used |= set(int(x) for x in re.findall(r"\btr\((\d+)\)", path.read_text(encoding="utf-8")))
        settings = (ADDON_DIR / "resources/settings.xml").read_text(encoding="utf-8")
        used |= set(int(x) for x in re.findall(r'(?:label|help)="(\d+)"', settings))
        self.assertEqual(used - defined, set())

    def test_skin_has_all_controls(self):
        xml = (ADDON_DIR / "resources/skins/default/1080i/script-tvcutter-editor.xml").read_text(encoding="utf-8")
        ids = set(int(x) for x in re.findall(r'id="(\d+)"', xml))
        needed = set(L.PAUSED_ONLY) | {L.INFO_LABEL, L.STATUS_LABEL, L.STATE_LABEL, L.TIMELINE_POS,
                                       L.TIMELINE_PENDING, L.VIDEO, L.CUT_LIST, L.TITLE_LABEL, L.CUT_LIST_LABEL,
                                       L.BUTTON_PLAY, L.BUTTON_CUT, L.BUTTON_ABORT, L.BUTTON_KEYS} \
            | {L.TIMELINE_CUT_BASE + i for i in range(L.MAX_TIMELINE_CUTS)} \
            | {L.THUMB_CUT_BASE + i for i in range(L.STRIP_COUNT)}
        self.assertEqual(needed - ids, set())
        self.assertIn('<colordiffuse>FF2E9E4A</colordiffuse>', xml)     # timeline: kept parts green

    def test_addon_assets_exist(self):
        """<assets> in addon.xml: the icon Kodi shows (512x512 PNG, source artwork/icon.svg)."""
        import struct
        xml = (ADDON_DIR / "addon.xml").read_text(encoding="utf-8")
        paths = re.findall(r"<icon>([^<]+)</icon>", xml)
        self.assertEqual(paths, ["resources/icon.png"])
        data = (ADDON_DIR / paths[0]).read_bytes()
        self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
        self.assertEqual(struct.unpack(">II", data[16:24]), (512, 512))

    def test_link_skin(self):
        xml = (ADDON_DIR / "resources/skins/default/1080i/script-tvcutter-link.xml").read_text(encoding="utf-8")
        ids = set(int(x) for x in re.findall(r'id="(\d+)"', xml))
        self.assertEqual({L.LINK_HEADING, L.LINK_IMAGE, L.LINK_TEXT, L.LINK_OK} - ids, set())

    def test_send_logs_entry_point(self):
        settings = (ADDON_DIR / "resources/settings.xml").read_text(encoding="utf-8")
        self.assertIn("RunScript(script.tvcutter,sendlogs)", settings)
        self.assertIn('elif sys.argv[1:2] == ["sendlogs"]', (ADDON_DIR / "default.py").read_text(encoding="utf-8"))

    def test_key_mapping_skin(self):
        xml = (ADDON_DIR / "resources/skins/default/1080i/script-tvcutter-keymapping.xml").read_text(encoding="utf-8")
        ids = set(int(x) for x in re.findall(r'id="(\d+)"', xml))
        self.assertEqual({L.MAPPING_HEADING, L.MAPPING_LIST, L.MAPPING_INFO, L.MAPPING_CHANGE, L.MAPPING_CLOSE} - ids,
                         set())
        self.assertIn(f"Container({L.MAPPING_LIST}).ListItem.Property(info)", xml)


if __name__ == "__main__":
    unittest.main()
