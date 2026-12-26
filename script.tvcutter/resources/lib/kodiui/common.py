"""Kodi glue shared by the script and the service."""

from __future__ import annotations

import os
import shutil

import xbmc
import xbmcaddon
import xbmcvfs

from tvcutter import fsutil

ADDON = xbmcaddon.Addon()
ADDON_ID = ADDON.getAddonInfo("id")
ADDON_NAME = ADDON.getAddonInfo("name")
PROFILE = xbmcvfs.translatePath(ADDON.getAddonInfo("profile"))
ADDON_PATH = xbmcvfs.translatePath(ADDON.getAddonInfo("path"))
KEYS_FILE = os.path.join(PROFILE, "keys.json")     # own keys (settings > Assign keys)

# JSONRPC.NotifyAll message names (script -> service)
MSG_CUT = "tvcutter.cut"

# LibreELEC "FFmpeg Tools" add-on
_FFMPEG_TOOLS_BIN = "special://home/addons/tools.ffmpeg-tools/bin"


def log(msg: str, level: int = xbmc.LOGINFO) -> None:
    xbmc.log(fsutil.safe_text(f"[{ADDON_ID}] {msg}"), level)


def tr(string_id: int) -> str:
    return ADDON.getLocalizedString(string_id)


def find_tool(name: str) -> str | None:
    """Locate ffmpeg/ffprobe: setting > LibreELEC FFmpeg Tools add-on > PATH."""
    configured = ADDON.getSettingString(f"{name}_path")
    candidates = [configured] if configured else []
    candidates.append(os.path.join(xbmcvfs.translatePath(_FFMPEG_TOOLS_BIN), name))
    for c in candidates:
        if c and fsutil.isfile(c) and os.access(fsutil.os_path(c), os.X_OK):
            return c
    return shutil.which(name)


def local_path(kodi_path: str) -> str | None:
    """Map a Kodi path to a local filesystem path ffmpeg can open, or None.

    ``special://`` is translated; ``smb://``, ``nfs://``, ``pvr://`` etc. are
    not directly accessible to ffmpeg (TODO: user-configurable path mappings).
    """
    if kodi_path.startswith("special://"):
        kodi_path = xbmcvfs.translatePath(kodi_path)
    if "://" in kodi_path:
        return None
    return kodi_path if fsutil.isfile(kodi_path) else None
