"""The cutting screen: video in a window, cut list and buttons on the right,
exact frame strip and timeline below.

Translates remote actions into Editor calls and executes the resulting
effects on Kodi's player and the controls defined in the skin XML.
Result after doModal(): ``result`` is "cut" (with ``output_path``) or "abort".
"""

from __future__ import annotations

import os
import shutil
import threading
import time

import xbmc
import xbmcgui

from tvcutter import fsutil
from tvcutter.cutdetect import FIRST_KEPT, LAST_KEPT, CutFinder, ThumbDecoder, jump_origin
from tvcutter.editor import END_GUARD, MARK_END, MARK_START, Editor, Effect, PositionTracker
from tvcutter.frames import FrameCache
from tvcutter.keys import KeyBindings
from tvcutter.repeat import audio_envelope, detect_repeat
from tvcutter.seek import KeyframeIndex
from tvcutter.timecode import format_seconds, format_timecode

from . import layout as L
from . import keymap
from .uicache import UiCache
from .common import ADDON, ADDON_ID, ADDON_NAME, ADDON_PATH, KEYS_FILE, log, tr

# Kodi action ids
ACTION_MOVE_LEFT, ACTION_MOVE_RIGHT = 1, 2
ACTION_PREVIOUS_MENU, ACTION_PAUSE, ACTION_STOP = 10, 12, 13
REMOTE_0 = 58  # .. REMOTE_9 = 67
ACTION_PLAYER_PLAY = 79
ACTION_NAV_BACK = 92
ACTION_PLAYER_PLAYPAUSE = 229

TOGGLE_PAUSE = {ACTION_PAUSE, ACTION_PLAYER_PLAY, ACTION_PLAYER_PLAYPAUSE}
# Kodi's own skip actions (e.g. skip buttons on a remote): Kodi seeks by itself
KODI_SKIPS = {20, 21, 22, 23, 76, 77, 78, 14, 15, 97, 98}  # step/big step/small step/next/prev/chapter
CLOSE = {ACTION_PREVIOUS_MENU, ACTION_NAV_BACK, ACTION_STOP}
KEYS_REMOTE, KEYS_NUMBERS = 0, 1        # setting "key_layout"
PAUSED_SEEK_DELAY = 0.25                # s without steps before Kodi follows a paused step


