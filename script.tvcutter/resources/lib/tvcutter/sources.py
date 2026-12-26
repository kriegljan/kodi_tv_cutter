"""Recording sources: TVHeadend (HTTP API) and a local folder, merged.

Order: TVHeadend recordings first (newest on top), then local files that are
not already known from TVHeadend (newest modification time on top).
Duplicates are detected by real path, falling back to the file name, because
TVHeadend may report paths of a different mount (see ``PathMapping``).
"""

from __future__ import annotations

import json
import os
import urllib.parse
import urllib.request
from dataclasses import dataclass

from . import fsutil

VIDEO_EXTENSIONS = (".ts", ".mkv", ".mp4", ".m2ts", ".mpg")


@dataclass
class Recording:
    title: str
    path: str               # local path usable by ffmpeg ("" if not accessible)
    start: float            # epoch seconds (TVH start time, or file mtime)
    source: str             # "tvh" or "local"
    channel: str = ""
    duration: float = 0.0
    remote_path: str = ""   # path as reported by TVHeadend

    @property
    def accessible(self) -> bool:
        return bool(self.path)


@dataclass
class PathMapping:
    """Translate TVHeadend's file paths to local ones (prefix replacement)."""
    remote_prefix: str = ""
    local_prefix: str = ""

    def apply(self, path: str) -> str:
        if self.remote_prefix and path.startswith(self.remote_prefix):
            return self.local_prefix + path[len(self.remote_prefix):]
        return path


# ------------------------------------------------------------------ TVHeadend
def _tvh_opener(base: str, user: str, password: str):
    handlers = []
    if user:
        mgr = urllib.request.HTTPPasswordMgrWithDefaultRealm()
        mgr.add_password(None, base, user, password)
        handlers += [urllib.request.HTTPDigestAuthHandler(mgr), urllib.request.HTTPBasicAuthHandler(mgr)]
    return urllib.request.build_opener(*handlers)


def tvh_fetch_finished(host: str = "localhost", port: int = 9981, user: str = "",
                       password: str = "", timeout: float = 5) -> list[dict]:
    """Raw entries of ``/api/dvr/entry/grid_finished``."""
    base = f"http://{host}:{port}"
    url = base + "/api/dvr/entry/grid_finished?" + urllib.parse.urlencode({"limit": 100000})
    with _tvh_opener(base, user, password).open(url, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", "replace")).get("entries", [])


def tvh_find(entries: list[dict], path: str, mapping: PathMapping | None = None) -> str | None:
    """uuid of the finished recording whose file is *path* (local path), or None."""
    mapping = mapping or PathMapping()
    real = fsutil.realpath(path) if fsutil.exists(path) else path
    for e in entries:
        remote = e.get("filename") or ""
        if remote and e.get("uuid"):
            local = mapping.apply(remote)
            if local == path or (fsutil.exists(local) and fsutil.realpath(local) == real):
                return e["uuid"]
    return None


def tvh_remove(uuid: str, host: str = "localhost", port: int = 9981, user: str = "",
               password: str = "", timeout: float = 10) -> None:
    """Remove a finished recording in TVHeadend: entry *and* file (``/api/dvr/entry/remove``)."""
    base = f"http://{host}:{port}"
    data = urllib.parse.urlencode({"uuid": uuid}).encode()
    with _tvh_opener(base, user, password).open(base + "/api/dvr/entry/remove", data, timeout=timeout) as resp:
        resp.read()


def tvh_recordings(entries: list[dict], mapping: PathMapping | None = None) -> list[Recording]:
    mapping = mapping or PathMapping()
    result = []
    for e in entries:
        remote = e.get("filename") or ""
        local = mapping.apply(remote) if remote else ""
        start = float(e.get("start_real") or e.get("start") or 0)
        stop = float(e.get("stop_real") or e.get("stop") or start)
        result.append(Recording(
            title=e.get("disp_title") or os.path.splitext(os.path.basename(remote))[0],
            path=local if local and fsutil.isfile(local) else "",
            start=start, source="tvh", channel=e.get("channelname", ""),
            duration=max(0.0, stop - start), remote_path=remote))
    result.sort(key=lambda r: r.start, reverse=True)
    return result


# ------------------------------------------------------------------ local folder
def local_recordings(folder: str, recursive: bool = True) -> list[Recording]:
    result = []
    if not folder or not fsutil.isdir(folder):
        return result
    # walk with bytes and decode as UTF-8 ourselves: under Kodi's ASCII locale str
    # listings would contain surrogate escapes, which crash Kodi's API
    top = fsutil.os_path(folder)
    walker = os.walk(top) if recursive else [(top, [], os.listdir(top))]
    for root_b, dirs, files in walker:
        dirs[:] = [d for d in dirs if not d.startswith(b".") and not d.startswith(b"tvcutter-")]
        root = fsutil.from_os(root_b)
        for name_b in files:
            name = fsutil.from_os(name_b)
            if name.lower().endswith(VIDEO_EXTENSIONS) and not name.startswith("."):
                path = os.path.join(root, name)
                try:
                    mtime = fsutil.getmtime(path)
                except OSError:
                    continue
                result.append(Recording(title=os.path.splitext(name)[0], path=path,
                                        start=mtime, source="local"))
    result.sort(key=lambda r: r.start, reverse=True)
    return result


# ------------------------------------------------------------------ merge
def _keys(rec: Recording) -> set[str]:
    keys = set()
    for p in (rec.path, rec.remote_path):
        if p:
            keys.add("name:" + os.path.basename(p))
            if fsutil.exists(p):
                keys.add("real:" + fsutil.realpath(p))
    return keys


def merge(tvh: list[Recording], local: list[Recording]) -> list[Recording]:
    """TVHeadend entries first, then local entries not already listed."""
    seen: set[str] = set()
    for r in tvh:
        seen |= _keys(r)
    return list(tvh) + [r for r in local if not (_keys(r) & seen)]
