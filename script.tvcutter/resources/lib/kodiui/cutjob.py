"""One cut job, shared by the two modes of the setting "Cut and copy":

* background (0): default.py hands the job to the service (service.py), which
  runs it with Kodi's small progress bar in the corner - Kodi stays usable;
* foreground (1): default.py runs it itself in Kodi's progress window with a
  Cancel button (``run_foreground``).

Steps: cut (frame-exact smart cut, falling back to the keyframe cut) -> copy
into a network folder if the output is on a share (vfs.py) -> ask whether to
delete the original recording. Kodi's idle shutdown is blocked meanwhile: the
box would otherwise power off in the middle of a 20-minute copy.
"""

from __future__ import annotations

import json
import os
import time
from contextlib import contextmanager

import xbmc
import xbmcaddon
import xbmcgui

from tvcutter import fsutil
from tvcutter.cutlist import CutList
from tvcutter.ffmpeg import Cancelled, build_copy_plan, run_plan
from tvcutter.probe import probe
from tvcutter.seek import KeyframeIndex
from tvcutter.smartcut import SmartCutter
from tvcutter.sources import PathMapping, tvh_fetch_finished, tvh_find, tvh_remove
from tvcutter.store import CutListStore, cut_output_path

from . import vfs
from .common import ADDON_NAME, PROFILE, find_tool, log, tr

BACKGROUND, FOREGROUND = 0, 1
DONE, FAILED, CANCELLED = "done", "failed", "cancelled"
KEPT_LOCAL, COPY_CANCELLED = "kept_local", "copy_cancelled"   # the movie stays next to the recording


def settings():
    """Current settings - the service's long-lived Addon object may hold old values."""
    return xbmcaddon.Addon()


def foreground() -> bool:
    return settings().getSettingInt("run_mode") == FOREGROUND


def target_of(job: dict) -> str:
    return vfs.resolve(job.get("output") or cut_output_path(job["recording"]))


def movie_name(job: dict) -> str:
    return fsutil.safe_text(os.path.splitext(target_of(job).rstrip("/").rsplit("/", 1)[-1])[0])


# ------------------------------------------------------------------ keep Kodi awake
@contextmanager
def keep_awake(screensaver: bool = False):
    """No idle shutdown (and optionally no screensaver) while the block runs. An
    idle-shutdown block the user set in Kodi's power menu is left as it was."""
    was_inhibited = xbmc.getCondVisibility("System.IdleShutdownInhibited")
    if not was_inhibited:
        xbmc.executebuiltin("InhibitIdleShutdown(true)")
    if screensaver:
        xbmc.executebuiltin("InhibitScreensaver(true)")
    try:
        yield
    finally:
        if not was_inhibited:
            xbmc.executebuiltin("InhibitIdleShutdown(false)")
        if screensaver:
            xbmc.executebuiltin("InhibitScreensaver(false)")


# ------------------------------------------------------------------ progress text
def remaining(elapsed: float, fraction: float) -> str:
    """'about 12 min left' from the time a step took so far ('' while too early to say)."""
    if fraction < 0.02 or elapsed < 10:
        return ""
    left = elapsed * (1 - fraction) / fraction
    return tr(32026) if left < 60 else tr(32025).format(int(round(left / 60)))


class Steps:
    """'Copying to the network folder (2/2): 45 %, about 12 min left'."""

    def __init__(self, count: int, clock=time.monotonic):
        self.count, self.clock = count, clock
        self.number, self.label, self.started = 0, "", clock()

    def begin(self, label: str) -> None:
        self.number += 1
        self.label, self.started = label, self.clock()

    def text(self, fraction: float) -> str:
        head = f"{self.label} ({self.number}/{self.count})" if self.count > 1 else self.label
        text = f"{head}: {int(fraction * 100)} %"
        eta = remaining(self.clock() - self.started, fraction)
        return f"{text}, {eta}" if eta else text


