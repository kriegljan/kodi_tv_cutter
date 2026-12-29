"""Is the sound still there? A coarse check of a finished cut (kodiui/cutjob.py runs it).

Why: cuts of some MediaPortal HD recordings came out without sound (reported
2026-12, cause not found: MediaPortal's recorder was simulated - timestamps rebased
to 0, a start in the middle of a GOP, audio moving to another PID after a PMT
change - and the sound survived every time). The check makes such a cut visible
instead of silent, and its numbers go into the log for the diagnosis.

It must not flag correct cuts, so it is deliberately coarse:

* windows: up to 10 stretches of 20 s spread over the cut, each compared with the
  same stretch of the recording (read with ffprobe, nothing is decoded - seconds,
  not minutes, even for HD files on a USB disk).
* coverage: seconds covered by the packets of each audio track in a window. Tracks
  are not paired (a PMT change can add or reorder tracks); only the best track
  counts, summed over the windows. Comparing with the *recording* means a track
  that is legitimately absent there (an audio-description track outside its
  programme, reception dropouts) is no defect of the cut.
* interleaving: how far the sound runs ahead of the picture in file order, at the
  start of the cut and in the windows. A player reading the file in order (Kodi)
  needs both close together; smart cut's mux once wrote all audio of a part before
  its second video frame (see SmartCutter.mux) - the sound was all there.
* decode (optional, settings > Cutting, expert level): 4 s of every audio track of
  the cut at three of the windows must decode - catches packets that are there but
  cannot be played (e.g. a track whose PID changed codec).

Verdict: OK if some track of the cut covers at least half of what the best track
of the recording covers in the same windows (and, with the decode test, decodes at
most places) and the sound is at most LEAD_LIMIT ahead of the picture.
INCONCLUSIVE if the recording has hardly any sound there or audio timestamps jump
backwards (coverage is unreliable then). Otherwise SUSPECT: cutjob also makes a
keyframe cut, keeps the better one and warns - nothing is deleted because of it.
"""

from __future__ import annotations

import math
import re
import statistics
import sys
from array import array
from dataclasses import dataclass, field
from typing import Callable, Sequence

from .ffmpeg import run_low_priority
from .probe import MediaInfo, probe

OK, SUSPECT, INCONCLUSIVE = "ok", "suspect", "inconclusive"
MIN_SHARE = 0.5        # best track of the cut / best track of the recording
LEAD_LIMIT = 5.0       # seconds the sound may run ahead of the picture in file order
                       # (measured: keyframe cut <= 0.7 s, fixed smart cut <= 0.05 s)
START_PACKETS = 4000   # packets read from the start of the cut for the interleaving
WINDOWS = 10
WINDOW = 20.0          # seconds
MARGIN = 3.0           # read this much before a window: MPEG-TS seeks land up to a GOP late
GAP = 1.0              # seconds without packets that count as a gap (log only)
JUMP = 1.0             # a backward timestamp step larger than this makes coverage unreliable
DECODE_SECONDS = 4.0
DECODE_RATE = 8000     # Hz, mono s16 - enough to see whether anything decodes
# ffmpeg decodes some video while opening a file; those messages are not about the sound
NOT_MINE = re.compile(r"\[(h264|hevc|mpeg2video|mpeg1video|mpeg4) @ |Last message repeated")


@dataclass
class Coverage:
    covered: float = 0.0     # seconds with packets
    packets: int = 0
    gaps: int = 0            # gaps longer than GAP
    longest_gap: float = 0.0
    jumps: int = 0           # backward timestamp steps longer than JUMP

    def add(self, other: "Coverage") -> None:
        self.covered += other.covered
        self.packets += other.packets
        self.gaps += other.gaps
        self.longest_gap = max(self.longest_gap, other.longest_gap)
        self.jumps += other.jumps


@dataclass
class Window:
    cut_at: float          # seconds into the cut
    source_at: float       # seconds into the recording (relative to its first video frame)
    length: float
    source_best: float = 0.0
    cut_best: float = 0.0


@dataclass
class Decoded:
    stream: int            # stream index in the cut
    at: float              # seconds into the cut
    share: float           # decoded / expected samples
    level: float           # RMS in dBFS (-inf: nothing decoded or digital silence)
    error: str = ""


