"""Output folders on network shares (smb://, nfs://, ...).

Kodi's folder browser also offers network shares for the output folder. They
exist only inside Kodi (LibreELEC doesn't mount them), so neither ffmpeg nor
Python's os functions can write there. A cut into such a folder is written to
a hidden file next to the recording first (same disk as the source, so the
space is there) and then copied into the share with Kodi's VFS.
"""

from __future__ import annotations

import os

import xbmcvfs

from tvcutter import fsutil
from tvcutter.ffmpeg import Cancelled
from tvcutter.store import cut_output_path

CHUNK = 4 * 1024 * 1024
STAGING_PREFIX = ".tvcutter-"


def resolve(path: str) -> str:
    """special:// paths as file system paths; anything else unchanged."""
    return xbmcvfs.translatePath(path) if path.startswith("special://") else path


def exists(path: str) -> bool:
    return bool(xbmcvfs.exists(path)) if fsutil.is_url(path) else fsutil.exists(path)


def _name(url: str) -> str:
    return url.rstrip("/").rsplit("/", 1)[-1]


def staging_path(recording: str, target: str) -> str:
    """Hidden local file the cut for the network path *target* is written to."""
    return os.path.join(os.path.dirname(recording), STAGING_PREFIX + _name(target))


def copy(local: str, target: str, progress=None, should_cancel=None) -> None:
    """Copy the file *local* to the Kodi path *target*, creating its folder.

    Raises OSError, or Cancelled when *should_cancel* returns True; a partly
    written *target* is deleted again."""
    folder = target.rsplit("/", 1)[0] + "/"
    if not xbmcvfs.exists(folder) and not xbmcvfs.mkdirs(folder):
        raise OSError(f"cannot create {fsutil.redact(folder)}")
    size = os.path.getsize(fsutil.os_path(local))
    done = 0
    dst = xbmcvfs.File(target, "w")
    try:
        with open(fsutil.os_path(local), "rb") as src:
            while True:
                if should_cancel and should_cancel():
                    raise Cancelled()
                chunk = src.read(CHUNK)
                if not chunk:
                    break
                if not dst.write(bytearray(chunk)):      # False: not opened / share gone
                    raise OSError(f"writing {fsutil.redact(target)} failed")
                done += len(chunk)
                if progress:
                    progress(done / size)
    except BaseException:
        dst.close()
        xbmcvfs.delete(target)
        raise
    dst.close()
    written = xbmcvfs.Stat(target).st_size()
    if written != size:
        xbmcvfs.delete(target)
        raise OSError(f"{fsutil.redact(target)}: {written} of {size} bytes written")


def keep_in_recordings(staged: str, recording: str, target: str) -> str:
    """After a failed copy: the staged cut gets its real name next to the
    recording (numbered if taken), so the work isn't lost. Returns that path."""
    kept = cut_output_path(os.path.join(os.path.dirname(recording), _name(target)), suffix="")
    os.replace(fsutil.os_path(staged), fsutil.os_path(kept))
    return kept