# ------------------------------------------------------------------ the job
def run(job: dict, show, should_cancel, screensaver: bool = False) -> str:
    """Cut (and copy) *job*; ``show(percent, text)`` displays the progress.
    Returns DONE, FAILED, CANCELLED, KEPT_LOCAL or COPY_CANCELLED."""
    src = job["recording"]
    target = target_of(job)
    remote = fsutil.is_url(target)            # network folder: cut locally, then copy
    out = vfs.staging_path(src, target) if remote else target
    steps = Steps(2 if remote else 1)
    with keep_awake(screensaver):
        try:
            steps.begin(tr(32024))
            show(0, steps.text(0))
            _cut(job, out, lambda f, desc="": show(int(f * 100), steps.text(f)), should_cancel)
            if remote:
                steps.begin(tr(32023))
                show(0, steps.text(0))
                result = _copy(out, src, target, lambda f: show(int(f * 100), steps.text(f)), should_cancel)
                if result != DONE:
                    return result
            log(f"done: {fsutil.redact(target)}")
            return DONE
        except Cancelled:
            log("cut cancelled", xbmc.LOGWARNING)
            return CANCELLED
        except Exception as e:  # report everything to the user, keep the caller alive
            log(f"cut failed: {fsutil.redact(str(e))}", xbmc.LOGERROR)
            return FAILED
        finally:
            if remote and fsutil.exists(out):     # stopped half-way: no hidden leftovers
                fsutil.remove(out)


def _cut(job: dict, out: str, progress, should_cancel) -> None:
    src = job["recording"]
    cl = CutList.from_json(json.dumps(job["cutlist"]))
    cfg = settings()
    nice = cfg.getSettingInt("nice_level")
    ffmpeg, ffprobe = find_tool("ffmpeg"), find_tool("ffprobe")
    info = probe(src, ffprobe)
    segments = cl.keep_segments(info.duration)
    if not fsutil.is_url(out):
        fsutil.makedirs(os.path.dirname(out))
    keyframes = KeyframeIndex(src, ffprobe, info.video_start_time, info.video_offset)
    exact = cfg.getSettingInt("cut_mode") == 0
    if exact:
        try:
            log(f"smart cut {src} -> {out}, keeping {segments}")
            SmartCutter(src, info, keyframes, ffmpeg, ffprobe, nice=nice, log=log).cut(
                segments, out, progress=progress, should_cancel=should_cancel)
        except Cancelled:
            raise
        except Exception as e:  # fall back to the keyframe cut
            log(f"smart cut failed ({e}) - falling back to keyframe cut", xbmc.LOGWARNING)
            exact = False
    if not exact:
        plan = build_copy_plan(src, segments, out, ffmpeg=ffmpeg, offset=info.video_offset, keyframes=keyframes)
        log(f"keyframe cut {src} -> {out}, keeping {plan.segments}")
        run_plan(plan, progress=progress, should_cancel=should_cancel, nice=nice)


def _copy(staged: str, src: str, target: str, progress, should_cancel) -> str:
    """Copy the finished cut into the network folder. If that fails or is
    cancelled the movie stays next to the recording - the cut itself was fine."""
    log(f"copying to {fsutil.redact(target)}")
    try:
        vfs.copy(staged, target, progress=progress, should_cancel=should_cancel)
    except Exception as e:
        kept = vfs.keep_in_recordings(staged, src, target)
        log(f"copy to {fsutil.redact(target)} stopped ({fsutil.redact(str(e)) or 'cancelled'}) - "
            f"the cut movie stays at {kept}", xbmc.LOGERROR)
        return COPY_CANCELLED if isinstance(e, Cancelled) else KEPT_LOCAL
    fsutil.remove(staged)
    return DONE


# ------------------------------------------------------------------ foreground mode
def run_foreground(job: dict) -> str:
    """Kodi's progress window with Cancel (asks first) until cut and copy are done."""
    monitor = xbmc.Monitor()
    movie = movie_name(job)
    state = {"dialog": None, "percent": 0, "text": ""}

    def open_dialog():
        state["dialog"] = xbmcgui.DialogProgress()
        state["dialog"].create(ADDON_NAME, movie)
        state["dialog"].update(state["percent"], f"{movie}\n{state['text']}")

    def show(percent, text):
        state["percent"], state["text"] = percent, text
        state["dialog"].update(percent, f"{movie}\n{text}")

    def should_cancel():
        if monitor.abortRequested():
            return True
        if not state["dialog"].iscanceled():
            return False
        if xbmcgui.Dialog().yesno(ADDON_NAME, tr(32027)):      # ffmpeg keeps working meanwhile
            return True
        state["dialog"].close()                                # "No": a fresh window (cancel latched)
        open_dialog()
        return False

    open_dialog()
    try:
        result = run(job, show, should_cancel, screensaver=True)
    finally:
        state["dialog"].close()
    if not monitor.abortRequested():
        finish(job, result, in_foreground=True)
    return result


