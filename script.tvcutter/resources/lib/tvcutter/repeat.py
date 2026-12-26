"""Detect a repeat of already-shown movie after a commercial break.

Private channels often replay the last seconds/minutes before the break once
the movie resumes. Given a cut (``start`` = first removed frame, ``end`` =
first kept frame after the ad), the content right before ``start`` re-appears
somewhere after ``end``; the cut end should move to the frame right after
that re-appearance.

1. Coarse (audio): loudness envelope (dB per 20 ms, computed by ffmpeg) of the
   last few seconds before the cut is correlated against the envelope of the
   first minutes after the cut. Pure Python, a few hundred thousand
   multiply-adds -> well below a second even on a Raspberry Pi 3.
2. Fine (video): the last kept frame is compared with tiny greyscale frames
   around the coarse match; the best match + 1 frame is the new cut end.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from fractions import Fraction

from .ffmpeg import run_low_priority
from .seek import KeyframeIndex

ENVELOPE_RATE = 50          # envelope samples per second (20 ms blocks)
SILENCE_DB = -90.0
THUMB_W, THUMB_H = 32, 18   # frame size for the video refinement


@dataclass
class RepeatMatch:
    repeat_end: float       # seconds after cut end where the repeated part ends
    score: float            # normalized correlation of the audio template, 0..1
    second_best: float      # best score outside the peak (ambiguity check)


# ------------------------------------------------------------------ pure algorithm
def _normalize(values: list[float]) -> list[float] | None:
    n = len(values)
    mean = sum(values) / n
    centered = [v - mean for v in values]
    norm = math.sqrt(sum(v * v for v in centered))
    if norm < 1e-9:
        return None  # flat signal (e.g. silence) can't be matched
    return [v / norm for v in centered]


def correlate(template: list[float], signal: list[float]) -> list[float]:
    """Normalized cross-correlation of *template* at every offset of *signal*."""
    t = _normalize(template)
    m = len(template)
    if t is None or len(signal) < m:
        return []
    scores = []
    # running sums for the per-window normalization of the signal
    s_sum = sum(signal[:m])
    s_sq = sum(v * v for v in signal[:m])
    for k in range(len(signal) - m + 1):
        if k:
            old, new = signal[k - 1], signal[k + m - 1]
            s_sum += new - old
            s_sq += new * new - old * old
        var = s_sq - s_sum * s_sum / m
        if var <= 1e-9:
            scores.append(0.0)
            continue
        # template is zero-mean, so the window mean drops out of the dot product
        dot = 0.0
        for i in range(m):
            dot += t[i] * signal[k + i]
        scores.append(dot / math.sqrt(var))
    return scores


def decimate(values: list[float], factor: int) -> list[float]:
    """Average blocks of *factor* samples."""
    if factor <= 1:
        return list(values)
    return [sum(values[i:i + factor]) / factor for i in range(0, len(values) - factor + 1, factor)]


def find_repeat(before: list[float], after: list[float], rate: float = ENVELOPE_RATE,
                template_seconds: float = 8.0, min_score: float = 0.8,
                min_margin: float = 0.15, min_offset_seconds: float = 1.0) -> RepeatMatch | None:
    """Find where the end of *before* re-occurs in *after*.

    *before*: envelope ending exactly at the cut start (last kept frame).
    *after*: envelope starting at the cut end (first kept frame).
    Returns the time (relative to the start of *after*) where the repeated
    content ends, or None if there is no convincing repeat.
    """
    m = int(template_seconds * rate)
    if len(before) < m or len(after) < m:
        return None
    # stage 1: coarse search on a decimated envelope (~10 Hz), whole range
    factor = max(1, int(rate // 10))
    coarse = correlate(decimate(before[-m:], factor), decimate(after, factor))
    if not coarse:
        return None
    ck = max(range(len(coarse)), key=coarse.__getitem__)
    guard = 2  # coarse samples around the peak excluded from the ambiguity check
    others = [s for k, s in enumerate(coarse) if abs(k - ck) > guard]
    second = max(others) if others else 0.0
    # stage 2: full resolution, only around the coarse peak
    lo = max(0, (ck - 2) * factor)
    hi = min(len(after), (ck + 3) * factor + m)
    fine = correlate(before[-m:], after[lo:hi])
    if not fine:
        return None
    fk = max(range(len(fine)), key=fine.__getitem__)
    best_k, best = lo + fk, fine[fk]
    end = (best_k + m) / rate
    if best < min_score or best - second < min_margin or end < min_offset_seconds:
        return None
    return RepeatMatch(repeat_end=end, score=best, second_best=second)


def frame_distance(a: bytes, b: bytes) -> float:
    """Mean absolute difference of two equally sized greyscale images (0..255)."""
    return sum(abs(x - y) for x, y in zip(a, b)) / max(1, len(a))


def best_matching_frame(reference: bytes, candidates: list[bytes]) -> tuple[int, float]:
    dists = [frame_distance(reference, c) for c in candidates]
    i = min(range(len(dists)), key=dists.__getitem__)
    return i, dists[i]


# ------------------------------------------------------------------ ffmpeg I/O
_RMS_RE = re.compile(r"RMS_level=(-?inf|-?[\d.]+)")


def parse_envelope(text: str) -> list[float]:
    values = []
    for m in _RMS_RE.finditer(text):
        v = m.group(1)
        values.append(SILENCE_DB if "inf" in v else max(SILENCE_DB, float(v)))
    return values


def envelope_command(ffmpeg: str, src: str, keyframes: KeyframeIndex, start: float,
                     duration: float, rate: int = ENVELOPE_RATE) -> list[str]:
    """Loudness envelope of ``[start, start+duration]`` (video-relative seconds)."""
    plan = keyframes.plan(max(0.0, start))
    samples = 8000 // rate
    return [ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error",
            "-ss", f"{plan.input_ss:.5f}", "-i", src,
            "-map", "0:a:0", "-vn", "-sn", "-dn",
            "-af", (f"atrim=start={plan.skip:.5f}:duration={duration:.3f},asetpts=PTS-STARTPTS,"
                    f"aresample=8000,aformat=channel_layouts=mono,"
                    f"asetnsamples=n={samples}:p=0,astats=metadata=1:reset=1,"
                    f"ametadata=print:key=lavfi.astats.Overall.RMS_level:file=-"),
            "-f", "null", "-"]


def audio_envelope(ffmpeg: str, src: str, keyframes: KeyframeIndex, start: float,
                   duration: float, nice: int = 10) -> list[float]:
    out = run_low_priority(envelope_command(ffmpeg, src, keyframes, start, duration), nice, timeout=120)
    return parse_envelope(out.decode("utf-8", "replace"))


def thumbs_command(ffmpeg: str, src: str, keyframes: KeyframeIndex, fps, first_frame: int,
                   count: int) -> list[str]:
    fps = Fraction(fps).limit_denominator(1001)
    plan = keyframes.plan(float(Fraction(first_frame) / fps))
    trim = max(0.0, plan.skip - float(Fraction(1, 2) / fps))
    return [ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error",
            "-ss", f"{plan.input_ss:.5f}", "-i", src, "-map", "0:v:0",
            "-vf", f"trim=start={trim:.5f},setpts=PTS-STARTPTS,scale={THUMB_W}:{THUMB_H},format=gray",
            "-fps_mode", "passthrough", "-frames:v", str(count), "-f", "rawvideo", "-"]


def gray_thumbs(ffmpeg: str, src: str, keyframes: KeyframeIndex, fps, first_frame: int,
                count: int, nice: int = 10) -> list[bytes]:
    raw = run_low_priority(thumbs_command(ffmpeg, src, keyframes, fps, first_frame, count),
                           nice, timeout=120)
    size = THUMB_W * THUMB_H
    return [raw[i:i + size] for i in range(0, len(raw) - size + 1, size)]


@dataclass
class RepeatResult:
    new_end_frame: int      # first frame to keep (after the repeat)
    repeat_seconds: float   # length of the skipped repeat
    score: float


def detect_repeat(ffmpeg: str, src: str, fps, keyframes: KeyframeIndex, cut_start: float,
                  cut_end: float, search_seconds: float = 180.0, template_seconds: float = 8.0,
                  nice: int = 10) -> RepeatResult | None:
    """Full detection for one cut.

    *cut_start* = first removed frame, *cut_end* = first kept frame (seconds,
    video-relative). Returns the proposed new first kept frame.
    """
    fps = Fraction(fps).limit_denominator(1001)
    pre_len = template_seconds + 1
    before = audio_envelope(ffmpeg, src, keyframes, cut_start - pre_len, pre_len, nice)
    after = audio_envelope(ffmpeg, src, keyframes, cut_end, search_seconds, nice)
    match = find_repeat(before, after, template_seconds=template_seconds)
    if match is None:
        return None
    to_frame = lambda t: round(Fraction(t).limit_denominator(10 ** 6) * fps)  # noqa: E731
    last_kept = to_frame(cut_start) - 1
    first_kept = to_frame(cut_end)
    end_frame = to_frame(cut_end + match.repeat_end)  # first frame after the repeated part
    # refine: locate the repeated copy of the last kept frame within +-1 s
    window = int(round(fps))
    ref = gray_thumbs(ffmpeg, src, keyframes, fps, last_kept, 1, nice)
    first_cand = max(first_kept, end_frame - 1 - window)
    cands = gray_thumbs(ffmpeg, src, keyframes, fps, first_cand, 2 * window + 1, nice)
    if ref and cands:
        i, _ = best_matching_frame(ref[0], cands)
        end_frame = first_cand + i + 1
    return RepeatResult(new_end_frame=end_frame,
                        repeat_seconds=float((end_frame - first_kept) / fps),
                        score=match.score)
