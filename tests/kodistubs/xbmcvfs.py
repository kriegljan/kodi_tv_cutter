import os
import re

SPECIAL_ROOT = ["/nonexistent-kodi"]
REMOTE_ROOT = [None]     # tests: a local folder standing in for network shares (smb://host/share/...)
FAIL_WRITES = [False]    # tests: the share goes away while copying


def translatePath(path):
    if path.startswith("special://"):
        return os.path.join(SPECIAL_ROOT[0], path[len("special://"):])
    return path


def _local(path):
    """Where the fake VFS keeps *path* (network paths below REMOTE_ROOT, credentials dropped)."""
    m = re.match(r"^[a-z]+://(?:[^/]*@)?(.*)$", path)
    if m and not path.startswith("special://"):
        if REMOTE_ROOT[0] is None:
            raise RuntimeError(f"no fake network share for {path} (set xbmcvfs.REMOTE_ROOT)")
        return os.path.join(REMOTE_ROOT[0], m.group(1))
    return translatePath(path)


def exists(path):
    return os.path.exists(_local(path))


def mkdirs(path):
    os.makedirs(_local(path), exist_ok=True)
    return True


def delete(path):
    try:
        os.remove(_local(path))
        return True
    except OSError:
        return False


class File:
    def __init__(self, path, mode="r"):
        self._f = open(_local(path), "wb" if mode == "w" else "rb")

    def write(self, buffer):
        if not isinstance(buffer, (bytes, bytearray)):
            raise TypeError("write() wants bytes or bytearray")
        if FAIL_WRITES[0]:
            return False
        self._f.write(buffer)
        return True

    def close(self):
        self._f.close()


class Stat:
    def __init__(self, path):
        p = _local(path)
        self._size = os.path.getsize(p) if os.path.exists(p) else 0    # Kodi: zeros, no error

    def st_size(self):
        return self._size
