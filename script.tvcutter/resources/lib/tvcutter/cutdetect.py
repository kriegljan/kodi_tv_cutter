"""Scene cuts: snap a mark to the real cut near it, skip from cut to cut.

Plain Python (stdlib) plus ffmpeg, like the rest of the core. A *boundary* n
lies between frame n-1 and frame n (n = first frame of the new shot).

Cut score, measured on the sample recordings (devtools/cut_eval.py):

* frames are decoded frame-exactly (seek.py) as 64x36 greyscale thumbnails;
* distance of two frames = sqrt(pixel difference x histogram difference). The
  pixel difference alone rates camera pans as cuts, the luminance histogram
  alone misses cuts between scenes of similar brightness;
* "cross" score of a boundary = smallest distance between the two frames
  before and the two frames after it: a single flash frame or a doubled frame
  (25p film broadcast as 50p) gives a small score, a real cut a large one;
* black runs (VOX puts 4 black frames between ads; fades to black) separate
  programmes even without a hard cut: their edges count as cuts.

All 36 verified boundaries of the samples (ad <-> movie, ad <-> ad) scored
above every threshold from 0.05 to 0.30, with 2-4 cuts within +-2 s of a
mark. Which one is the programme boundary is decided by the audio (every ad
boundary had a short dip or silence) and by the kind of mark: for the last
kept frame the earliest edge of a black run / flash, for the first kept frame
the latest.
"""

from __future__ import annotations

import bisect
import math
import operator
import subprocess
import tempfile
import threading
from dataclasses import dataclass
from fractions import Fraction
from typing import Callable

from .ffmpeg import popen_low_priority
from .seek import KeyframeIndex

THUMB_W, THUMB_H = 64, 36
CUT_THRESHOLD = 0.2        # hard cut: cross score >= this (recall 100 % for 0.05 .. 0.30)
KEEP_SCORE = 0.08          # lower scores are not stored (never relevant)
BLACK_PIXEL = 32           # a black frame has at most BLACK_FRACTION of pixels above this
BLACK_FRACTION = 0.02
MIN_BLACK_FRAMES = 3       # shorter runs: flicker in dark scenes
MAX_BLACK_SECONDS = 3.0    # longer runs: a dark scene, not a separator
BLACK_EDGE_SCORE = 0.6     # score of a black-run edge without a hard cut (fade)
BURST_FRAMES = 3           # cuts this close belong to one transition (flash frame, black frames)
BURST_RELATIVE = 0.5       # ... if they reach this fraction of the best score
AUDIO_WEIGHT = 1.0         # score x (1 + weight x min(2, audio gap / 20 dB))

LAST_KEPT, FIRST_KEPT = 1, 2   # mark kinds

_HIST_TABLE = bytes(v >> 3 for v in range(256))   # 32 luminance bins


# ------------------------------------------------------------------ frame scores
def histogram(frame: bytes) -> list[int]:
    t = frame.translate(_HIST_TABLE)
    return [t.count(i) for i in range(32)]


def frame_distance(a: bytes, b: bytes, ha: list[int] | None = None, hb: list[int] | None = None) -> float:
    """0 = identical; ~0.5 and more for a cut between different scenes."""
    n = len(a)
    mad = sum(map(abs, map(operator.sub, a, b))) / n / 255.0 * 4
    ha = ha if ha is not None else histogram(a)
    hb = hb if hb is not None else histogram(b)
    hd = sum(map(abs, map(operator.sub, ha, hb))) / (2 * n)
    return math.sqrt(mad * hd)


_BRIGHT_TABLE = bytes(0 if v <= BLACK_PIXEL else 1 for v in range(256))


def is_black(frame: bytes) -> bool:
    return frame.translate(_BRIGHT_TABLE).count(1) <= BLACK_FRACTION * len(frame)


