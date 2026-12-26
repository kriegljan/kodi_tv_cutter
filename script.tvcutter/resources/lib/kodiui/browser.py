"""Recording selection: TVHeadend recordings first (newest on top), then local files."""

from __future__ import annotations

import time

import xbmc
import xbmcgui

from tvcutter import fsutil
from tvcutter.sources import PathMapping, Recording, local_recordings, merge, tvh_fetch_finished, tvh_recordings

from .common import ADDON, log, tr


def collect() -> list[Recording]:
    tvh: list[Recording] = []
    if ADDON.getSettingBool("tvh_enabled"):
        try:
            entries = tvh_fetch_finished(ADDON.getSettingString("tvh_host") or "localhost",
                                         ADDON.getSettingInt("tvh_port") or 9981,
                                         ADDON.getSettingString("tvh_user"),
                                         ADDON.getSettingString("tvh_pass"))
            mapping = PathMapping(ADDON.getSettingString("tvh_path_remote"),
                                  ADDON.getSettingString("tvh_path_local"))
            tvh = tvh_recordings(entries, mapping)
        except Exception as e:  # unreachable server must not block local files
            log(f"TVHeadend not reachable: {e}", xbmc.LOGWARNING)
            xbmcgui.Dialog().notification(tr(32050), str(e)[:80], xbmcgui.NOTIFICATION_WARNING, 4000)
    local = local_recordings(ADDON.getSettingString("local_folder"))
    return merge(tvh, local)


def choose() -> Recording | None:
    xbmc.executebuiltin("ActivateWindow(busydialognocancel)")
    try:
        recordings = collect()
    finally:
        xbmc.executebuiltin("Dialog.Close(busydialognocancel)")
    if not recordings:
        xbmcgui.Dialog().ok(tr(32010), tr(32051))
        return None
    items = []
    for r in recordings:
        when = time.strftime("%d.%m.%Y %H:%M", time.localtime(r.start))
        if r.source == "tvh":
            detail = f"TVHeadend  ·  {r.channel}  ·  {when}"
            if not r.accessible:
                detail += f"  ·  {tr(32052)}"
        else:
            detail = f"{tr(32053)}  ·  {when}"
        item = xbmcgui.ListItem(fsutil.safe_text(r.title), fsutil.safe_text(detail))
        items.append(item)
    while True:
        idx = xbmcgui.Dialog().select(tr(32054), items, useDetails=True)
        if idx < 0:
            return None
        if recordings[idx].accessible:
            return recordings[idx]
        xbmcgui.Dialog().ok(tr(32054), fsutil.safe_text(tr(32055).format(recordings[idx].remote_path)))
