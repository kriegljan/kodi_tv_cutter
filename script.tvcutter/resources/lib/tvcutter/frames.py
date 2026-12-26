"""Exact frame extraction with ffmpeg for the paused editor view.

Frames are cached as JPEG files named by frame index, so stepping over cached
frames is instant (a given file name always shows the same frame).

Responsiveness: ``decode()`` reports every frame as soon as its file is
complete, so the editor can fill its strip piece by piece, and it can be
cancelled at any moment (the ffmpeg process is killed) when the user moves on.
ffmpeg writes into a temporary folder per job; finished frames are moved into
the cache with an atomic rename, so the cache only ever holds complete files.
"""

from __future__ import annotations

import itertools
import os
import shutil
import subprocess
import tempfile
import threading
import time
from fractions import Fraction
from typing import Callable

from .ffmpeg import popen_low_priority, run_low_priority
from . import fsutil
from .seek import KeyframeIndex

_ATOMIC: dict[str, bool] = {}   # ffmpeg path -> image2 muxer knows "atomic_writing"


def supports_atomic_writing(ffmpeg: str) -> bool:
    """With atomic writing, a frame file is complete as soon as it exists; without
    it, frame N is complete once frame N+1 exists or ffmpeg has finished."""
    if ffmpeg not in _ATOMIC:
        try:
            out = subprocess.run(fsutil.argv([ffmpeg, "-hide_banner", "-h", "muxer=image2"]),
                                 capture_output=True, timeout=20).stdout
            _ATOMIC[ffmpeg] = b"atomic_writing" in out
        except (OSError, subprocess.SubprocessError):
            _ATOMIC[ffmpeg] = False
    return _ATOMIC[ffmpeg]


class FrameCache:
    def __init__(self, src: str, fps, cache_dir: str, keyframes: KeyframeIndex,
                 ffmpeg: str = "ffmpeg", width: int = 960, height: int = 540,
                 window_before: int = 30, window_after: int = 40, nice: int = 5):
        self.src = src
        self.fps = Fraction(fps).limit_denominator(1001)
        self.dir = cache_dir
        self.keyframes = keyframes
        self.ffmpeg = ffmpeg
        self.size = (width, height)
        self.before, self.after = window_before, window_after
        self.nice = nice
        self._lock = threading.Lock()
        self._jobs = itertools.count()
        fsutil.makedirs(cache_dir)

    def path(self, frame: int) -> str:
        return os.path.join(self.dir, f"f{frame:07d}.jpg")

    def has(self, frame: int) -> bool:
        return fsutil.exists(self.path(frame))

    def missing(self, lo: int, hi: int) -> list[int]:
        """Frames in ``lo .. hi`` (clipped at 0) that are not cached yet."""
        return [f for f in range(max(0, lo), hi + 1) if not self.has(f)]

    def build_command(self, first: int, count: int, pattern: str | None = None,
                      vf_extra: str = "", atomic: bool = False) -> list[str]:
        """ffmpeg command writing frames ``first .. first+count-1`` exactly."""
        t = float(Fraction(first) / self.fps)
        plan = self.keyframes.plan(t)
        trim = max(0.0, plan.skip - float(Fraction(1, 2) / self.fps))  # half a frame of slack
        w, h = self.size
        # trim first (exact frame selection), then deinterlace SD (576i) and scale
        # setpts + passthrough: never duplicate frames to fill the trimmed gap
        vf = f"trim=start={trim:.5f},setpts=PTS-STARTPTS,yadif=0:-1:1,scale={w}:{h}"
        if vf_extra:
            vf += "," + vf_extra
        return [self.ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error", "-y",
                "-ss", f"{plan.input_ss:.5f}", "-i", self.src,
                "-map", "0:v:0", "-vf", vf, "-fps_mode", "passthrough", "-frames:v", str(count), "-q:v", "4",
                "-start_number", str(first), *(["-atomic_writing", "1"] if atomic else []),
                pattern or os.path.join(self.dir, "f%07d.jpg")]

    def ensure(self, frame: int, radius: int = 5, last_frame: int | None = None) -> list[str]:
        """Make sure frames ``frame-radius .. frame+radius`` exist; return their paths
        (``""`` for indices outside the recording)."""
        lo, hi = frame - radius, frame + radius
        hi_valid = hi if last_frame is None else min(hi, last_frame)
        missing = [f for f in range(max(0, lo), hi_valid + 1) if not self.has(f)]
        if missing:
            first = max(0, min(missing[0], frame - self.before))
            last = max(missing[-1], frame + self.after)
            if last_frame is not None:
                last = min(last, last_frame)
            self.decode(first, last - first + 1)
        return [self.path(f) if 0 <= f <= hi_valid and self.has(f) else ""
                for f in range(lo, hi + 1)]

    def decode(self, first: int, count: int, on_frame: Callable[[int, str], None] | None = None,
               cancelled: Callable[[], bool] | None = None, nice: int | None = None) -> bool:
        """Decode frames ``first .. first+count-1`` into the cache.

        *on_frame(frame, path)* is called for each frame as soon as its file is
        complete, in increasing order. *cancelled()* is polled while ffmpeg runs;
        when it returns True, ffmpeg is killed and False is returned (frames
        finished so far stay cached). Raises RuntimeError when ffmpeg fails."""
        atomic = supports_atomic_writing(self.ffmpeg)
        with self._lock:
            job = os.path.join(self.dir, f".job{next(self._jobs)}")
            fsutil.makedirs(job)
            try:
                with tempfile.TemporaryFile() as err:
                    proc = popen_low_priority(
                        self.build_command(first, count, os.path.join(job, "f%07d.jpg"), atomic=atomic),
                        self.nice if nice is None else nice, stdout=subprocess.DEVNULL, stderr=err)
                    try:
                        nxt, end = first, first + count
                        while True:
                            done = proc.poll() is not None
                            while nxt < end and self._take(job, nxt, complete=atomic or done):
                                if on_frame:
                                    on_frame(nxt, self.path(nxt))
                                nxt += 1
                            if done or nxt >= end:
                                break
                            if cancelled is not None and cancelled():
                                return False
                            time.sleep(0.03)
                        proc.wait(timeout=30)
                    finally:
                        if proc.poll() is None:
                            proc.kill()
                            proc.wait()
                    if proc.returncode != 0:
                        err.seek(0)
                        raise RuntimeError(f"ffmpeg failed: {err.read().decode('utf-8', 'replace').strip()[-2000:]}")
            finally:
                shutil.rmtree(fsutil.os_path(job), ignore_errors=True)
        return True

    def _take(self, job: str, frame: int, complete: bool) -> bool:
        """Move a finished frame from the job folder into the cache."""
        src = fsutil.os_path(os.path.join(job, f"f{frame:07d}.jpg"))
        if not os.path.exists(src):
            return False
        if not complete and not os.path.exists(fsutil.os_path(os.path.join(job, f"f{frame + 1:07d}.jpg"))):
            return False   # ffmpeg may still be writing it
        os.replace(src, fsutil.os_path(self.path(frame)))
        return True
