"""Choosing the name/location of the cut movie (after pressing "Cut").

    1. select:  [Cinderella Story]  [Search The Movie Database...]  [Enter name...]
    2. TMDB:    list of "Title (Year)" with poster, original title and overview
    3. confirm: "Save as <folder>/<name>.ts"   [Change] [Cut]

The output folder and the per-movie subfolder come from the settings. The TMDB
search is offered only with the user's own key (settings > Output); public builds
ship none. show_tmdb_help() explains there what the search brings and how to get a key.
The owner's admin build (devtools/pack.py --admin) carries a key file used when the
setting is empty (naming.resolve_api_key).
"""

from __future__ import annotations

import os
import urllib.error

import xbmc
import xbmcgui

from tvcutter import fsutil
from tvcutter.naming import build_output_path, clean_title, resolve_api_key, tmdb_search

from .common import ADDON, ADDON_NAME, ADDON_PATH, PROFILE, log, tr
from . import vfs

TMDB_LOGO = os.path.join(ADDON_PATH, "resources", "media", "tmdb_square.png")  # attribution (TMDB API terms 3)
# admin build only (devtools/pack.py --admin; dev add-on: symlink to ../tmdb_access.txt):
# the owner's key, used when the setting is empty; kept in the add-on data for updates
BUNDLED_KEY = os.path.join(ADDON_PATH, "resources", "tmdb_token")
KEPT_KEY = os.path.join(PROFILE, "tmdb_token")


def choose_output(recording: str, title_hint: str) -> str | None:
    """Ask for the output name; returns the full output path or None (cancelled)."""
    suggestion = clean_title(title_hint) or clean_title(recording)
    api_key = resolve_api_key(ADDON.getSettingString("tmdb_key"), BUNDLED_KEY, KEPT_KEY)
    name = None
    while True:
        if name is None:
            name = _pick_name(recording, suggestion, api_key)
            if name is None:
                return None
        # the folder may be a network share (smb://...): see vfs.py
        path = build_output_path(recording, name, vfs.resolve(ADDON.getSettingString("output_folder")),
                                 ADDON.getSettingBool("output_subfolder"))
        if not fsutil.is_url(path) and fsutil.realpath(path) == fsutil.realpath(recording):
            xbmcgui.Dialog().ok(ADDON_NAME, tr(32070))
            name = None
            continue
        msg = fsutil.safe_text(tr(32083).format(fsutil.redact(path)))
        if vfs.exists(path):
            msg += "\n" + tr(32068)
        if _confirm(msg):
            return path
        name = None  # "Change"


def _pick_name(recording: str, suggestion: str, api_key: str) -> str | None:
    labels, actions = [fsutil.safe_text(suggestion)], ["suggestion"]
    if api_key:
        labels.append(tr(32080))
        actions.append("tmdb")
    labels.append(tr(32081))
    actions.append("manual")
    while True:
        choice = xbmcgui.Dialog().select(tr(32067), labels)
        if choice < 0:
            return None
        action = actions[choice]
        if action == "suggestion":
            return suggestion
        if action == "manual":
            name = xbmcgui.Dialog().input(tr(32067), defaultt=fsutil.safe_text(suggestion))
            if name:
                return name
            continue
        name = _search_tmdb(suggestion, api_key)
        if name:
            return name


def _search_tmdb(title: str, api_key: str) -> str | None:
    query = xbmcgui.Dialog().input(tr(32082), defaultt=fsutil.safe_text(title))
    if not query:
        return None
    xbmc.executebuiltin("ActivateWindow(busydialognocancel)")
    problem = tr(32085)
    try:
        movies = tmdb_search(query, api_key, ADDON.getSettingString("tmdb_language") or "de-DE")
    except Exception as e:  # network, invalid key, ...
        log(f"TMDB search failed: {e}", xbmc.LOGWARNING)
        movies = None
        if isinstance(e, urllib.error.HTTPError) and e.code == 401:
            problem = tr(32089)   # TMDB doesn't know the key (typo with the remote?)
    finally:
        xbmc.executebuiltin("Dialog.Close(busydialognocancel)")
    if movies is None:
        xbmcgui.Dialog().ok(ADDON_NAME, problem)
        return None
    if not movies:
        xbmcgui.Dialog().ok(ADDON_NAME, tr(32086).format(query))
        return None
    items = []
    for m in movies:
        detail = m.original_title if m.original_title and m.original_title != m.title else ""
        if m.overview:
            detail = (detail + "  ·  " if detail else "") + m.overview[:120]
        item = xbmcgui.ListItem(fsutil.safe_text(m.name), fsutil.safe_text(detail))
        if m.poster:
            item.setArt({"thumb": m.poster, "icon": m.poster, "poster": m.poster})
        items.append(item)
    xbmcgui.Dialog().notification("TMDB", tr(32088), TMDB_LOGO, 8000, False)
    idx = xbmcgui.Dialog().select(tr(32087), items, useDetails=True)
    return movies[idx].name if idx >= 0 else None


def show_tmdb_help() -> None:
    """Settings > Output > "What is it for, how do I get a key?": what the TMDB search
    brings, how to get the own free key, TMDB's attribution notice (API terms 3)."""
    xbmcgui.Dialog().textviewer(tr(32264), "\n\n".join(tr(i) for i in (32265, 32266, 32267)))


def _confirm(msg: str) -> bool:
    """Yes/No with "Cut" preselected (OK on the remote confirms)."""
    try:
        return xbmcgui.Dialog().yesno(ADDON_NAME, msg, nolabel=tr(32084), yeslabel=tr(32064),
                                      defaultbutton=xbmcgui.DLG_YESNO_YES_BTN)
    except (TypeError, AttributeError):   # Kodi < 20
        return xbmcgui.Dialog().yesno(ADDON_NAME, msg, nolabel=tr(32084), yeslabel=tr(32064))
