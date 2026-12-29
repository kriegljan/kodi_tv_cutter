"""TV Cutter entry point (Programs > Add-ons > TV Cutter).

Flow: choose recording (TVHeadend first, then local folder) -> cutting screen
(video windowed, number keys, Cut / Abort buttons) -> cut by the service in the
background, or right here with a progress window (setting "Cut and copy").
"""

import json
import os
import sys


sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "resources", "lib"))

import xbmc  # noqa: E402
import xbmcgui  # noqa: E402

from kodiui.common import ADDON, ADDON_ID, ADDON_NAME, ADDON_PATH, PROFILE, MSG_CUT, log, tr  # noqa: E402
from kodiui import browser  # noqa: E402
from tvcutter.cutlist import CutList  # noqa: E402
from tvcutter.probe import probe  # noqa: E402
from tvcutter import fsutil  # noqa: E402
from tvcutter.store import CutListStore  # noqa: E402

STORE = CutListStore(os.path.join(PROFILE, "cutlists"))


def make_job(recording, cutlist, output):
    return {"recording": recording, "cutlist": json.loads(cutlist.to_json()), "output": output}


def send_cut_job(recording, cutlist, output):
    """Background mode: the service (service.py) cuts, Kodi stays usable."""
    payload = make_job(recording, cutlist, output)
    xbmc.executeJSONRPC(json.dumps({
        "jsonrpc": "2.0", "id": 1, "method": "JSONRPC.NotifyAll",
        "params": {"sender": ADDON_ID, "message": MSG_CUT, "data": payload}}))
    xbmcgui.Dialog().notification(ADDON_NAME, tr(32019), xbmcgui.NOTIFICATION_INFO, 3000)


def main():
    from kodiui import tools_setup
    tools = tools_setup.ensure_tools()     # missing: offers FFmpeg Tools, else a hint
    if tools is None:
        return
    rec = browser.choose()
    if rec is None:
        return
    try:
        info = probe(rec.path, tools["ffprobe"])
    except Exception as e:
        log(f"probe failed for {rec.path}: {e}", xbmc.LOGERROR)
        xbmcgui.Dialog().ok(ADDON_NAME, tr(32056))
        return
    log(f"editing {rec.path}: {info.width}x{info.height} {info.video_codec} "
        f"{float(info.fps):g} fps, video offset {info.video_offset:.3f}s")

    if STORE.has(rec.path):
        cutlist = STORE.load(rec.path)
    else:
        cutlist = CutList()
        if ADDON.getSettingBool("start_with_cut"):
            cutlist.pending_start = 0.0  # recording starts with a cut; first mark = first kept frame

    from kodiui.editor_window import EditorWindow
    win = EditorWindow.create(ADDON_PATH, rec.path, rec.title, info, cutlist, STORE, tools,
                              os.path.join(PROFILE, "frames"))
    try:
        win.doModal()
    finally:
        from kodiui import keymap
        keymap.remove()   # never leave the number keys redirected
    result, output, final = win.result, win.output_path, win.editor.cutlist
    win.cleanup()
    del win
    xbmc.Player().stop()
    if result == "cut":
        from kodiui import cutjob
        if cutjob.foreground():               # setting "Cut and copy": stay open, progress with Cancel
            cutjob.run_foreground(make_job(rec.path, final, output))
        else:
            send_cut_job(rec.path, final, output)


if __name__ == "__main__":
    if sys.argv[1:2] == ["keys"]:          # settings > Editor > Assign keys...
        from kodiui import keys_dialog
        keys_dialog.run()
    elif sys.argv[1:2] == ["tmdb"]:        # settings > Output > What is it for, how do I get a key?
        from kodiui import naming_dialog
        naming_dialog.show_tmdb_help()
    elif sys.argv[1:2] == ["sendlogs"]:    # settings > Help > Send logs to the developer
        from kodiui import send_logs
        send_logs.run()
    else:
        main()
