"""Frame-exact seeking in MPEG-TS with ffmpeg.

Problem (measured on DVB recordings, ffmpeg 8.0): an input ``-ss T`` on
MPEG-TS lands on the first keyframe *after* T, not on T. Everything decoded
from there is shifted by up to one GOP (~1.5 s), and frame numbers derived
from "first output frame = T" are wrong.

Solution:
1. find the last keyframe K <= T from the packet index (ffprobe reads packet
   flags only, nothing is decoded -> fast),
2. input-seek to K - 0.5 s, so ffmpeg lands on K or an earlier keyframe,
3. drop the frames before T precisely inside the filter graph
   (``trim``/``atrim``) or with an output-side ``-ss`` for stream copy.

Time base: all times here are seconds relative to the *first video frame*
(frame index / fps). ffmpeg's ``-ss`` is relative to the container start, so
``video_offset`` (MediaInfo.video_offset) is added to every input seek.
After an input seek to X (container-relative) a frame with index f has the
timestamp ``f/fps - (X - video_offset)`` inside ffmpeg.
"""

from __future__ import annotations

import bisect
import subprocess
from dataclasses import dataclass

from . import fsutil

PRE_ROLL = 0.5   # seconds requested before the keyframe


@dataclass
class SeekPlan:
    input_ss: float     # value for the input -ss (container-relative)
    skip: float         # seconds to drop after the seek to reach the target (trim start / output -ss)
    keyframe: float     # keyframe the decoder starts from (video-relative)


class KeyframeIndex:
    """Keyframe times of the first video stream, loaded lazily per region."""

    def __init__(self, path: str, ffprobe: str = "ffprobe", video_start_time: float = 0.0,
                 video_offset: float = 0.0, chunk: float = 30.0):
        self.path = path
        self.ffprobe = ffprobe
        self.video_start_time = video_start_time
        self.video_offset = video_offset
        self.chunk = chunk
        self._loaded: set[int] = set()
        self._times: list[float] = []

    # --------------------------------------------------------------- loading
    def _load_chunk(self, n: int) -> None:
        if n in self._loaded or n < 0:
            return
        self._loaded.add(n)
        a = self.video_start_time + n * self.chunk
        out = subprocess.run(fsutil.argv(
            [self.ffprobe, "-v", "error", "-select_streams", "v:0",
             "-read_intervals", f"{a:.3f}%{a + self.chunk + 1:.3f}",
             "-show_entries", "packet=pts_time,flags", "-of", "csv=p=0", self.path]),
            capture_output=True, encoding="utf-8", errors="replace", timeout=60, check=True).stdout
        for line in out.splitlines():
            parts = line.split(",")
            if len(parts) >= 2 and "K" in parts[1] and parts[0] not in ("", "N/A"):
                t = round(float(parts[0]) - self.video_start_time, 6)
                i = bisect.bisect_left(self._times, t)
                if i == len(self._times) or abs(self._times[i] - t) > 1e-6:
                    self._times.insert(i, t)

    def _ensure(self, t: float) -> None:
        n = int(t // self.chunk)
        self._load_chunk(n)
        self._load_chunk(n - 1)  # keyframe before t may be in the previous chunk

    def add(self, times) -> None:
        """Inject known keyframe times (tests)."""
        self._times = sorted(set(self._times) | {round(t, 6) for t in times})
        self._loaded = set(range(-1, 10 ** 6))  # mark everything as loaded

    # --------------------------------------------------------------- queries
    def at_or_before(self, t: float) -> float:
        self._ensure(t)
        i = bisect.bisect_right(self._times, t + 1e-6)
        return self._times[i - 1] if i else 0.0

    def at_or_after(self, t: float) -> float | None:
        self._ensure(t)
        self._load_chunk(int(t // self.chunk) + 1)
        i = bisect.bisect_left(self._times, t - 1e-6)
        return self._times[i] if i < len(self._times) else None

    def plan(self, t: float) -> SeekPlan:
        """How to start decoding exactly at time *t*.

        Near the start of the file no seek is done at all (input_ss 0): an input
        seek to e.g. the video offset would land on the *next* keyframe and lose
        the first GOP.
        """
        k = self.at_or_before(t)
        req = k - PRE_ROLL + self.video_offset     # container-relative
        if req <= self.video_offset:
            req = 0.0
        # frame at video time t has timestamp t + video_offset - req after the seek
        return SeekPlan(input_ss=req, skip=max(0.0, t + self.video_offset - req), keyframe=k)