class EditorWindow(xbmcgui.WindowXML):
    """Use ``EditorWindow.create(...)`` then ``doModal()``."""

    @classmethod
    def create(cls, addon_path, recording, title, info, cutlist, store, tools, cache_dir):
        win = cls("script-tvcutter-editor.xml", addon_path, "default", "1080i")
        win.setup(recording, title, info, cutlist, store, tools, cache_dir)
        return win

    def setup(self, recording, title, info, cutlist, store, tools, cache_dir):
        self.recording = recording       # local path
        self.title = title
        self.info = info                 # tvcutter.probe.MediaInfo
        self.store = store
        self.tools = tools               # {"ffmpeg": path, "ffprobe": path}
        self.cache_dir = cache_dir
        self.player = xbmc.Player()
        self.monitor = xbmc.Monitor()
        self.editor = Editor(info.fps, info.duration, cutlist,
                             frame_steps=(_int_setting("frame_step_small", 1),
                                          _int_setting("frame_step_medium", 5),
                                          _int_setting("frame_step_large", 25)),
                             second_steps=(_int_setting("second_step_small", 10),
                                           _int_setting("second_step_medium", 30),
                                           _int_setting("second_step_large", 120)))
        self.keyframes = KeyframeIndex(recording, tools["ffprobe"], info.video_start_time,
                                       info.video_offset)
        self.frames = FrameCache(recording, info.fps, cache_dir, self.keyframes, tools["ffmpeg"])
        self.position = PositionTracker()
        self._pause_mismatch = 0
        self._not_playing = 0
        self._last_good = 0.0            # last position of the recording seen while playing
        self._recording_seen = False     # the recording played once (before: old playback may linger)
        self._foreign = 0                # ticks in a row with another file playing
        self.keys = None                 # _KeyListener, created in its own thread (onInit)
        self._last_focus = 0             # focus as of the previous key (see onAction)
        self._last_raw = 0.0
        self.result = "abort"
        self.output_path = None
        self._closing = False
        self._started = False
        self._wanted_frame = None
        self._frame_event = threading.Event()
        self.key_layout = _int_setting("key_layout", KEYS_REMOTE)
        self.bindings = KeyBindings.load(KEYS_FILE)   # own keys (settings > Assign keys)
        self._dialog_open = False        # Key mapping window open: editor keys are ignored
        self.ui = UiCache(self)          # all control updates go through it (see uicache.py)
        self._paused_seek = None         # (seconds, time) - Kodi follows paused steps lazily
        self._saved_json = None          # last saved cut list (save only on change)
        # keys (GUI thread, keymap notifications) and the background tick change the
        # editor from different threads: one at a time. Never held across a dialog.
        self._lock = threading.RLock()
        # scene cuts (settings > Editor > Scene cuts): snap marks, skip from cut to cut
        self.snap_marks = ADDON.getSettingBool("snap_marks")
        self.snap_range = _int_setting("snap_range", 2)
        self.cut_skipping = ADDON.getSettingBool("cut_skipping")
        self.cuts = self._make_cut_finder() if self.snap_marks or self.cut_skipping else None
        self._snap_requests = []         # marks waiting to be snapped (FIFO)
        self._cut_jump = None            # "previous/next cut" waiting for the scan (_CutJump)
        self._last_cut_jump = None       # (frame, monotonic time) of the last cut jump while playing
        self._cut_event = threading.Event()
        self._strip_busy = False         # the frame strip decodes: background scanning waits

    def _make_cut_finder(self):
        # own keyframe index: KeyframeIndex fills itself lazily and must not be
        # shared with the frame worker's thread
        kf = KeyframeIndex(self.recording, self.tools["ffprobe"], self.info.video_start_time,
                           self.info.video_offset)
        ffmpeg = self.tools["ffmpeg"]
        decode = ThumbDecoder(ffmpeg, self.recording, kf, self.info.fps, nice=10)

        def audio(start, duration):
            return audio_envelope(ffmpeg, self.recording, kf, start, duration, nice=10)
        return CutFinder(self.info.fps, self.editor.last_frame, decode, audio)

    # ----------------------------------------------------------------- lifecycle
    def onInit(self):
        self.ui.reset()
        # remote layout: the focus sits "on the video" (left/right step, OK marks)
        self._set_focus(L.EDIT_FOCUS if self.key_layout == KEYS_REMOTE else L.BUTTON_PLAY)
        self.ui.label(L.TITLE_LABEL, fsutil.safe_text(self.title))
        self.ui.label(L.CUT_LIST_LABEL, tr(32223))
        self.ui.label(L.BUTTON_CUT, tr(32064))
        self.ui.label(L.BUTTON_ABORT, tr(32065))
        self.ui.label(L.BUTTON_KEYS, tr(32220))
        self._set_paused_view(False)
        self._update_buttons()
        self._update_cut_list()
        if not self._started:
            self._started = True
            # always: player keys must never reach Kodi (they would act on whatever
            # Kodi plays behind the editor); number keys depending on the setting
            keymap.install(ADDON_ID, digits=ADDON.getSettingBool("block_jump_to_time"),
                           custom=self.bindings.entries())
            self._play()
            threading.Thread(target=self._key_thread, daemon=True).start()
            threading.Thread(target=self._ticker, daemon=True).start()
            threading.Thread(target=self._frame_worker, daemon=True).start()
            threading.Thread(target=self._cut_worker, daemon=True).start()
        self._refresh()

    def _play(self, start: float = 0.0):
        """Play windowed inside the videowindow control (never fullscreen).

        The recording is the only item of a fresh video playlist: when it ends (a
        skip past the end, ...) Kodi has nothing to continue with. Played as a single
        file, Kodi went on with its current playlist - e.g. the music that played
        before the editor was opened - behind the editor."""
        self.position.reset()
        path = fsutil.safe_text(self.recording)
        item = xbmcgui.ListItem(path=path)
        if start > 0:
            item.setProperty("StartOffset", f"{start:.3f}")
        playlist = xbmc.PlayList(xbmc.PLAYLIST_VIDEO)
        playlist.clear()
        playlist.add(path, item)
        self.player.play(playlist, windowed=True)

    def close(self):
        self._closing = True
        self._frame_event.set()
        self._cut_event.set()
        keymap.remove()
        super().close()

    def cleanup(self):
        shutil.rmtree(fsutil.os_path(self.cache_dir), ignore_errors=True)

    # ----------------------------------------------------------------- input
    def onAction(self, action):
        aid = action.getId()
        log(f"action {aid}", xbmc.LOGDEBUG)
        if aid in TOGGLE_PAUSE or aid == ACTION_STOP or aid in KODI_SKIPS:
            # player keys normally come through the keymap (key_command); this one
            # reached Kodi as well (unknown key name / long press / own keymap / mouse)
            log(f"player action {aid} reached Kodi too (key not in TV Cutter's keymap? "
                f"Kodi debug log 'OnKey' shows its name)", xbmc.LOGWARNING)
        # Kodi moves the focus *before* the add-on gets the key: "left" on the Cut button
        # arrives with the focus already on the video. Only a key pressed while the
        # focus was on the video before (as of the previous key) is an editing key.
        focus = self._focus()
        came_from, self._last_focus = self._last_focus, focus
        on_video = focus == L.EDIT_FOCUS
        if aid in (ACTION_PREVIOUS_MENU, ACTION_NAV_BACK) and self.key_layout == KEYS_REMOTE and not on_video:
            self._set_focus(L.EDIT_FOCUS)   # back from the cut list / buttons to the video
            return
        if aid in CLOSE:
            self._abort()
            return
        if aid in (ACTION_MOVE_LEFT, ACTION_MOVE_RIGHT):
            # on the buttons/cut list the arrows navigate (Kodi did that already)
            if on_video and came_from == L.EDIT_FOCUS:
                self.digit(1 if aid == ACTION_MOVE_LEFT else 3)
            return
        if aid in KODI_SKIPS:
            self.position.allow_jumps(2.0)  # the user asked Kodi to jump - accept it
            return
        if REMOTE_0 <= aid <= REMOTE_0 + 9:
            self.digit(aid - REMOTE_0)
        elif aid in TOGGLE_PAUSE:
            self._toggle_pause()

    def _set_focus(self, control_id: int):
        self.setFocusId(control_id)
        self._last_focus = control_id

    def _key_thread(self):
        """Keymap notifications are delivered to the thread that created the Monitor.
        The main thread blocks while a dialog (save? / naming ...) is open; keys
        pressed meanwhile would be queued and carried out after the dialog closed.
        In its own thread the listener sees them at once - and that a dialog is open."""
        self.keys = _KeyListener(self)
        while not self._closing and not self.keys.waitForAbort(0.1):
            pass

    def _focus(self) -> int:
        try:
            return self.getFocusId()
        except RuntimeError:   # no control has the focus
            return 0

    def digit(self, d: int):
        """Number key - from onAction (no keymap) or from the keymap notification."""
        with self._lock:
            if self._closing:
                return
            self._cut_jump = None        # any other key cancels a cut jump still searching
            if self.editor.paused:
                # frame keys work on the editor's frame: never wait for Kodi's player
                t = self.editor.frame_time(self.editor.frame)
            else:
                if not self._wait_for_player():
                    return
                t = self._player_time()
            self._apply(self.editor.number(d, t))

    # player keys from the keymap -> editor (forward/rewind/skip = the 6/4/9/7 steps)
    KEY_DIGITS = {"forward": 6, "rewind": 4, "next": 9, "prev": 7}

    # a dialog that takes the keys (save? / naming / ...). Named explicitly:
    # System.HasModalDialog is false for add-on dialogs (measured, Kodi 21), and
    # Kodi's loading spinner (slow seeks, external HDD) must not block the keys.
    DIALOG_IN_FRONT = " | ".join(f"Window.IsVisible({w})" for w in (
        "yesnodialog", "selectdialog", "virtualkeyboard", "numericinput", "okdialog",
        "contextmenu", "progressdialog", "textviewer"))

    def key_command(self, command: str):
        """A key from the temporary keymap (Kodi itself never sees it)."""
        if self._closing:
            return
        if self._dialog_open or xbmc.getCondVisibility(self.DIALOG_IN_FRONT):
            log(f"key {command} ignored: a dialog is in front", xbmc.LOGDEBUG)
            return
        log(f"key {command}", xbmc.LOGDEBUG)
        if command.startswith("key") and command[3:].isdigit():
            self.digit(int(command[3:]))
        elif command == "stop":
            self._abort()
        elif command == "pause":
            self._toggle_pause()          # exactly what the on-screen play/pause button does
        elif command in ("prevcut", "nextcut"):
            self.cut_skip(-1 if command == "prevcut" else 1)
        elif command in self.KEY_DIGITS:
            self.digit(self.KEY_DIGITS[command])

    def _wait_for_player(self, timeout_ms: int = 1000) -> bool:
        """Kodi briefly reports 'not playing' while it seeks; don't drop keys then."""
        for _ in range(timeout_ms // 50):
            if self.player.isPlayingVideo():
                return True
            xbmc.sleep(50)
        return self.player.isPlayingVideo()

    def onClick(self, control_id):
        if control_id == L.EDIT_FOCUS:
            self.digit(5)              # OK "on the video" = mark (like 5)
        elif control_id == L.BUTTON_PLAY:
            self._toggle_pause()
        elif control_id == L.BUTTON_CUT:
            self._cut()
        elif control_id == L.BUTTON_ABORT:
            self._abort()
        elif control_id == L.BUTTON_KEYS:
            self._show_key_mapping()
        elif control_id == L.CUT_LIST:
            self._cut_list_clicked(self.ui.control(L.CUT_LIST).getSelectedPosition())

    def _show_key_mapping(self):
        """The Key mapping window; "Change keys..." there runs the Assign keys list here,
        and the new keys work at once."""
        from .key_mapping import KeyMappingDialog
        dialog = KeyMappingDialog("script-tvcutter-keymapping.xml", ADDON_PATH, "default", "1080i")
        dialog.bindings = self.bindings
        dialog.remote_layout = self.key_layout == KEYS_REMOTE
        dialog.on_change = self._change_keys
        self._dialog_open = True       # keys from the editor's keymap: not for the editor now
        try:
            dialog.doModal()
        finally:
            self._dialog_open = False
            del dialog

    def _change_keys(self) -> KeyBindings:
        from . import keys_dialog
        keys_dialog.run()
        self.bindings = KeyBindings.load(KEYS_FILE)
        keymap.install(ADDON_ID, digits=ADDON.getSettingBool("block_jump_to_time"),
                       custom=self.bindings.entries())
        log(f"own keys changed in the editor: {self.bindings.entries()}")
        return self.bindings

    # ----------------------------------------------------------------- workflow buttons
    def _abort(self):
        if xbmcgui.Dialog().yesno(ADDON_NAME, tr(32066)):
            self._save(force=True)
        else:
            self.store.delete(self.recording)
        self.result = "abort"
        self.close()

    def _cut(self):
        ed = self.editor
        if ed.cutlist.pending_start is not None:  # open cut -> until the end of the file
            ed.cutlist.cut_to_end(ed.cutlist.pending_start)
            ed.cutlist.pending_start = None
            self.ui.label(L.STATUS_LABEL, "")
            self._update_cut_list()
            self._refresh()
        if not ed.cutlist.cuts:
            self.ui.label(L.STATUS_LABEL, tr(32069))
            return
        self._save()
        from .naming_dialog import choose_output
        path = choose_output(self.recording, self.title)
        if not path:
            return  # cancelled: stay in the editor
        self.output_path = path
        self.result = "cut"
        self.close()

    def _cut_list_clicked(self, index):
        ed = self.editor
        cuts = ed.cutlist.cuts
        if index < 0 or index > len(cuts):
            return
        if index == len(cuts):  # the open (pending) cut
            if ed.cutlist.pending_start is not None:
                self._goto_paused(max(0, ed.time_frame(ed.cutlist.pending_start) - 1))
            return
        c = cuts[index]
        choice = xbmcgui.Dialog().select(self._cut_label(index, c),
                                         [tr(32071), tr(32072), tr(32018)])
        if choice == 0:
            self._goto_paused(max(0, ed.time_frame(c.start) - 1))
        elif choice == 1 and c.end is not None:
            self._goto_paused(max(0, min(ed.last_frame, ed.time_frame(c.end) - 1)))   # bar at the cut
        elif choice == 2:
            ed.cutlist.remove_at(index)
            self._save()
            self._update_cut_list()
            if ed.paused:
                self._request_frame(ed.frame)
            self._refresh()

    # ----------------------------------------------------------------- effects
    def _apply(self, effects):
        for e in effects:
            if e.kind == "seek":
                if self.editor.paused:
                    # paused, the exact frame image covers Kodi's picture: let Kodi
                    # follow only once the user stops stepping (seeks cost CPU and
                    # disk that the frame decoding needs)
                    self._paused_seek = (e.seconds, time.monotonic())
                else:
                    self._paused_seek = None
                    self._seek(e.seconds)
            elif e.kind == "pause":
                self._player_pause(True)
                self._set_paused_view(True)
            elif e.kind == "resume":
                self._set_paused_view(False)
                self._player_pause(False)
            elif e.kind == "toggle_pause":
                self._toggle_pause()
            elif e.kind == "show_frame":
                self._request_frame(e.frame)
            elif e.kind == "notify":
                self._notify(e)
                self._update_cut_list()
                if self.editor.paused:
                    self._request_frame(self.editor.frame)  # update red boxes
                if e.text == "start" and self._snapping():
                    self._request_snap(MARK_START, e.frame + 1)
            elif e.kind == "cut_completed":
                self._save()
                repeat = ADDON.getSettingBool("detect_repeat") and e.cut.start > 0 and e.cut.end is not None
                if self._snapping() and e.cut.end is not None:
                    # snap first: the repeat detection then starts from the snapped end
                    end = self.editor.time_frame(e.cut.end)
                    self._request_snap(MARK_END, end, repeat=repeat)
                elif repeat:
                    threading.Thread(target=self._detect_repeat, args=(e.cut,), daemon=True).start()
        self._save()
        self._update_buttons()
        self._refresh()

    def _toggle_pause(self):
        with self._lock:
            self._toggle_pause_locked()

    def _toggle_pause_locked(self):
        self._cut_jump = None
        if self.editor.paused:
            log(f"resume at frame {self.editor.frame}")
            self._apply(self.editor.resume())
        else:
            self._player_pause(True)
            t = self._player_time()
            log(f"pause: kodi time {self._last_raw:.3f}, used {t:.3f} "
                f"(seek pending: {self.position.pending})")
            self._apply(self.editor.pause(t))

    def _notify(self, e):
        fps = self.info.fps
        texts = {"start": tr(32001).format(format_timecode(e.frame, fps)),
                 "end": tr(32002).format(format_timecode(e.frame, fps), len(self.editor.cutlist.cuts)),
                 "invalid": tr(32007), "undone": tr(32003), "nothing": tr(32004),
                 "moved_back": tr(32207).format(format_timecode(e.frame, fps))}
        self.ui.label(L.STATUS_LABEL, texts.get(e.text, e.text))

    # ----------------------------------------------------------------- player helpers
    def _seek(self, seconds: float):
        log(f"seek to {seconds:.3f}", xbmc.LOGDEBUG)
        self.position.seek(seconds)
        self.player.seekTime(seconds)

    def _player_time(self) -> float:
        if not (self.player.isPlayingVideo() and self._playing_recording()):
            # not (yet) our recording - e.g. the music that played before the editor
            # opened: its time must not become the editor's position
            return self._last_good if not self.editor.paused else self.editor.frame_time(self.editor.frame)
        try:
            raw = self.player.getTime()
        except RuntimeError:
            raw = 0.0
        self._last_raw = raw
        t = self.position.position(raw, playing=not self.editor.paused)
        if self.position.unexpected_jump:
            # Kodi jumped by itself (e.g. its "jump to time" input: digits + pause key)
            self.position.unexpected_jump = False
            log(f"ignoring unexpected Kodi jump to {raw:.2f}s, staying at {t:.2f}s", xbmc.LOGWARNING)
            if not self.editor.paused:
                self._seek(t)
        return t

    def _player_pause(self, paused: bool):
        if bool(xbmc.getCondVisibility("Player.Paused")) != paused:
            self.player.pause()

    def _goto_paused(self, frame):
        if not self.editor.paused:
            self._player_pause(True)
            self.editor.paused = True
            self._set_paused_view(True)
        self._apply(self.editor.goto_frame(frame))

    # ----------------------------------------------------------------- frame strip
    def _set_paused_view(self, paused: bool):
        for cid in L.PAUSED_ONLY:
            self.ui.visible(cid, paused)
        if not paused:
            for i in range(L.STRIP_COUNT):
                self.ui.visible(L.THUMB_CUT_BASE + i, False)

    def _request_frame(self, frame: int):
        self._wanted_frame = frame
        self._frame_event.set()

    def _frame_worker(self):
        """Background thread: fill the strip for the wanted frame piece by piece,
        then preload frames around it. Key handling never waits for this; a new
        request cancels work that would not help it."""
        last = None
        while not self._closing and not self.monitor.abortRequested():
            self._frame_event.wait(0.5)
            self._frame_event.clear()
            frame = self._wanted_frame
            if frame is None or self._closing or not self.editor.paused:
                continue
            direction = 0 if last is None else (frame > last) - (frame < last)
            last = frame
            try:
                if self._load_strip(frame) and not self._frame_event.is_set():
                    self._prefetch(frame, direction)
            except Exception as ex:  # ffmpeg errors must not kill the UI
                log(f"frame extraction failed: {ex}", xbmc.LOGERROR)
                self._set_loading(False)

    def _strip_bounds(self, frame: int) -> tuple[int, int]:
        half = L.STRIP_COUNT // 2
        return frame - half, frame + half

    def _load_strip(self, frame: int) -> bool:
        """Show the strip for *frame*; decode its missing frames, each shown as soon
        as it is ready. False: cancelled because the user moved elsewhere."""
        self._show_strip(frame)
        lo, hi = self._strip_bounds(frame)
        missing = self.frames.missing(lo, min(hi, self.editor.last_frame))
        if not missing:
            return True
        self._strip_busy = True
        try:
            return self._decode_strip(missing)
        finally:
            self._strip_busy = False

    def _decode_strip(self, missing) -> bool:
        first, last = missing[0], missing[-1]

        def moved_away():
            if self._closing or not self.editor.paused:
                return True
            w_lo, w_hi = self._strip_bounds(self._wanted_frame)
            return w_hi < first or w_lo > last   # the new strip needs none of these frames

        done = self.frames.decode(first, last - first + 1, on_frame=self._frame_ready, cancelled=moved_away)
        if self.frames.has(self._wanted_frame):
            self._set_loading(False)
        return done

    def _prefetch(self, frame: int, direction: int):
        """Preload frames around *frame*, mostly in the stepping direction, while the
        user does nothing new (any new request cancels it)."""
        before, after = (10, 60) if direction > 0 else (60, 10) if direction < 0 else (30, 40)
        missing = self.frames.missing(frame - before, min(frame + after, self.editor.last_frame))
        runs = []   # contiguous ranges, small gaps merged
        for f in missing:
            if runs and f - runs[-1][1] <= 4:
                runs[-1][1] = f
            else:
                runs.append([f, f])

        def order(run):   # stepping direction first, then nearest first
            ahead = run[0] > frame
            preferred = ahead if direction > 0 else not ahead if direction < 0 else True
            return (not preferred, run[0] - frame if ahead else frame - run[1])

        runs.sort(key=order)

        def interrupted():
            return self._frame_event.is_set() or self._closing or not self.editor.paused

        for first, last in runs:
            if interrupted() or not self.frames.decode(first, last - first + 1, on_frame=self._frame_ready,
                                                       cancelled=interrupted, nice=self.frames.nice + 5):
                return

    def _frame_ready(self, f: int, path: str):
        """A frame file is complete: show it if it belongs to the current strip."""
        wanted = self._wanted_frame
        if wanted is None or not self.editor.paused:
            return
        lo, hi = self._strip_bounds(wanted)
        if lo <= f <= hi:
            self.ui.image(L.THUMB_BASE + f - lo, path)
        if f == wanted:
            self.ui.image(L.BIG_IMAGE, path)
            self._set_loading(False)

    def _show_strip(self, frame: int):
        """Strip for *frame* right away: cached frames, empty slots for the rest
        (they fill in as they are decoded). Without the exact frame, Kodi's own
        picture shows through the empty big image."""
        lo, _ = self._strip_bounds(frame)
        fps, last = self.info.fps, self.editor.last_frame
        for i in range(L.STRIP_COUNT):
            f = lo + i
            inside = 0 <= f <= last
            self.ui.image(L.THUMB_BASE + i, self.frames.path(f) if inside and self.frames.has(f) else "")
            # red box only for frames inside a complete cut (start and end set)
            self.ui.visible(L.THUMB_CUT_BASE + i, inside and self.editor.is_removed(f))
            self.ui.label(L.THUMB_LABEL_BASE + i, format_timecode(f, fps)[3:] if inside else "")
        ready = self.frames.has(frame)
        self.ui.image(L.BIG_IMAGE, self.frames.path(frame) if ready else "")
        self._set_loading(not ready)

    def _set_loading(self, loading: bool):
        if loading:
            self.ui.label(L.STATUS_LABEL, tr(32041))
        elif self.ui.get(L.STATUS_LABEL, "label") == tr(32041):
            self.ui.label(L.STATUS_LABEL, "")   # only clear our own message

    # ----------------------------------------------------------------- background loop
    def _ticker(self):
        while not self._closing and not self.monitor.waitForAbort(0.3):
            if not self._closing:
                try:
                    with self._lock:
                        self._tick()
                except Exception as e:   # the loop must survive: it guards the playback
                    log(f"editor tick failed: {e!r}", xbmc.LOGERROR)

    def _tick(self):
        """One iteration of the background loop (every 0.3 s)."""
        keymap.heartbeat()
        if xbmc.getCondVisibility("Window.IsActive(fullscreenvideo)"):
            # Tab or a click on the video switched to Kodi's fullscreen player, where the
            # editor gets no keys -> go straight back to the windowed editor.
            log("fullscreen video detected - returning to the editor")
            xbmc.executebuiltin("Action(FullScreen)")
            return
        foreign = self._recording_seen and self.player.isPlaying() and not self._playing_recording()
        self._foreign = self._foreign + 1 if foreign else 0
        if self._foreign >= 3:
            # another file has been playing for ~1 s (started by a remote app via
            # JSON-RPC, ...): the editor only ever shows its recording. (Not on the first
            # sight: while seeking, Kodi briefly reports odd states for the recording.)
            log(f"foreign playback behind the editor ({self._playing_file()}) - back to the recording",
                xbmc.LOGWARNING)
            self._foreign = self._not_playing = 0
            self._recover_playback(at=self.editor.frame_time(self.editor.frame) if self.editor.paused
                                   else self._last_good)
            return
        if foreign:
            return
        if not self.player.isPlayingVideo():
            # Kodi reports "not playing" for a moment while seeking: only a stop that
            # lasts ~1 s is real (e.g. the end of the file was reached anyway)
            self._not_playing += 1
            if self._not_playing >= 3 and not self.monitor.abortRequested():
                self._not_playing = 0
                self._recover_playback()
            return
        self._not_playing = 0
        if not self._recording_seen and self._playing_recording():
            self._recording_seen = True
        self._reconcile_pause()
        if self.editor.paused:
            pending = self._paused_seek
            if pending and time.monotonic() - pending[1] >= PAUSED_SEEK_DELAY:
                self._paused_seek = None
                # Kodi's picture only (resume seeks exactly) - not a tracked seek: paused,
                # nobody reads the position, a tracked seek would stay "pending" and
                # switch off the pause correction above
                self.player.seekTime(pending[0])
            return
        t = self._player_time()
        self._last_good = t
        if t >= self.info.duration - END_GUARD:
            # never let the movie end: stop on the last frames instead
            self._player_pause(True)
            self._apply(self.editor.pause(min(t, self.info.duration - END_GUARD)))
            return
        self._refresh()

    def _playing_file(self) -> str | None:
        try:
            return self.player.getPlayingFile()
        except RuntimeError:
            return None

    def _playing_recording(self) -> bool:
        playing = self._playing_file()
        if not playing:
            return True   # between files - decided by the "not playing" check
        return os.path.basename(playing.rstrip("/")) == os.path.basename(fsutil.safe_text(self.recording))

    def _reconcile_pause(self):
        """The editor's pause state is authoritative. A single check at key press time
        can be fooled by Kodi's transient state during a seek; a mismatch that lasts
        two ticks (0.6 s) without a pending seek is corrected here."""
        kodi_paused = bool(xbmc.getCondVisibility("Player.Paused"))
        if kodi_paused == self.editor.paused or self.position.pending:
            self._pause_mismatch = 0
            return
        self._pause_mismatch += 1
        if self._pause_mismatch >= 2:
            self._pause_mismatch = 0
            log(f"pause state mismatch (Kodi paused={kodi_paused}) - correcting", xbmc.LOGWARNING)
            self.player.pause()

    def _recover_playback(self, at: float | None = None):
        """Playback stopped or was replaced although the editor is open: restart the
        recording windowed at *at* (default: the paused frame, else near the end -
        it ran out) and pause there."""
        if self._closing:
            return
        last = self.info.duration - END_GUARD - 1
        if at is None:
            at = self.editor.frame_time(self.editor.frame) if self.editor.paused else last
        target = min(at, last)
        log(f"playback stopped - restarting at {target:.2f}s")
        self._play(max(0.0, target))
        for _ in range(50):
            if self.player.isPlayingVideo() or self._closing:
                break
            xbmc.sleep(100)
        if self.player.isPlayingVideo():
            self._player_pause(True)
            self._apply(self.editor.pause(max(0.0, target)))

    def _refresh(self):
        ed, fps = self.editor, self.info.fps
        # paused, the position is the editor's frame: no need to ask Kodi's player
        t = ed.frame_time(ed.frame) if ed.paused else self._player_time()
        frame = ed.current_frame(t)
        mode = tr(32042) if ed.paused else tr(32043)
        self.ui.label(L.INFO_LABEL,
                      f"{format_timecode(frame, fps)}  /  {format_seconds(self.info.duration)}   {mode}")
        # invisible, for devtools (frame number no longer shown)
        self.ui.label(L.STATE_LABEL, f"frame {frame} {'PAUSED' if ed.paused else 'PLAYING'}")
        ranges, pos = ed.timeline(L.TIMELINE_W, t)
        for i in range(L.MAX_TIMELINE_CUTS):
            cid = L.TIMELINE_CUT_BASE + i
            if i < len(ranges):
                x0, x1 = ranges[i]
                self.ui.position(cid, L.TIMELINE_LEFT + x0, L.TIMELINE_TOP)
                self.ui.width(cid, max(2, x1 - x0))
                self.ui.visible(cid, True)
            else:
                self.ui.visible(cid, False)
        if ed.cutlist.pending_start is not None and self.info.duration > 0:
            x = int(ed.cutlist.pending_start / self.info.duration * L.TIMELINE_W)
            self.ui.position(L.TIMELINE_PENDING, L.TIMELINE_LEFT + x, L.TIMELINE_TOP - 6)
            self.ui.visible(L.TIMELINE_PENDING, True)
        else:
            self.ui.visible(L.TIMELINE_PENDING, False)
        self.ui.position(L.TIMELINE_POS, L.TIMELINE_LEFT + pos, L.TIMELINE_TOP - 8)

    def _update_buttons(self):
        self.ui.label(L.BUTTON_PLAY, tr(32061) if self.editor.paused else tr(32060))

    # ----------------------------------------------------------------- cut list
    def _cut_label(self, index, c):
        ed, fps = self.editor, self.info.fps
        last_kept = format_timecode(ed.time_frame(c.start) - 1, fps) if c.start > 0 else tr(32250)
        first_kept = format_timecode(ed.time_frame(c.end), fps) if c.end is not None else tr(32251)
        return f"{index + 1}.  {last_kept}  >>  {first_kept}"

    def _update_cut_list(self):
        ed = self.editor
        items = []
        for i, c in enumerate(ed.cutlist.cuts):
            length = c.end_or(self.info.duration) - c.start
            items.append(xbmcgui.ListItem(self._cut_label(i, c), format_seconds(length)))
        if ed.cutlist.pending_start is not None:
            start = ed.cutlist.pending_start
            last_kept = format_timecode(ed.time_frame(start) - 1, self.info.fps) if start > 0 else tr(32250)
            items.append(xbmcgui.ListItem(f"{len(items) + 1}.  {last_kept}  >>  ...", tr(32073)))
        ctl = self.ui.control(L.CUT_LIST)
        ctl.reset()
        ctl.addItems(items)

    # ----------------------------------------------------------------- repeat detection
    def _detect_repeat(self, cut):
        previous = self.ui.get(L.STATUS_LABEL, "label", "")
        self.ui.label(L.STATUS_LABEL, tr(32046))
        try:
            result = detect_repeat(self.tools["ffmpeg"], self.recording, self.info.fps,
                                   self.keyframes, cut.start, cut.end,
                                   search_seconds=_int_setting("repeat_search_seconds", 180))
        except Exception as ex:
            log(f"repeat detection failed: {ex}", xbmc.LOGERROR)
            result = None
        if self.ui.get(L.STATUS_LABEL, "label") == tr(32046):
            self.ui.label(L.STATUS_LABEL, previous)
        if result is None or self._closing:
            return
        new_end = self.editor.frame_time(result.new_end_frame)
        if cut not in self.editor.cutlist.cuts:
            return  # user changed the cut meanwhile
        msg = tr(32047).format(int(round(result.repeat_seconds)),
                               format_timecode(result.new_end_frame, self.info.fps))
        if self._ask(msg):
            self.editor.set_cut_end(cut, new_end)
            self._save()
            self._update_cut_list()
            self._goto_paused(result.new_end_frame - 1)   # cut bar before the first new frame

    # ----------------------------------------------------------------- scene cuts
    def _snapping(self) -> bool:
        return self.snap_marks and self.cuts is not None

    def _request_snap(self, kind, boundary, repeat=False):
        """Look for a scene cut near the mark at *boundary* (see Editor.move_mark) in
        the background; *repeat*: run the repeat detection afterwards."""
        self._snap_requests.append(_SnapRequest(kind, boundary, repeat))
        self._cut_event.set()

    def cut_skip(self, direction: int):
        """Previous (-1) / next (+1) scene cut. Paused: exactly that frame; playing:
        Kodi seeks there and plays on. A cut not scanned yet is searched in the
        background; the jump follows unless another key comes first."""
        with self._lock:
            if self._closing:
                return
            if not self.cut_skipping or self.cuts is None:
                self.ui.label(L.STATUS_LABEL, tr(32210))
                return
            pending = self._cut_jump
            if pending is not None:
                if pending.direction == direction:
                    pending.count += 1          # pressed again while searching: one cut further
                    return
                self._cut_jump = None           # the other direction: start over
            ed = self.editor
            # the cut bar lies after the current frame: a cut there is neither the
            # previous nor the next one
            if ed.paused:
                bar = ed.frame + 1
            else:
                if not self._wait_for_player():
                    return
                bar = jump_origin(ed.time_frame(self._player_time()) + 1, direction, self._last_cut_jump,
                                  time.monotonic())
            stop, done = self.cuts.index.next_stop(bar, direction, self.cuts.jump_limit)
            if done:
                self._go_to_cut(stop)
                return
            self._cut_jump = _CutJump(direction, bar)
            self.ui.label(L.STATUS_LABEL, tr(32208))
        self._cut_event.set()

    def _go_to_cut(self, stop):
        """(lock held) Show / play the scene cut *stop* (None: there is none): the
        frame before it, so the cut bar lies on the cut."""
        if self.ui.get(L.STATUS_LABEL, "label") == tr(32208):
            self.ui.label(L.STATUS_LABEL, "")
        if stop is None:
            self.ui.label(L.STATUS_LABEL, tr(32209))
            return
        ed = self.editor
        if ed.paused:
            self._apply(ed.goto_frame(stop - 1))
        else:
            self._last_cut_jump = (stop, time.monotonic())
            self._apply([Effect("seek", seconds=ed.frame_time(stop - 1))])

    def _cut_worker(self):
        """Background thread: snap new marks to the scene cut near them, find the
        cut a "previous/next cut" key waits for, and (cut skipping) keep the cuts
        around the position known. Keys never wait for it."""
        while not self._closing and not self.monitor.abortRequested():
            self._cut_event.wait(0.3)
            self._cut_event.clear()
            if self._closing or self.cuts is None:
                continue
            try:
                busy = self._cut_work()
            except Exception as ex:  # ffmpeg errors must not kill the editor
                log(f"scene cut detection failed: {ex!r}", xbmc.LOGERROR)
                busy = False
            err, self.cuts.last_error = self.cuts.last_error, None
            if err is not None:
                log(f"scene cut scan skipped a part: {err}", xbmc.LOGWARNING)
            if busy:
                self._cut_event.set()           # more to do: no pause

    def _cut_interrupted(self) -> bool:
        return self._closing or bool(self._snap_requests) or self._cut_jump is not None

    def _cut_work(self) -> bool:
        """One piece of work, most urgent first. False: nothing to do."""
        if self._snap_requests:
            self._do_snap(self._snap_requests.pop(0))
            return True
        jump = self._cut_jump
        if jump is not None:
            self._do_cut_jump(jump)
            return True
        if not self.cut_skipping or self._strip_busy:
            return False
        ed = self.editor
        bar = (ed.frame if ed.paused else ed.time_frame(self._last_good)) + 1
        return self.cuts.prefetch_step(bar, cancelled=self._cut_interrupted)

    def _do_snap(self, req):
        """Look for a scene cut near the mark; if there is one, ask whether the mark
        should move there (never while holding the lock: the dialog waits for the user)."""
        kind = LAST_KEPT if req.kind == MARK_START else FIRST_KEPT
        radius = int(round(self.snap_range * self.info.fps))
        snap = self.cuts.refine(req.boundary, kind, radius, cancelled=lambda: self._closing)
        target = None
        if snap is not None and snap.boundary != req.boundary and not self._closing:
            fps = self.info.fps
            log(f"scene cut for mark {req.kind} at boundary {req.boundary}: {snap.boundary} "
                f"(score {snap.score:.2f}, next best {snap.second:.2f})")
            question = tr(32206).format(f"{snap.boundary - req.boundary:+d}",
                                        format_timecode(snap.boundary - 1, fps), format_timecode(snap.boundary, fps))
            if self._ask(question):
                target = snap.boundary
        cut = None
        with self._lock:
            if self._closing:
                return
            ed = self.editor
            boundary = req.boundary
            if target is not None and ed.move_mark(req.kind, req.boundary, target):
                boundary = target
                self._save()
                self._update_cut_list()
                self._goto_paused(target - 1)                  # the cut bar on the cut
                self.ui.label(L.STATUS_LABEL, tr(32211).format(format_timecode(target - 1, self.info.fps),
                                                               format_timecode(target, self.info.fps)))
                self._refresh()
            if req.repeat:
                cut = ed.find_cut(MARK_END, boundary)
        if cut is not None:
            threading.Thread(target=self._detect_repeat, args=(cut,), daemon=True).start()

    def _do_cut_jump(self, jump):
        frame = jump.origin

        def cancelled():
            return self._closing or self._cut_jump is not jump

        while True:
            stop = self.cuts.find_stop(frame, jump.direction, cancelled=cancelled)
            with self._lock:
                if self._cut_jump is not jump:
                    return                              # another key came first
                if stop is not None and jump.count > 1:
                    jump.count -= 1                     # pressed several times: go on from there
                    frame = stop
                    continue
                self._cut_jump = None
                self._go_to_cut(stop)
                return

    def _ask(self, question: str) -> bool:
        """Yes/no question from a background job. The focus goes back to the video
        afterwards if it was there (remote layout: the next OK must mark again)."""
        focus = self._focus()
        answer = xbmcgui.Dialog().yesno(ADDON_NAME, question)
        if focus == L.EDIT_FOCUS and self._focus() != L.EDIT_FOCUS and not self._closing:
            log(f"focus moved to {self._focus()} by the question - back to the video")
            self._set_focus(L.EDIT_FOCUS)
        return answer

    def _save(self, force: bool = False):
        data = self.editor.cutlist.to_json()
        if force or data != self._saved_json:   # not on every frame step (SD card)
            self.store.save(self.recording, self.editor.cutlist)
            self._saved_json = data


class _SnapRequest:
    def __init__(self, kind, boundary, repeat):
        self.kind, self.boundary, self.repeat = kind, boundary, repeat


class _CutJump:
    def __init__(self, direction, origin):
        self.direction, self.origin, self.count = direction, origin, 1


def _int_setting(key, default):
    try:
        value = ADDON.getSettingInt(key)
        return value if value > 0 else default
    except Exception:
        return default


class _KeyListener(xbmc.Monitor):
    """Receives the keymap's NotifyAll(script.tvcutter,keyN) messages."""

    def __init__(self, window):
        super().__init__()
        self.window = window

    def onNotification(self, sender, method, data):
        if sender != ADDON_ID or not method.startswith("Other."):
            return
        command = method[len("Other."):]
        if command in keymap.COMMANDS or (command.startswith("key") and command[3:].isdigit()):
            self.window.key_command(command)
