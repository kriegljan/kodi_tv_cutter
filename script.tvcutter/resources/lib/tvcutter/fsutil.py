"""Encoding-safe paths and text.

Kodi starts its Python interpreter with the C locale: the filesystem encoding
is ASCII (measured with Kodi 21.3). Consequences:

* ``os.listdir`` returns ``"K\\udcc3\\udcb6nig"`` for "König" (surrogate escapes),
  and Kodi's C++ API *crashes* (segfault) when given such a string.
* A proper ``"König"`` cannot be passed to ``open``/``os.*``/``subprocess``
  (UnicodeEncodeError, or ``os.path.exists`` silently returns False).
* ``subprocess(text=True)`` decodes ffmpeg output as ASCII.

Rule used throughout the add-on: every path is a proper Unicode ``str``
internally and towards Kodi; it becomes UTF-8 ``bytes`` exactly at the OS
boundary (``os_path``), and names read from the OS are decoded as UTF-8
(``from_os``). Process output is always decoded explicitly as UTF-8.
"""

from __future__ import annotations

import os
import re
import threading

ENCODING = "utf-8"


def os_path(path: str | bytes) -> bytes:
    """Path for os.*, open() and subprocess arguments (UTF-8 bytes).

    Strings containing surrogate escapes (from an ASCII-locale ``os.listdir``)
    are mapped back to their original bytes.
    """
    if isinstance(path, bytes):
        return path
    return path.encode(ENCODING, "surrogateescape")


def from_os(path: str | bytes) -> str:
    """Proper Unicode string for a name/path obtained from the OS."""
    if isinstance(path, str):
        path = path.encode(ENCODING, "surrogateescape")
    return path.decode(ENCODING, "replace")


def safe_text(text: str) -> str:
    """Make any string safe for Kodi's API (no lone surrogates)."""
    return text.encode(ENCODING, "surrogateescape").decode(ENCODING, "replace")


def argv(args) -> list:
    """subprocess argument list with every element as bytes (works under any locale)."""
    return [a if isinstance(a, bytes) else str(a).encode(ENCODING, "surrogateescape") for a in args]


def decode(data: bytes) -> str:
    return data.decode(ENCODING, "replace")


_URL = re.compile(r"^[a-z][a-z0-9+.-]*://", re.I)


def is_url(path: str) -> bool:
    """A Kodi network path (smb://, nfs://, ...): only Kodi's VFS can open it,
    not ffmpeg or Python's os functions. (Resolve special:// paths first.)"""
    return bool(_URL.match(path))


def redact(text: str) -> str:
    """*text* (a path or a message with paths) for logs and dialogs, without
    credentials: smb://user:password@host/... -> smb://host/..."""
    return re.sub(r"\b([a-z][a-z0-9+.-]*://)[^/\s]*@", r"\1", text, flags=re.I)


def exists(path: str) -> bool:
    return os.path.exists(os_path(path))


def isfile(path: str) -> bool:
    return os.path.isfile(os_path(path))


def isdir(path: str) -> bool:
    return os.path.isdir(os_path(path))


def makedirs(path: str) -> None:
    os.makedirs(os_path(path), exist_ok=True)


def remove(path: str) -> None:
    os.remove(os_path(path))


def realpath(path: str) -> str:
    return from_os(os.path.realpath(os_path(path)))


def getmtime(path: str) -> float:
    return os.path.getmtime(os_path(path))


def read_text(path: str) -> str:
    with open(os_path(path), "rb") as f:
        return decode(f.read())


def write_text(path: str, text: str, atomic: bool = False) -> None:
    target = os_path(path)
    # unique temp name: two threads saving at once must not share (and steal) one file
    tmp = target + f".{os.getpid()}.{threading.get_ident()}.tmp".encode() if atomic else target
    with open(tmp, "wb") as f:
        f.write(text.encode(ENCODING, "surrogateescape"))
    if atomic:
        os.replace(tmp, target)
