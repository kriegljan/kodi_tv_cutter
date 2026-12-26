"""Persistence of per-recording cut lists (no Kodi dependency)."""

from __future__ import annotations

import hashlib
import os

from .cutlist import CutList
from . import fsutil


class CutListStore:
    """Keeps one JSON cut list per recording in *directory*.

    Recordings are identified by their path, so marks survive stopping and
    resuming playback.
    """

    def __init__(self, directory: str):
        self.directory = directory

    def _file(self, recording: str) -> str:
        key = hashlib.sha1(fsutil.os_path(recording)).hexdigest()[:16]
        return os.path.join(self.directory, f"{key}.json")

    def load(self, recording: str) -> CutList:
        try:
            return CutList.from_json(fsutil.read_text(self._file(recording)))
        except FileNotFoundError:
            return CutList()

    def has(self, recording: str) -> bool:
        return fsutil.exists(self._file(recording))

    def save(self, recording: str, cutlist: CutList) -> None:
        fsutil.makedirs(self.directory)
        # atomic: never leaves a half-written file
        fsutil.write_text(self._file(recording), cutlist.to_json(), atomic=True)

    def delete(self, recording: str) -> None:
        try:
            fsutil.remove(self._file(recording))
        except FileNotFoundError:
            pass


def edl_path(recording: str) -> str:
    """Kodi looks for ``<basename>.edl`` next to the video."""
    return os.path.splitext(recording)[0] + ".edl"


_BAD_CHARS = '/\\:*?"<>|'


def output_path_for_name(recording: str, name: str) -> str:
    """Output file next to the recording, named *name* (extension of the recording)."""
    name = "".join("_" if c in _BAD_CHARS or ord(c) < 32 else c for c in name).strip(" .")
    base, ext = os.path.splitext(name)
    src_ext = os.path.splitext(recording)[1]
    if ext.lower() != src_ext.lower():
        base = name
    return os.path.join(os.path.dirname(recording), (base or "cut") + src_ext)


def cut_output_path(recording: str, suffix: str = " (cut)") -> str:
    base, ext = os.path.splitext(recording)
    candidate = f"{base}{suffix}{ext}"
    n = 2
    while fsutil.exists(candidate):
        candidate = f"{base}{suffix} {n}{ext}"
        n += 1
    return candidate
