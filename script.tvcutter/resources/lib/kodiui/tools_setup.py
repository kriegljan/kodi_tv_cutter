"""ffmpeg and ffprobe: find them, or help the user get them.

Kodi has no general ffmpeg add-on - only LibreELEC's "FFmpeg Tools"
(tools.ffmpeg-tools, also in CoreELEC's repository) ships the programs. A dependency
in addon.xml won't do: a required one makes TV Cutter uninstallable wherever no
repository has it, an optional one is never installed (Kodi 21, AddonInstaller.cpp).

So when TV Cutter starts without them, Kodi's InstallAddon asks "Add-on required ...
Would you like to download this add-on?" and installs FFmpeg Tools - only if a
repository offers it, elsewhere it does nothing. If the programs are still missing,
a hint for the platform says how to get them.
"""

from __future__ import annotations

import xbmc
import xbmcgui

from .common import ADDON_NAME, find_tool, log, tr

FFMPEG_TOOLS = "tools.ffmpeg-tools"
OS_RELEASE = "/etc/os-release"


def find_tools() -> dict:
    return {"ffmpeg": find_tool("ffmpeg"), "ffprobe": find_tool("ffprobe")}


def ensure_tools() -> dict | None:
    """The paths of ffmpeg and ffprobe, after offering to install FFmpeg Tools.
    None: still missing - the user got a hint how to get them."""
    tools = find_tools()
    if all(tools.values()):
        return tools
    log(f"ffmpeg/ffprobe not found: {tools}", xbmc.LOGWARNING)
    if not xbmc.getCondVisibility(f"System.HasAddon({FFMPEG_TOOLS})"):
        # Kodi asks and installs (modal) if a repository has it; no repository: nothing
        xbmc.executebuiltin(f"InstallAddon({FFMPEG_TOOLS})", True)
        tools = find_tools()
        if all(tools.values()):
            log(f"{FFMPEG_TOOLS} installed: {tools}")
            return tools
    xbmcgui.Dialog().ok(ADDON_NAME, hint())
    return None


def elec_name(os_release: str | None = None) -> str:
    """"LibreELEC" or "CoreELEC" (their add-on repositories have FFmpeg Tools), else ""."""
    try:
        with open(os_release or OS_RELEASE, encoding="utf-8", errors="replace") as f:
            text = f.read().lower()
    except OSError:
        return ""
    return next((name for name in ("LibreELEC", "CoreELEC") if name.lower() in text), "")


def hint() -> str:
    """How to get ffmpeg and ffprobe on this system."""
    name = elec_name()
    if name:
        return tr(32006).format(name)       # FFmpeg Tools from the "<name> Add-ons" repository
    if xbmc.getCondVisibility("System.Platform.Android"):
        return tr(32013)                    # Kodi can't run the programs on Android
    if xbmc.getCondVisibility("System.Platform.Windows") or xbmc.getCondVisibility("System.Platform.OSX"):
        return tr(32009)                    # download ffmpeg, enter both paths in the settings
    return tr(32008)                        # Linux (desktop, OSMC, ...): the ffmpeg package
