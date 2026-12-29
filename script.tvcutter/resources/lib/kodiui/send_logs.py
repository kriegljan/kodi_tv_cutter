"""Settings > Help > "Send logs to the developer" (the upload itself: tvcutter/support.py).

Asks first (the logs become readable for anyone with the link), uploads TV Cutter's
cut logs and its kodi.log entries to paste.kodi.tv and shows the link - to be passed
on as a GitHub issue - with a QR code that opens a new issue with the link filled in
(script.module.pyqrcode, as Team Kodi's Logfile Uploader uses); without the module
the text alone.
"""

from __future__ import annotations

import os
import platform

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

from tvcutter import fsutil
from tvcutter.ffmpeg import describe_ffmpeg
from tvcutter.support import ISSUES, MAX_CUT_LOGS, addon_entries, build_report, issue_url, upload

from . import layout as L
from .common import ADDON_ID, ADDON_NAME, ADDON_PATH, PROFILE, find_tool, log, tr

LOG_FOLDER = "logs"           # as cutjob.LOG_FOLDER
KODI_LOG_TAIL = 8_000_000     # bytes read from the end of kodi.log / kodi.old.log


def run() -> None:
    if not xbmcgui.Dialog().yesno(ADDON_NAME, tr(32273), nolabel=tr(32275), yeslabel=tr(32274)):
        return
    sections = _sections()
    if not sections:
        xbmcgui.Dialog().ok(ADDON_NAME, tr(32279))
        return
    report = build_report(_header(), sections)
    busy = xbmcgui.DialogProgress()
    busy.create(ADDON_NAME, tr(32276))
    try:
        url = upload(report, f"{ADDON_ID}: {_version()}")
    except Exception as e:                    # offline, refused, too large
        busy.close()
        log(f"uploading the logs failed: {e}", xbmc.LOGWARNING)
        xbmcgui.Dialog().ok(ADDON_NAME, tr(32278).format(fsutil.safe_text(str(e))[:200]))
        return
    busy.close()
    log(f"logs uploaded ({len(report)} characters): {url}")
    show_link(url)


def _version() -> str:
    return xbmcaddon.Addon().getAddonInfo("version")


def _header() -> list[str]:
    cfg = xbmcaddon.Addon()
    ffmpeg = find_tool("ffmpeg")
    return [f"TV Cutter {_version()} logs",
            f"Kodi {xbmc.getInfoLabel('System.BuildVersion')}, {platform.platform()}",
            f"ffmpeg {ffmpeg}: {describe_ffmpeg(ffmpeg)}" if ffmpeg else "ffmpeg: not found",
            f"settings: cut mode {cfg.getSettingInt('cut_mode')}, run mode {cfg.getSettingInt('run_mode')}, "
            f"nice {cfg.getSettingInt('nice_level')}, decode test {cfg.getSettingBool('audio_decode_check')}"]


def _sections() -> list[tuple[str, str]]:
    """The newest cut logs first, then TV Cutter's entries of kodi.log and kodi.old.log."""
    sections = []
    folder = os.path.join(PROFILE, LOG_FOLDER)
    try:
        names = sorted((n for n in os.listdir(fsutil.os_path(folder)) if n.endswith(b".log")), reverse=True)
    except OSError:
        names = []
    for name in names[:MAX_CUT_LOGS]:
        try:
            sections.append((fsutil.from_os(name), fsutil.read_text(os.path.join(folder, fsutil.from_os(name)))))
        except OSError:
            pass
    logpath = xbmcvfs.translatePath("special://logpath")
    for name in ("kodi.log", "kodi.old.log"):
        entries = addon_entries(_tail(os.path.join(logpath, name)), ADDON_ID)
        if entries:
            sections.append((f"{name} (TV Cutter's entries)", "\n".join(entries)))
    return sections


def _tail(path: str) -> str:
    try:
        with open(fsutil.os_path(path), "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - KODI_LOG_TAIL))
            return fsutil.decode(f.read())
    except OSError:
        return ""


def show_link(url: str) -> None:
    """The link and where to send it, with a QR code that opens a new GitHub issue with
    the link filled in; the text alone if the code can't be made."""
    text = tr(32277).format(ISSUES, url)
    image = os.path.join(PROFILE, "send-logs-qr.png")
    try:
        import pyqrcode                      # script.module.pyqrcode
        fsutil.makedirs(PROFILE)
        pyqrcode.create(issue_url(url, _version())).png(image, scale=6)
    except Exception as e:                   # module missing (e.g. installed from a zip offline)
        log(f"no QR code for the link: {e}", xbmc.LOGWARNING)
        xbmcgui.Dialog().ok(ADDON_NAME, text)
        return
    try:
        dialog = LinkDialog("script-tvcutter-link.xml", ADDON_PATH, "default", "1080i", text=text, image=image)
        dialog.doModal()
        del dialog
    finally:
        try:
            os.remove(fsutil.os_path(image))
        except OSError:
            pass


class LinkDialog(xbmcgui.WindowXMLDialog):
    """Heading, QR code, the link and "OK" (skin: devtools/gen_skin.py link_dialog)."""

    def __init__(self, *args, text: str = "", image: str = "", **kwargs):
        super().__init__(*args, **kwargs)
        self.text, self.image = text, image

    def onInit(self):
        self.getControl(L.LINK_HEADING).setLabel(tr(32271))
        self.getControl(L.LINK_IMAGE).setImage(self.image, False)
        self.getControl(L.LINK_TEXT).setText(self.text + "\n\n" + tr(32280))
        self.getControl(L.LINK_OK).setLabel(tr(32327))
        self.setFocusId(L.LINK_OK)

    def onClick(self, control_id):
        if control_id == L.LINK_OK:
            self.close()

    def onAction(self, action):
        if action.getId() in (10, 92):        # ACTION_PREVIOUS_MENU, ACTION_NAV_BACK
            self.close()