def cross_scores(frames: list[bytes], first: int, lo: int, hi: int, k: int = 2) -> dict[int, float]:
    """Cross score of the boundaries ``lo .. hi`` (inclusive); *frames* are the
    thumbnails of frames ``first, first+1, ...``. Missing neighbours at the ends
    shrink the window (start / end of the recording)."""
    hists = [histogram(f) for f in frames]
    cache: dict[tuple[int, int], float] = {}

    def dist(i, j):
        key = (i, j)
        if key not in cache:
            cache[key] = frame_distance(frames[i], frames[j], hists[i], hists[j])
        return cache[key]

    out = {}
    last = len(frames) - 1
    for n in range(lo, hi + 1):
        i = n - first
        before = range(max(0, i - k), i)
        after = range(i, min(last, i + k - 1) + 1)
        if not before or not after:
            continue
        out[n] = min(dist(a, b) for a in before for b in after)
    return out


def audio_gap(env: list[float], t: float, rate: int = 50) -> float:
    """dB by which the quietest 20 ms block in ``t +- 0.2 s`` lies below the
    median level of ``t +- 1 s`` (*env*: dB per 20 ms, starting at t=0)."""
    c = int(round(t * rate))
    near = env[max(0, c - rate // 5):max(0, c + rate // 5)]
    ctx = sorted(env[max(0, c - rate):max(0, c + rate)])
    if not near or not ctx:
        return 0.0
    return max(0.0, ctx[len(ctx) // 2] - min(near))


# ------------------------------------------------------------------ scanned data
class _Intervals:
    """Sorted, disjoint, half-open integer intervals [lo, hi)."""

    def __init__(self):
        self.lo: list[int] = []
        self.hi: list[int] = []

    def add(self, lo: int, hi: int) -> None:
        if hi <= lo:
            return
        i = bisect.bisect_left(self.hi, lo)            # first interval that may touch
        j = bisect.bisect_right(self.lo, hi)           # intervals [i, j) touch or overlap
        if i < j:
            lo, hi = min(lo, self.lo[i]), max(hi, self.hi[j - 1])
        self.lo[i:j] = [lo]
        self.hi[i:j] = [hi]

    def contains(self, x: int) -> bool:
        i = bisect.bisect_right(self.lo, x) - 1
        return i >= 0 and x < self.hi[i]

    def run(self, x: int) -> tuple[int, int] | None:
        """The interval containing *x*."""
        i = bisect.bisect_right(self.lo, x) - 1
        return (self.lo[i], self.hi[i]) if i >= 0 and x < self.hi[i] else None

    def gaps(self, lo: int, hi: int) -> list[tuple[int, int]]:
        """Parts of [lo, hi) that are not covered."""
        out, pos = [], lo
        i = max(0, bisect.bisect_right(self.lo, lo) - 1)
        while pos < hi and i < len(self.lo):
            if self.hi[i] <= pos:
                i += 1
                continue
            if self.lo[i] >= hi:
                break
            if self.lo[i] > pos:
                out.append((pos, self.lo[i]))
            pos = max(pos, self.hi[i])
            i += 1
        if pos < hi:
            out.append((pos, hi))
        return out


class CutIndex:
    """Cut scores and black frames of the parts of a recording scanned so far.
    Thread-safe: a background thread fills it, key handlers read it."""

    def __init__(self, fps, last_frame: int):
        self.fps = Fraction(fps).limit_denominator(1001)
        self.last_frame = last_frame
        self.max_black = int(round(MAX_BLACK_SECONDS * self.fps))
        self._boundaries = _Intervals()     # boundaries with a known score
        self._frames = _Intervals()         # frames with a known black flag
        self._scores: dict[int, float] = {}
        self._hard: list[int] = []          # sorted: boundaries with score >= CUT_THRESHOLD
        self._black: set[int] = set()
        self._black_sorted: list[int] = []
        self._lock = threading.RLock()

    # ------------------------------------------------------------- filling
    def add(self, first: int, frames: list[bytes], at_end: bool = False) -> tuple[int, int] | None:
        """Thumbnails of frames ``first ..``; *at_end*: the last one is the last
        frame of the recording. Returns the boundary range [lo, hi) now known."""
        if not frames:
            return None
        end = first + len(frames) - 1
        with self._lock:
            if at_end or end >= self.last_frame:
                self.last_frame = end
                hi = end
            else:
                hi = end - 1                      # boundary end-1 needs frame end as its right neighbour
            lo = 1 if first == 0 else first + 2   # boundary first+2 needs frame first as its left neighbour
        scores = cross_scores(frames, first, lo, hi) if hi >= lo else {}
        black = [first + i for i, f in enumerate(frames) if is_black(f)]
        with self._lock:
            for n, s in scores.items():
                if s >= KEEP_SCORE:
                    if s >= CUT_THRESHOLD and self._scores.get(n, 0.0) < CUT_THRESHOLD:
                        bisect.insort(self._hard, n)
                    self._scores[n] = s
            for f in black:
                if f not in self._black:
                    self._black.add(f)
                    bisect.insort(self._black_sorted, f)
            self._frames.add(first, end + 1)
            if hi >= lo:
                self._boundaries.add(lo, hi + 1)
                return lo, hi + 1
        return None

    def mark_scanned(self, lo: int, hi: int) -> None:
        """Treat boundaries [lo, hi) as scanned without cuts (they could not be
        decoded): a scan must never retry them forever."""
        with self._lock:
            self._boundaries.add(max(1, lo), hi)

    def missing(self, lo: int, hi: int) -> list[tuple[int, int]]:
        """Boundary ranges [a, b) within ``lo .. hi`` (inclusive) not scanned yet."""
        lo, hi = max(1, lo), min(self.last_frame, hi)
        with self._lock:
            return self._boundaries.gaps(lo, hi + 1) if hi >= lo else []

    def scanned_run(self, boundary: int) -> tuple[int, int] | None:
        with self._lock:
            return self._boundaries.run(boundary)

    def frame_run(self, frame: int) -> tuple[int, int] | None:
        with self._lock:
            return self._frames.run(frame)

    # ------------------------------------------------------------- queries
    def score(self, n: int) -> float:
        """Cut score of boundary *n* (0 = no cut or unknown); black-run edges count
        at least BLACK_EDGE_SCORE."""
        with self._lock:
            s = self._scores.get(n, 0.0)
            return max(s, BLACK_EDGE_SCORE) if self.black_edge(n) else s

    def is_black(self, frame: int) -> bool | None:
        with self._lock:
            if not self._frames.contains(frame):
                return None
            return frame in self._black

    def black_run(self, frame: int) -> tuple[int, int] | None:
        """[start, end) of the black run containing *frame*, None if *frame* is not
        black or the run reaches into unscanned frames (unless it is long already)."""
        with self._lock:
            if self.is_black(frame) is not True:
                return None
            s = frame
            while self.is_black(s - 1) and frame - s <= self.max_black:
                s -= 1
            e = frame + 1
            while self.is_black(e) and e - s <= self.max_black:
                e += 1
            if e - s > self.max_black:
                return (s, e)                 # long: a dark scene (exact ends don't matter)
            if (s > 0 and self.is_black(s - 1) is None) or (e <= self.last_frame and self.is_black(e) is None):
                return None                   # not complete yet
            return (s, e)

    def black_edge(self, n: int) -> tuple[int, int] | None:
        """The separating black run if boundary *n* is its start or end."""
        with self._lock:
            before, after = self.is_black(n - 1), self.is_black(n)
            if before is None or after is None or before == after:
                return None
            run = self.black_run(n if after else n - 1)
            if run is None or not MIN_BLACK_FRAMES <= run[1] - run[0] <= self.max_black:
                return None
            return run

    def candidates(self, lo: int, hi: int) -> dict[int, float]:
        """Boundaries in ``lo .. hi`` that may be the cut: hard cuts and black-run edges."""
        with self._lock:
            i = bisect.bisect_left(self._hard, lo)
            j = bisect.bisect_right(self._hard, hi)
            out = {n: self._scores[n] for n in self._hard[i:j]}
            # black-run edges: only where black and non-black frames meet
            i = bisect.bisect_left(self._black_sorted, lo - 1)
            j = bisect.bisect_right(self._black_sorted, hi)
            for b in self._black_sorted[i:j]:
                for n in (b, b + 1):
                    if lo <= n <= hi and n not in out and ((n - 1) in self._black) != (n in self._black) \
                            and self.black_edge(n):
                        out[n] = self.score(n)
            return out

    def stops(self, lo: int, hi: int) -> list[int]:
        """Cuts to stop at when skipping: black-run edges, and hard cuts with only
        the strongest of directly adjacent ones (a flash frame or a fast dissolve
        is one stop)."""
        with self._lock:
            out = []
            for n in sorted(self.candidates(lo, hi)):
                if self.black_edge(n):
                    out.append(n)
                    continue
                s = self._scores[n]
                left, right = self._scores.get(n - 1, 0.0), self._scores.get(n + 1, 0.0)
                if (left >= CUT_THRESHOLD and left >= s) or (right >= CUT_THRESHOLD and right > s):
                    continue
                out.append(n)
            return out

    def next_stop(self, frame: int, direction: int, limit: int) -> tuple[int | None, bool]:
        """The cut after (*direction* +1) or before (-1) *frame* within *limit*
        frames: ``(stop, True)``, ``(None, True)`` if there is none, ``(None, False)``
        if it is not known yet (scan more, see :meth:`frontier`)."""
        with self._lock:
            if direction > 0:
                first = frame + 1
                if first > self.last_frame:
                    return None, True
                run = self._boundaries.run(first)
                end = run[1] if run else first           # first unscanned boundary
                stops = self.stops(first, min(end - 1, frame + limit))
                if stops:
                    return stops[0], True
                return None, end > self.last_frame or end - frame > limit
            first = frame - 1
            if first < 1:
                return None, True
            run = self._boundaries.run(first)
            start = run[0] if run else first + 1         # boundaries >= start are scanned
            stops = self.stops(max(start, frame - limit), first)
            if stops:
                return stops[-1], True
            return None, start <= 1 or frame - start >= limit

    def frontier(self, frame: int, direction: int) -> int:
        """First boundary not scanned yet after (+1) / before (-1) *frame*."""
        with self._lock:
            if direction > 0:
                run = self._boundaries.run(frame + 1)
                return run[1] if run else frame + 1
            run = self._boundaries.run(frame - 1)
            return run[0] - 1 if run else frame - 1

    def count_stops(self, lo: int, hi: int) -> int:
        return len(self.stops(lo, hi))


# ------------------------------------------------------------------ choosing the cut
@dataclass
class Snap:
    boundary: int          # the cut (first frame of the new shot)
    score: float
    second: float          # best score of another candidate (ambiguity)
    candidates: list[int]


def choose_cut(index: CutIndex, cands: dict[int, float], mark: int, kind: int,
               gaps: dict[int, float] | None = None) -> Snap | None:
    """Pick the cut a mark at boundary *mark* meant: best score (boosted by an
    audio gap), then the edge of its transition on the side of the removed part."""
    if not cands:
        return None
    gaps = gaps or {}

    def eff(n):
        return cands[n] * (1.0 + AUDIO_WEIGHT * min(2.0, gaps.get(n, 0.0) / 20.0))

    ranked = sorted(cands, key=lambda n: (-eff(n), abs(n - mark)))
    best = ranked[0]
    second = max((eff(n) for n in cands if abs(n - best) > BURST_FRAMES + 1), default=0.0)
    cur, ref = best, cands[best]
    step = -1 if kind == LAST_KEPT else 1
    moved = True
    while moved:
        moved = False
        run = index.black_edge(cur)
        if run:
            target = run[0] if kind == LAST_KEPT else run[1]
            if target != cur:
                cur, moved = target, True
                continue
        for k in range(1, BURST_FRAMES + 1):
            j = cur + step * k
            if index.score(j) >= BURST_RELATIVE * ref:
                cur, moved = j, True
                break
    return Snap(boundary=cur, score=eff(best), second=second, candidates=sorted(cands))


def jump_origin(here: int, direction: int, last_jump: tuple[int, float] | None, now: float,
                hold: float = 3.0) -> int:
    """Where a cut jump starts while playing. Kodi's position after a jump may
    lie a little before the target (inexact seek) or after it (playback went
    on): within *hold* seconds, the previous target counts instead, so
    repeated presses move on from cut to cut."""
    if last_jump is not None and now - last_jump[1] < hold:
        return max(here, last_jump[0]) if direction > 0 else min(here, last_jump[0])
    return here


# ------------------------------------------------------------------ ffmpeg
class ThumbDecoder:
    """Frame-exact 64x36 greyscale thumbnails via ffmpeg (low priority)."""

    def __init__(self, ffmpeg: str, src: str, keyframes: KeyframeIndex, fps, nice: int = 10,
                 threads: int = 1):
        self.ffmpeg = ffmpeg
        self.src = src
        self.keyframes = keyframes
        self.fps = Fraction(fps).limit_denominator(1001)
        self.nice = nice
        self.threads = threads

    def command(self, first: int, count: int) -> list[str]:
        plan = self.keyframes.plan(float(Fraction(first) / self.fps))
        trim = max(0.0, plan.skip - float(Fraction(1, 2) / self.fps))   # half a frame of slack
        return [self.ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error",
                *(["-threads", str(self.threads)] if self.threads else []),
                "-ss", f"{plan.input_ss:.5f}", "-i", self.src, "-map", "0:v:0", "-an", "-sn", "-dn",
                "-vf", f"trim=start={trim:.5f},setpts=PTS-STARTPTS,"
                       f"scale={THUMB_W}:{THUMB_H}:flags=area,format=gray",
                "-fps_mode", "passthrough", "-frames:v", str(count), "-f", "rawvideo", "-"]

    def __call__(self, first: int, count: int,
                 cancelled: Callable[[], bool] | None = None) -> list[bytes] | None:
        """Frames ``first .. first+count-1`` (fewer at the end of the recording);
        None if *cancelled()* became true (ffmpeg is killed)."""
        size = THUMB_W * THUMB_H
        out: list[bytes] = []
        with tempfile.TemporaryFile() as err:
            proc = popen_low_priority(self.command(first, count), self.nice,
                                      stdout=subprocess.PIPE, stderr=err)
            try:
                while len(out) < count:
                    if cancelled is not None and cancelled():
                        return None
                    buf = proc.stdout.read(size)
                    if len(buf) < size:
                        break
                    out.append(buf)
                proc.stdout.close()
                proc.wait(timeout=30)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
            if proc.returncode != 0 and not out:
                err.seek(0)
                raise RuntimeError(f"ffmpeg failed: {err.read().decode('utf-8', 'replace').strip()[-1000:]}")
        return out


# ------------------------------------------------------------------ scanning on demand
class CutFinder:
    """Scans the recording where cuts are needed (one chunk at a time, so a
    background thread can be interrupted between chunks).

    *decode(first, count, cancelled)* -> thumbnails (see :class:`ThumbDecoder`);
    *audio(start, duration)* -> loudness envelope (dB per 20 ms) or None.
    """

    def __init__(self, fps, last_frame: int, decode, audio=None, chunk_seconds: float = 5.0,
                 ahead_cuts: int = 2, ahead_seconds: float = 60.0, behind_seconds: float = 30.0,
                 jump_seconds: float = 600.0):
        self.fps = Fraction(fps).limit_denominator(1001)
        self.index = CutIndex(self.fps, last_frame)
        self.decode = decode
        self.audio = audio
        self.chunk = max(8, int(round(chunk_seconds * self.fps)))
        self.ahead_cuts = ahead_cuts
        self.ahead = int(round(ahead_seconds * self.fps))
        self.behind = int(round(behind_seconds * self.fps))
        self.jump_limit = int(round(jump_seconds * self.fps))
        self.last_error: Exception | None = None

    # ------------------------------------------------------------- scanning
    def scan(self, lo: int, hi: int, cancelled=None) -> bool:
        """Scan the boundaries [lo, hi). False if cancelled."""
        idx = self.index
        lo, hi = max(1, lo), min(idx.last_frame + 1, hi)
        if hi <= lo:
            return True
        first = max(0, lo - 2)
        count = hi - first + 1                  # up to frame hi (right neighbour of boundary hi-1)
        try:
            frames = self.decode(first, count, cancelled)
        except Exception as ex:                 # broken spot / ffmpeg error: skip this part
            self.last_error = ex
            idx.mark_scanned(lo, hi)
            return True
        if frames is None:
            return False
        # fewer frames than asked: the end of the recording (duration * fps is an estimate)
        # - or a part ffmpeg cannot decode, which is then skipped
        short = len(frames) < count
        near_end = first + count - 1 >= idx.last_frame - 5 * self.fps
        idx.add(first, frames, at_end=short and near_end)
        if short and not near_end:
            idx.mark_scanned(lo, hi)
        return True

    def ensure(self, lo: int, hi: int, cancelled=None) -> bool:
        """Scan all boundaries in ``lo .. hi`` (inclusive)."""
        for a, b in self.index.missing(lo, hi):
            for c in range(a, b, self.chunk):
                if not self.scan(c, min(b, c + self.chunk), cancelled):
                    return False
        return True

    def _scan_towards(self, frame: int, direction: int, cancelled) -> bool:
        """Scan the next chunk after / before what is known around *frame*."""
        f = self.index.frontier(frame, direction)
        if direction > 0:
            return self.scan(f, f + self.chunk, cancelled)
        return self.scan(max(1, f - self.chunk + 1), f + 1, cancelled)

    def find_stop(self, frame: int, direction: int, cancelled=None, limit: int | None = None) -> int | None:
        """The next cut after / before *frame*, scanning as far as needed."""
        limit = self.jump_limit if limit is None else limit
        for _ in range(limit // self.chunk + 10):     # each round scans one more chunk
            stop, done = self.index.next_stop(frame, direction, limit)
            if done:
                return stop
            if cancelled is not None and cancelled():
                return None
            if not self._scan_towards(frame, direction, cancelled):
                return None
        return None

    def prefetch_step(self, frame: int, cancelled=None) -> bool:
        """One chunk of work towards knowing *ahead_cuts* cuts after and before
        *frame*. False: nothing to do."""
        idx = self.index
        for direction, reach in ((1, self.ahead), (-1, self.behind)):
            f = idx.frontier(frame, direction)
            if direction > 0:
                if f > idx.last_frame or f - frame > reach:
                    continue
                if idx.count_stops(frame + 1, f - 1) >= self.ahead_cuts:
                    continue
            else:
                if f < 1 or frame - f > reach:
                    continue
                if idx.count_stops(f + 1, frame - 1) >= self.ahead_cuts:
                    continue
            self._scan_towards(frame, direction, cancelled)
            return True
        return False

    # ------------------------------------------------------------- snapping
    def refine(self, mark: int, kind: int, radius: int, cancelled=None) -> Snap | None:
        """The cut a mark at boundary *mark* (kind LAST_KEPT: last kept frame + 1,
        FIRST_KEPT: first kept frame) meant, searched within +-*radius* frames."""
        idx = self.index
        lo, hi = max(1, mark - radius), min(idx.last_frame, mark + radius)
        margin = BURST_FRAMES + 2
        if not self.ensure(lo - margin, hi + margin, cancelled):
            return None
        if not self._complete_black_runs(lo, hi, cancelled):
            return None
        cands = idx.candidates(lo, hi)
        if not cands:
            return None
        return choose_cut(idx, cands, mark, kind, self._audio_gaps(cands))

    def _complete_black_runs(self, lo: int, hi: int, cancelled) -> bool:
        """A black run at the edge of the scanned window: scan on until it ends
        (its edges are candidates, its length decides whether it separates)."""
        idx = self.index
        for _ in range(4):
            run = idx.frame_run(lo)
            more = False
            if run and run[0] > 0 and idx.is_black(run[0]) and lo - run[0] <= idx.max_black:
                if not self.scan(max(1, run[0] - self.chunk), run[0] + 2, cancelled):
                    return False
                more = True
            run = idx.frame_run(hi)
            if run and run[1] <= idx.last_frame and idx.is_black(run[1] - 1) and run[1] - hi <= idx.max_black:
                if not self.scan(run[1] - 1, run[1] + self.chunk, cancelled):
                    return False
                more = True
            if not more:
                return True
        return True

    def _audio_gaps(self, cands: dict[int, float]) -> dict[int, float]:
        if self.audio is None or not cands:
            return {}
        t0 = max(0.0, float(Fraction(min(cands)) / self.fps) - 1.2)
        t1 = float(Fraction(max(cands)) / self.fps) + 1.2
        try:
            env = self.audio(t0, t1 - t0)
        except Exception:   # no audio stream, ffmpeg error: decide on the picture alone
            return {}
        if not env:
            return {}
        return {n: audio_gap(env, float(Fraction(n) / self.fps) - t0) for n in cands}