# ------------------------------------------------------------------ afterwards
def finish(job: dict, result: str, in_foreground: bool) -> None:
    """Tell the user how it went; after a good cut offer to delete the recording."""
    def tell(sid, icon=xbmcgui.NOTIFICATION_INFO):
        if in_foreground and icon == xbmcgui.NOTIFICATION_ERROR:
            xbmcgui.Dialog().ok(ADDON_NAME, tr(sid))           # the user is watching: no corner toast
        else:
            xbmcgui.Dialog().notification(ADDON_NAME, tr(sid), icon, 8000)

    if result == DONE:
        if settings().getSettingBool("ask_delete"):
            ask_delete(job)
        else:
            tell(32020)
    elif result == KEPT_LOCAL:
        tell(32022, xbmcgui.NOTIFICATION_ERROR)
    elif result == COPY_CANCELLED:
        tell(32036, xbmcgui.NOTIFICATION_WARNING)
    elif result == CANCELLED:
        tell(32028, xbmcgui.NOTIFICATION_WARNING)
    else:
        tell(32021, xbmcgui.NOTIFICATION_ERROR)


def ask_delete(job: dict) -> bool:
    """'Finished: <movie>. Delete the original recording?' - No has the focus."""
    src = job["recording"]
    msg = fsutil.safe_text(tr(32029).format(movie_name(job), os.path.basename(src)))
    if not xbmcgui.Dialog().yesno(ADDON_NAME, msg, nolabel=tr(32031), yeslabel=tr(32030),
                                  defaultbutton=xbmcgui.DLG_YESNO_NO_BTN):
        return False
    try:
        delete_recording(src)
    except Exception as e:
        log(f"deleting {src} failed: {e}", xbmc.LOGERROR)
        xbmcgui.Dialog().notification(ADDON_NAME, tr(32033), xbmcgui.NOTIFICATION_ERROR, 8000)
        return False
    xbmcgui.Dialog().notification(ADDON_NAME, tr(32032), xbmcgui.NOTIFICATION_INFO, 5000)
    return True


def delete_recording(path: str) -> None:
    """A TVHeadend recording is removed through TVHeadend (entry and file, so it
    also leaves Kodi's recordings list); otherwise - or if TVHeadend can't be
    reached - the file itself. Its cut list and an emptied folder go too."""
    cfg = settings()
    if cfg.getSettingBool("tvh_enabled"):
        login = dict(host=cfg.getSettingString("tvh_host") or "localhost",
                     port=cfg.getSettingInt("tvh_port") or 9981,
                     user=cfg.getSettingString("tvh_user"), password=cfg.getSettingString("tvh_pass"))
        mapping = PathMapping(cfg.getSettingString("tvh_path_remote"), cfg.getSettingString("tvh_path_local"))
        try:
            uuid = tvh_find(tvh_fetch_finished(**login), path, mapping)
            if uuid:
                tvh_remove(uuid, **login)
                log(f"removed TVHeadend recording {uuid}: {path}")
            else:
                log(f"not a TVHeadend recording: {path}")
        except Exception as e:
            log(f"TVHeadend: removing {path} failed ({e}) - deleting the file only; "
                "TVHeadend keeps a 'file missing' entry", xbmc.LOGWARNING)
    if fsutil.exists(path):
        fsutil.remove(path)
        log(f"deleted {path}")
    CutListStore(os.path.join(PROFILE, "cutlists")).delete(path)
    folder = os.path.dirname(path)
    local_root = cfg.getSettingString("local_folder").rstrip("/")
    if folder.rstrip("/") != local_root:
        try:
            os.rmdir(fsutil.os_path(folder))          # only if empty (TVHeadend's per-title folder)
        except OSError:
            pass