@dataclass
class AudioCheck:
    verdict: str
    reason: str
    windows: list[Window] = field(default_factory=list)
    source: dict[int, Coverage] = field(default_factory=dict)   # stream index -> coverage over the windows
    cut: dict[int, Coverage] = field(default_factory=dict)
    decoded: list[Decoded] = field(default_factory=list)
    source_labels: dict[int, str] = field(default_factory=dict)
    cut_labels: dict[int, str] = field(default_factory=dict)
    cut_summary: list[str] = field(default_factory=list)
    lead: float = 0.0             # seconds the sound runs ahead of the picture (file order)
    notes: list[str] = field(default_factory=list)   # windows that could not be read etc.

    def plays(self, stream: int) -> bool:
        return plays(stream, self.decoded)

    @property
    def score(self) -> float:
        """Seconds of sound of the best playable track of the cut (to compare two
        cuts); 0 if the sound runs too far ahead of the picture."""
        if self.lead > LEAD_LIMIT:
            return 0.0
        return max((c.covered for s, c in self.cut.items() if self.plays(s)), default=0.0)

    def lines(self, what: str) -> list[str]:
        out = [f"sound check of the {what}: {self.verdict.upper()} - {self.reason}",
               f"  the sound runs at most {self.lead:.2f} s ahead of the picture in the cut file"]
        out += [f"  {note}" for note in self.notes]
        for w in self.windows:
            out.append(f"  {w.length:.0f} s at {w.cut_at:.1f} s of the cut ({w.source_at:.1f} s of the recording): "
                       f"sound {w.cut_best:.1f} s in the cut, {w.source_best:.1f} s in the recording")
        for name, coverage, labels in (("recording", self.source, self.source_labels),
                                       ("cut", self.cut, self.cut_labels)):
            for s, c in sorted(coverage.items()):
                out.append(f"  {name} #{s} {labels.get(s, '?')}: {c.covered:.1f} s, {c.packets} packets, "
                           f"{c.gaps} gaps (longest {c.longest_gap:.1f} s), {c.jumps} jumps back")
        for d in self.decoded:
            out.append(f"  decoding cut #{d.stream} at {d.at:.1f} s: {d.share:.0%} of the samples, "
                       f"level {d.level:.1f} dB" + (f" - {d.error}" if d.error else ""))
        out += [f"  cut file: {line}" for line in self.cut_summary]
        return out


# ---------------------------------------------------------------------------- pure parts
def parse_packets(text: str) -> dict[int, list[tuple[float, float | None]]]:
    """``ffprobe -show_entries packet=stream_index,pts_time,duration_time -of compact=p=0``
    -> stream index -> [(pts, duration)] in file order."""
    packets: dict[int, list[tuple[float, float | None]]] = {}
    for stream, pts, duration in packet_list(text):
        packets.setdefault(stream, []).append((pts, duration))
    return packets


def packet_list(text: str) -> list[tuple[int, float, float | None]]:
    """The same as a list of (stream index, pts, duration) in file order - sorted by
    byte position if ffprobe gave one: it returns a video frame only when the next
    one starts, after packets that lie behind it in the file."""
    packets, positions = [], []
    for line in text.splitlines():
        fields = dict(kv.split("=", 1) for kv in line.strip().split("|") if "=" in kv)
        try:
            stream, pts = int(fields["stream_index"]), float(fields["pts_time"])
        except (KeyError, ValueError):
            continue                                   # no timestamp: nothing to place
        try:
            duration = float(fields.get("duration_time", ""))
        except ValueError:
            duration = None
        packets.append((stream, pts, duration))
        try:
            positions.append(int(fields.get("pos", "")))
        except ValueError:
            positions.append(None)
    if packets and None not in positions:
        packets = [p for _, _, p in sorted(zip(positions, range(len(packets)), packets))]
    return packets


def audio_lead(packets: Sequence[tuple[int, float, float | None]], video: int, audio: set[int]) -> float:
    """How far (seconds) audio packets run ahead of the video in file order: the
    largest audio pts minus the latest video pts before it (0 if never ahead)."""
    latest, lead = None, 0.0
    for stream, pts, _ in packets:
        if stream == video:
            latest = pts if latest is None else max(latest, pts)
        elif stream in audio and latest is not None:
            lead = max(lead, pts - latest)
    return lead


def coverage(packets: Sequence[tuple[float, float | None]], start: float | None = None,
             end: float | None = None) -> Coverage:
    """How well one track's packets (pts, duration; file order) cover [start, end)."""
    c = Coverage()
    known = [d for _, d in packets if d]
    default = statistics.median(known) if known else 0.024
    spans, previous = [], None
    for pts, duration in packets:
        if previous is not None and pts < previous - JUMP:
            c.jumps += 1
        previous = pts
        a, b = pts, pts + (duration or default)
        if start is not None:
            a = max(a, start)
        if end is not None:
            b = min(b, end)
        if b > a:
            spans.append((a, b))
    spans.sort()
    last = None
    for a, b in spans:
        if last is not None and a > last + GAP:
            c.gaps += 1
            c.longest_gap = max(c.longest_gap, a - last)
        if last is None or a >= last:
            c.covered += b - a
        elif b > last:
            c.covered += b - last
        last = b if last is None else max(last, b)
    c.packets = len(spans)
    return c


def sample_windows(segments: Sequence[tuple[float, float]], count: int = WINDOWS,
                   length: float = WINDOW) -> list[Window]:
    """Up to *count* windows spread evenly over the kept parts, each inside one part."""
    total = sum(e - s for s, e in segments)
    if total <= 0:
        return []
    n = max(1, min(count, int(total // (1.5 * length))))
    windows: dict[float, Window] = {}
    for i in range(n):
        center, pos = (i + 0.5) * total / n, 0.0
        for k, (s, e) in enumerate(segments):
            part = e - s
            if center < pos + part or k == len(segments) - 1:
                w = min(length, part)
                offset = min(max(center - pos - w / 2, 0.0), part - w)
                windows.setdefault(round(pos + offset, 3), Window(pos + offset, s + offset, w))
                break
            pos += part
    return list(windows.values())


def plays(stream: int, decoded: Sequence[Decoded]) -> bool:
    """True unless the decode test ran for the stream and failed at most places."""
    results = [d for d in decoded if d.stream == stream]
    if not results:
        return True
    return 2 * sum(1 for d in results if d.share >= MIN_SHARE) > len(results)


def judge(windows: Sequence[Window], source: dict[int, Coverage], cut: dict[int, Coverage],
          decoded: Sequence[Decoded] = (), lead: float = 0.0) -> tuple[str, str]:
    sampled = sum(w.length for w in windows)
    source_best = max((c.covered for c in source.values()), default=0.0)
    if any(c.jumps for c in source.values()) or any(c.jumps for c in cut.values()):
        return INCONCLUSIVE, "audio timestamps jump back - not comparable"
    if source_best < max(1.0, 0.2 * sampled):
        return INCONCLUSIVE, f"the recording has hardly any sound there ({source_best:.1f} s of {sampled:.0f} s)"
    best = max((c.covered for s, c in cut.items() if plays(s, decoded)), default=0.0)
    found = (f"best track of the cut {best:.1f} s of sound, of the recording {source_best:.1f} s "
             f"(in {len(windows)} windows, {sampled:.0f} s)")
    if best < MIN_SHARE * source_best:
        return SUSPECT, found
    if lead > LEAD_LIMIT:
        return SUSPECT, f"the sound runs {lead:.1f} s ahead of the picture in the file - {found}"
    return OK, found


def level_db(raw: bytes) -> float:
    samples = array("h")
    samples.frombytes(raw[:len(raw) // 2 * 2])
    if sys.byteorder == "big":
        samples.byteswap()
    if not samples:
        return -math.inf
    rms = math.sqrt(sum(x * x for x in samples) / len(samples))
    return 20 * math.log10(rms / 32768) if rms > 0 else -math.inf


# ---------------------------------------------------------------------------- with ffprobe/ffmpeg
def read_packets(path: str, ffprobe: str, interval: str, audio_only: bool, nice: int = 15,
                 should_cancel: Callable[[], bool] | None = None) -> list[tuple[int, float, float | None]]:
    """Packets (file order) of an ffprobe ``-read_intervals`` interval, e.g. "12.0%32.0"
    (container timestamps) or "%+#4000" (the first 4000 packets)."""
    select = ["-select_streams", "a"] if audio_only else []
    out = run_low_priority([ffprobe, "-v", "error", *select, "-read_intervals", interval,
                            "-show_entries", "packet=stream_index,pts_time,duration_time,pos",
                            "-of", "compact=p=0", path], nice, timeout=300, should_cancel=should_cancel)
    return packet_list(out.decode("utf-8", "replace"))


def decode_sample(ffmpeg: str, path: str, track: int, stream: int, at: float, seconds: float,
                  nice: int = 15, should_cancel: Callable[[], bool] | None = None) -> Decoded:
    """Decode *seconds* of audio track *track* (0:a:N; stream index *stream*) from *at*."""
    errors: list[str] = []
    try:
        raw = run_low_priority([ffmpeg, "-hide_banner", "-nostdin", "-v", "error", "-ss", f"{at:.3f}",
                                "-i", path, "-map", f"0:a:{track}", "-t", f"{seconds:.3f}", "-ac", "1",
                                "-ar", str(DECODE_RATE), "-f", "s16le", "-"], nice, timeout=120,
                               should_cancel=should_cancel, on_stderr=errors.append)
    except RuntimeError as e:
        return Decoded(stream, at, 0.0, -math.inf, str(e).strip().splitlines()[-1][:200])
    mine = [line for text in errors for line in text.splitlines()
            if line.strip() and not NOT_MINE.search(line)]
    return Decoded(stream, at, len(raw) / 2 / (seconds * DECODE_RATE), level_db(raw),
                   mine[0].strip()[:200] if mine else "")


def _labels(info: MediaInfo) -> dict[int, str]:
    return {s.index: " ".join(x for x in (s.codec_name, s.language) if x) for s in info.streams}


def check_audio(src: str, info: MediaInfo, segments: Sequence[tuple[float, float]], out: str,
                ffmpeg: str, ffprobe: str, decode: bool = False, nice: int = 15,
                should_cancel: Callable[[], bool] | None = None,
                progress: Callable[[float], None] | None = None) -> AudioCheck:
    """Compare the sound of cut *out* with recording *src* (*info*). *segments*: the
    kept parts as cut, in seconds relative to the recording's first video frame."""
    segments = [(float(s), float(e)) for s, e in segments]   # Fractions don't format with :.3f before 3.12
    cut_info = probe(out, ffprobe, require_fps=False)
    result = AudioCheck(INCONCLUSIVE, "", source_labels=_labels(info), cut_labels=_labels(cut_info),
                        cut_summary=cut_info.summary)
    if not cut_info.fps:      # seen with a badly interleaved cut: the video parameters were not found
        result.notes.append("ffprobe cannot tell the frame rate of the cut (video parameters not found)")
    if not info.audio_streams:
        result.reason = "the recording has no audio track"
        return result
    cut_audio = {s.index for s in cut_info.audio_streams}
    cut_video = cut_info.video_index
    result.windows = sample_windows(segments)
    places = result.windows[:1] + result.windows[len(result.windows) // 2:][:1] + result.windows[-1:]
    places = list({w.cut_at: w for w in places}.values()) if decode else []
    steps = 1 + len(result.windows) + len(places) * len(cut_info.audio_streams)
    done = 0

    def step():
        nonlocal done
        done += 1
        if progress:
            progress(done / steps)

    # the start of the cut: where an interleaving fault shows first
    start = read_packets(out, ffprobe, f"%+#{START_PACKETS}", False, nice, should_cancel)
    result.lead = audio_lead(start, cut_video, cut_audio)
    step()
    readable = []
    for w in result.windows:
        try:
            a = info.video_start_time + w.source_at
            source = read_packets(src, ffprobe, f"{max(0.0, a - MARGIN):.3f}%{a + w.length + 1.0:.3f}", True,
                                  nice, should_cancel)
            b = cut_info.video_start_time + w.cut_at
            cut = read_packets(out, ffprobe, f"{max(0.0, b - MARGIN):.3f}%{b + w.length + 1.0:.3f}", False,
                               nice, should_cancel)
        except RuntimeError as e:          # e.g. ffprobe cannot seek there: leave the window out
            result.notes.append(f"window at {w.cut_at:.1f} s of the cut not readable: "
                                f"{str(e).strip().splitlines()[-1][:200]}")
            step()
            continue
        readable.append(w)
        result.lead = max(result.lead, audio_lead(cut, cut_video, cut_audio))
        for packets, start_at, totals, attr in ((source, a, result.source, "source_best"),
                                                (cut, b, result.cut, "cut_best")):
            grouped: dict[int, list] = {}
            for stream, pts, duration in packets:
                if totals is result.source or stream in cut_audio:
                    grouped.setdefault(stream, []).append((pts, duration))
            best = 0.0
            for stream, pk in grouped.items():
                c = coverage(pk, start_at, start_at + w.length)
                totals.setdefault(stream, Coverage()).add(c)
                best = max(best, c.covered)
            setattr(w, attr, best)
        step()
    for w in places:
        seconds = min(DECODE_SECONDS, w.length)
        for track, s in enumerate(cut_info.audio_streams):
            result.decoded.append(decode_sample(ffmpeg, out, track, s.index, w.cut_at, seconds, nice,
                                                should_cancel))
            step()
    if not readable:
        result.reason = "no window could be read"
        return result
    result.verdict, result.reason = judge(readable, result.source, result.cut, result.decoded, result.lead)
    return result
