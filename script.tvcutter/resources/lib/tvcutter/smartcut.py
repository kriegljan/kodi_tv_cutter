"""Frame-exact "smart" cutting: re-encode only around the cut points.

Every kept part ``[a, b)`` (frame indices, b exclusive) is assembled from

    head    frames [a, K1)   re-encoded   (K1 = first keyframe >= a)
    middle  frames [K1, T)   stream copy  (packets selected in *decode order*)
    tail    frames [T, b)    re-encoded

T is derived from the packet list: the copy ends right before the I-frame of
the last keyframe K2 <= b in decode order; with open GOPs some B-frames shown
before K2 are transmitted after it, so T can be < K2. Leading B-frames of K1
(shown before K1) are dropped from the copy - they would reference frames that
are not part of the output. Packet selection uses ffmpeg's ``noise`` bitstream
filter with a drop expression on the original timestamps (``-copyts``), so it
does not depend on ffmpeg's inexact seeking in MPEG-TS.

Audio and subtitles are copied separately for exactly ``[a, b)`` (packet
granularity, ~24-32 ms for MP2/AC3) and muxed with the joined video.

Measured on DVB recordings (MPEG-2 SD, H.264 720p50) with ffmpeg 8; LibreELEC's
FFmpeg Tools ship ffmpeg 7.1.1 (noise ``drop`` expressions exist since 6.0).
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Callable, Sequence

from . import fsutil
from .ffmpeg import Cancelled, concat_escape, condense, run_low_priority
from .probe import MediaInfo
from .seek import KeyframeIndex
from .h264sps import rewrite_stream

# warnings too: they go into the log (condensed) for the diagnosis of a bad cut
COMMON = ["-hide_banner", "-nostdin", "-y", "-loglevel", "warning"]
NO_MUX_DELAY = ["-muxdelay", "0", "-muxpreload", "0"]


@dataclass
class Packet:
    pts: int      # raw timestamp (stream time base)
    dts: int
    key: bool


@dataclass
class PartPlan:
    a: int                    # first kept frame
    b: int                    # first frame after the part (exclusive)
    head: tuple[int, int] | None = None     # [first, end) re-encoded
    middle: tuple[int, int] | None = None   # [K1, T) copied
    tail: tuple[int, int] | None = None     # [T, b) re-encoded
    drop_before_pts: int = 0                # copy: drop packets with pts < this (raw)
    drop_from_dts: int | None = None        # copy: drop packets with dts >= this (raw); None = to EOF


# ---------------------------------------------------------------------------- planning (pure)
def plan_part(a: int, b: int, total_frames: int, keyframe_frames: Sequence[int],
              packets_at_end: Sequence[Packet], frame_pts: Callable[[int], int],
              pts_frame: Callable[[int], int], start_ok: Callable[[int], bool] | None = None) -> PartPlan:
    """Decide head/middle/tail for kept frames [a, b).

    *keyframe_frames*: sorted keyframe frame indices (at least around a and b).
    *packets_at_end*: packets in decode order around the last keyframe <= b.
    *start_ok*: whether the copy may start at a keyframe (H.264 POC check).
    """
    plan = PartPlan(a, b)
    # a keyframe exactly at a needs no head, so no join constraint applies
    k1 = next((k for k in keyframe_frames if k == a or (k > a and (start_ok is None or start_ok(k)))), None)
    if k1 is None or k1 >= b:
        plan.head = (a, b)  # no keyframe inside: re-encode everything
        return plan
    if b >= total_frames:
        plan.head = (a, k1) if a < k1 else None
        plan.middle = (k1, total_frames)
        plan.drop_before_pts = frame_pts(k1)
        return plan
    k2 = max((k for k in keyframe_frames if k <= b), default=None)
    if k2 is None or k2 <= k1:
        plan.head = (a, b)
        return plan
    # copy ends right before the I-frame of k2 in decode order. Found by frame number, not
    # exact pts: timestamps can sit off the frame grid (measured: ~80 ticks on a re-muxed
    # recording; MediaPortal shifts all timestamps after a broadcaster clock jump).
    idx = next((i for i, p in enumerate(packets_at_end) if p.key and pts_frame(p.pts) == k2), None)
    if idx is None:
        raise ValueError(f"keyframe {k2} not found in packet list")
    before = [pts_frame(p.pts) for p in packets_at_end[:idx]]
    t = max([f for f in before if f >= k1], default=k1 - 1) + 1
    if t <= k1:
        plan.head = (a, b)
        return plan
    plan.head = (a, k1) if a < k1 else None
    plan.middle = (k1, t)
    plan.tail = (t, b) if t < b else None
    plan.drop_before_pts = frame_pts(k1)
    plan.drop_from_dts = packets_at_end[idx].dts
    return plan


def start_ok_from_trace(trace: str) -> tuple[bool, str]:
    """May an H.264 copy start at this keyframe after a re-encoded head? Decided from
    ffmpeg's ``trace_headers`` output for the keyframe; returns (ok, what was found).

    The head ends with an IDR (POC 0). The decoder derives the POC of a copied
    non-IDR I-frame from its pic_order_cnt_lsb relative to that: values in the upper
    half of the range become negative and the I-frame is sorted *before* the IDR
    (measured: Das Erste, lsb 188 of 256 -> wrong output order). So such keyframes
    need 0 < lsb < MaxPocLsb/2; Das Erste sends no IDRs, lsb grows by 2 per frame, so
    about every second keyframe qualifies.

    An IDR keyframe always qualifies: it resets the POC itself. Its lsb is 0, which
    the rule above rejected - with IDR-only broadcasters (and x264) every keyframe
    was skipped and each part was re-encoded completely (slow, often larger).
    """
    if re.search(r"\bidr_pic_id\s+\S+ = \d+", trace):     # only IDR slice headers carry it
        return True, "IDR"
    poc_type = re.search(r"pic_order_cnt_type\s+\S+ = (\d+)", trace)
    bits = re.search(r"log2_max_pic_order_cnt_lsb_minus4\s+\S+ = (\d+)", trace)
    lsb = re.search(r"pic_order_cnt_lsb\s+\S+ = (\d+)", trace)
    if poc_type and poc_type.group(1) != "0":
        return True, f"POC type {poc_type.group(1)}"      # no POC lsb in the stream
    if bits and lsb:
        half = 1 << (int(bits.group(1)) + 3)
        return 0 < int(lsb.group(1)) < half, f"POC lsb {lsb.group(1)} of {2 * half}"
    return True, "POC lsb ?"                              # unknown: try anyway


# ---------------------------------------------------------------------------- ffprobe helpers
def read_packets(path: str, ffprobe: str, start: float, end: float, stream: int = 0) -> list[Packet]:
    """Video packets (decode order) with container timestamps in [start, end] seconds."""
    out = subprocess.run(fsutil.argv(
        [ffprobe, "-v", "error", "-select_streams", f"v:{stream}",
         "-read_intervals", f"{max(0.0, start):.3f}%{end:.3f}",
         "-show_entries", "packet=pts,dts,flags", "-of", "json", path]),
        capture_output=True, check=True, timeout=120).stdout
    packets = []
    for p in json.loads(out).get("packets", []):
        if "pts" in p and "dts" in p:
            packets.append(Packet(int(p["pts"]), int(p["dts"]), "K" in p.get("flags", "")))
    return packets


def reorder_depth(packets: Sequence[Packet]) -> int:
    """Max number of frames that precede a frame in decode order but follow it in display order."""
    import bisect
    seen, worst = [], 0
    for p in packets:
        worst = max(worst, len(seen) - bisect.bisect_right(seen, p.pts))
        bisect.insort(seen, p.pts)
    return worst


def packet_counts(path: str, ffprobe: str) -> list[int]:
    """Packets per stream of a (small) file, in stream order."""
    out = subprocess.run(fsutil.argv(
        [ffprobe, "-v", "error", "-count_packets", "-show_entries", "stream=nb_read_packets",
         "-of", "csv=p=0", path]),
        capture_output=True, check=True, timeout=600, encoding="utf-8", errors="replace").stdout
    return [int(x) if x.isdigit() else 0 for x in (line.strip().strip(",") for line in out.splitlines()) if x]


def count_frames(path: str, ffprobe: str) -> int:
    out = subprocess.run(fsutil.argv(
        [ffprobe, "-v", "error", "-select_streams", "v:0", "-count_packets",
         "-show_entries", "stream=nb_read_packets", "-of", "csv=p=0", path]),
        capture_output=True, check=True, timeout=600, encoding="utf-8", errors="replace").stdout
    return int(out.split()[0].strip(","))


def start_time(path: str, ffprobe: str) -> float | None:
    """Container start time in seconds, None for a file without timestamps (no packets)."""
    out = subprocess.run(fsutil.argv(
        [ffprobe, "-v", "error", "-show_entries", "format=start_time", "-of", "csv=p=0", path]),
        capture_output=True, check=True, timeout=60, encoding="utf-8", errors="replace").stdout
    try:
        return float(out.strip().strip(",") or 0.0)
    except ValueError:                      # "N/A"
        return None


# ---------------------------------------------------------------------------- encoder settings
def field_filter(info: MediaInfo) -> str:
    if not info.interlaced:
        return ""
    return "setfield=tff," if info.field_order in ("tt", "tb") else "setfield=bff,"


def encoder_args(info: MediaInfo) -> list[str]:
    """Encoder settings that match the source closely enough to be spliced into it."""
    fps = int(round(info.fps))
    if info.video_codec == "mpeg2video":
        rate = info.video_bit_rate
        if not rate and info.size and info.duration:
            rate = int(info.size * 8 / info.duration * 0.85)  # minus audio/overhead
        rate = max(4_000_000, min(15_000_000, int((rate or 8_000_000) * 1.2)))
        args = ["-c:v", "mpeg2video", "-b:v", str(rate), "-minrate", str(rate // 2),
                "-maxrate", "15000000", "-bufsize", "1835008", "-g", "12", "-bf", "2",
                "-qmin", "1", "-pix_fmt", info.pix_fmt]
        # note: "-flags +cgop" fails in ffmpeg's mpeg2 encoder ("not yet implemented");
        # not needed - every encoded piece starts with a fresh I-frame
        if info.interlaced:  # field order is set with the setfield filter (see field_filter)
            args += ["-flags", "+ildct+ilme", "-alternate_scan", "1"]
        return args
    if info.video_codec == "h264":
        level = f"{info.level // 10}.{info.level % 10}" if info.level else "4.0"
        # no B-frames: timestamps of the raw stream are then simply N * frame duration
        params = f"open-gop=0:keyint={20 * fps}:bframes=0"
        if info.interlaced:
            params += ":tff=1" if info.field_order in ("tt", "tb") else ":bff=1"
        return ["-c:v", "libx264", "-preset", "faster", "-crf", "16",
                "-profile:v", (info.profile or "high").lower().split()[0], "-level:v", level,
                "-pix_fmt", info.pix_fmt, "-x264-params", params]
    if info.video_codec == "hevc":
        return ["-c:v", "libx265", "-preset", "faster", "-crf", "18", "-pix_fmt", info.pix_fmt,
                "-x265-params", f"keyint={2 * fps}:open-gop=0"]
    raise ValueError(f"smart cut not supported for {info.video_codec}")


# ---------------------------------------------------------------------------- execution
@dataclass
class SmartCutter:
    src: str
    info: MediaInfo
    keyframes: KeyframeIndex
    ffmpeg: str = "ffmpeg"
    ffprobe: str = "ffprobe"
    nice: int = 15
    total_frames: int = 0
    log: Callable[[str], None] = lambda msg: None
    temp_files: list[str] = field(default_factory=list)
    should_cancel: Callable[[], bool] | None = None   # set by cut()

    def __post_init__(self):
        self.fps = Fraction(self.info.fps).limit_denominator(1001)
        tb = self.info.time_base
        self.tpf = int(round(1 / (self.fps * tb)))                 # ticks per frame
        self.p0 = int(round(self.info.video_start_time / tb))      # raw pts of frame 0
        self.tb = tb
        if not self.total_frames:
            self.total_frames = count_frames(self.src, self.ffprobe)
        self.reorder = 4
        self.delay = 0
        self._poc_ok: dict[int, bool] = {}
        self._messages: set[str] = set()      # kinds of ffmpeg messages logged already
        if self.info.video_codec == "h264":
            t = self.info.video_start_time
            sample = read_packets(self.src, self.ffprobe, t + 10, t + 20)
            self.reorder = max(4, reorder_depth(sample) + 1)
            lags = sorted(p.pts - p.dts for p in sample if p.key)
            # constant decode delay for all re-encoded pieces = the broadcaster's, so the
            # delay never changes at a join and dts stay strictly regular
            self.delay = lags[len(lags) // 2] if lags else 0

    # frame <-> raw timestamp / seconds
    def frame_pts(self, f: int) -> int:
        return self.p0 + f * self.tpf

    def pts_frame(self, pts: int) -> int:
        return int(round((pts - self.p0) / self.tpf))

    def sec(self, f: int) -> float:
        return float(Fraction(f) / self.fps)

    def _run(self, argv, what: str = "ffmpeg"):
        def warnings(text):
            for line in condense(text, seen=self._messages):
                self.log(f"ffmpeg ({what}): {line}")
        run_low_priority([self.ffmpeg, *COMMON, *argv], self.nice, timeout=3600,
                         should_cancel=self.should_cancel, on_stderr=warnings)

    # -- planning with real data
    def plan(self, a: int, b: int) -> PartPlan:
        b = min(b, self.total_frames)
        kfs = set()
        for t in (self.sec(a), self.sec(b)):
            for probe_t in (t - 1e-3, t):
                k = self.keyframes.at_or_before(probe_t)
                kfs.add(int(round(k * self.fps)))
            k = self.keyframes.at_or_after(t)
            if k is not None:
                kfs.add(int(round(k * self.fps)))
        t = self.sec(a)
        for _ in range(6):  # a few more start candidates (H.264 may skip unsuitable keyframes)
            k = self.keyframes.at_or_after(t + 1e-3)
            if k is None or k > self.sec(b):
                break
            kfs.add(int(round(k * self.fps)))
            t = k
        k2 = max((k for k in kfs if k <= b), default=0)
        packets = read_packets(self.src, self.ffprobe, self.info.video_start_time + self.sec(k2) - 2,
                               self.info.video_start_time + self.sec(k2) + 2) if b < self.total_frames else []
        start_ok = self.h264_start_ok if self.info.video_codec == "h264" else None
        return plan_part(a, b, self.total_frames, sorted(kfs), packets, self.frame_pts, self.pts_frame,
                         start_ok)

    def h264_start_ok(self, k: int) -> bool:
        """Can the copy start at keyframe *k* after a re-encoded head? (see start_ok_from_trace)"""
        if k in self._poc_ok:
            return self._poc_ok[k]
        prev = self.keyframes.at_or_before(self.sec(k) - 1e-3)
        req = (prev + self.sec(k)) / 2 if prev < self.sec(k) else 0.0
        seek = ["-ss", f"{req + self.info.video_offset:.5f}"] if req > 0 else []
        out = subprocess.run(fsutil.argv(
            [self.ffmpeg, "-hide_banner", "-nostdin", *seek, "-i", self.src, "-map", "0:v:0", "-c", "copy",
             "-frames:v", "1", "-bsf:v", "trace_headers", "-f", "null", "-"]),
            capture_output=True, timeout=60).stderr.decode("utf-8", "replace")
        ok, what = start_ok_from_trace(out)
        self._poc_ok[k] = ok
        self.log(f"keyframe {k}: {what} -> {'usable' if ok else 'skipped'}")
        return ok

    # -- pieces
    def encode(self, first: int, end: int, out: str):
        """Re-encode frames [first, end) exactly (video only)."""
        plan = self.keyframes.plan(self.sec(first))
        trim = max(0.0, plan.skip - float(Fraction(1, 2) / self.fps))
        sar = self.info.sample_aspect_ratio.replace(":", "/")
        n = end - first
        decode = ["-ss", f"{plan.input_ss:.5f}", "-i", self.src, "-map", "0:v:0", "-an", "-sn", "-dn",
                  "-vf", f"trim=start={trim:.5f},setpts=PTS-STARTPTS,{field_filter(self.info)}setsar={sar}",
                  "-fps_mode", "passthrough", "-frames:v", str(n), *encoder_args(self.info)]
        if self.info.video_codec != "h264":
            self._run([*decode, *NO_MUX_DELAY, "-f", "mpegts", out], f"encode {first}..{end - 1}")
            return
        # H.264 (measured with Das Erste, decoded by ffmpeg as Kodi does): after a foreign
        # piece the decoder dropped up to 39 frames of the copied broadcast stream:
        #  - its picture order counts continue from the piece -> frames look "late";
        #    fixed by making the piece's last frame an IDR (resets POC / output order);
        #  - its reorder buffer must grow while playing -> B-frames dropped; fixed by
        #    declaring the broadcaster's reorder depth in the piece's SPS (h264sps).
        raw, raw2 = out + ".h264", out + ".fixed.h264"
        self.temp_files += [raw, raw2]
        self._run([*decode, "-force_key_frames", f"expr:eq(n,{n - 1})", "-f", "h264", raw],
                  f"encode {first}..{end - 1}")
        with open(fsutil.os_path(raw), "rb") as f:
            data = f.read()
        try:
            data = rewrite_stream(data, self.reorder)
        except ValueError as e:
            self.log(f"SPS not rewritten ({e}) - frames may be dropped after the join")
        with open(fsutil.os_path(raw2), "wb") as f:
            f.write(data)
        self._run(["-i", raw2, "-c", "copy", "-bsf:v",
                   f"setts=pts=N*{self.tpf}+{2 * self.tpf + self.delay}:dts=N*{self.tpf}+{2 * self.tpf}"
                   ":time_base=1/90000",
                   *NO_MUX_DELAY, "-f", "mpegts", out], f"wrap {first}..{end - 1}")

    def copy_middle(self, part: PartPlan, out: str):
        k1, t = part.middle
        prev = self.keyframes.at_or_before(self.sec(k1) - 1e-3)
        if k1 == 0 or prev >= self.sec(k1):
            req, seek = 0.0, []             # from the start of the file: no seek
        else:
            req = (prev + self.sec(k1)) / 2   # lands exactly on k1 (see ffmpeg.build_copy_plan)
            seek = ["-ss", f"{req + self.info.video_offset:.5f}"]
        expr = f"lt(pts\\,{part.drop_before_pts})"
        limit = []
        if part.drop_from_dts is not None:
            expr += f"+gte(dts\\,{part.drop_from_dts})"
            limit = ["-t", f"{self.sec(t) - req + 3:.3f}"]
        self._run(["-copyts", *seek, *limit, "-i", self.src,
                   "-map", "0:v:0", "-c", "copy", "-bsf:v", f"noise=drop={expr}",
                   *NO_MUX_DELAY, "-f", "mpegts", out], f"copy video {k1}..{t - 1}")

    def copy_audio(self, a: int, b: int, out: str) -> list:
        """Audio + subtitles for exactly [a, b) (packet granularity), in the recording's
        stream order (every part gets the same streams, as the final join needs).
        Returns those streams of the recording ([]: none, *out* not written)."""
        streams = [st for st in self.info.streams if st.codec_type in ("audio", "subtitle")]
        if not streams:
            return []
        req = self.sec(a) - 3.0
        seek = ["-ss", f"{req + self.info.video_offset:.5f}"] if req > 0 else []
        req = max(0.0, req)
        expr = f"lt(pts\\,{self.frame_pts(a)})"
        limit = []
        if b < self.total_frames:
            expr += f"+gte(pts\\,{self.frame_pts(b)})"
            limit = ["-t", f"{self.sec(b) - req + 3:.3f}"]
        maps = [x for st in streams for x in ("-map", f"0:{st.index}")]
        self._run(["-copyts", *seek, *limit, "-i", self.src, *maps, "-c", "copy",
                   "-bsf:a", f"noise=drop={expr}", "-bsf:s", f"noise=drop={expr}",
                   *NO_MUX_DELAY, "-f", "mpegts", out], f"copy audio/subtitles {a}..{b - 1}")
        return streams

    def concat(self, pieces: list[str], out: str, list_path: str):
        fsutil.write_text(list_path, "".join(f"file {concat_escape(p)}\n" for p in pieces))
        self._run(["-f", "concat", "-safe", "0", "-i", list_path, "-map", "0", "-c", "copy",
                   *NO_MUX_DELAY, "-f", "mpegts", out], f"join {len(pieces)} pieces")

    def mux(self, video: str, side: str | None, streams: list, part: PartPlan, out: str):
        """Video piece + the audio/subtitle piece *side* (the recording's *streams*).

        The side piece is opened once per stream: ffmpeg reads next from the input of
        the stream that is furthest behind (and, while a stream has no packet yet, only
        from its input). A sparse stream - DVB subtitles, empty when a programme has
        none, but announced in the PMT and recorded anyway - sharing one input with the
        audio made ffmpeg read the audio far ahead of the video: measured 4.7 s ahead
        on a Das Erste sample with sparse subtitles, and with an empty subtitle stream
        all audio but the last 10 s before the second video frame (the video parameters
        unreadable for ffprobe; players reading the file in order get minutes of sound
        before the picture). With an input per stream a sparse stream only reads ahead
        in its own copy, an empty one ends there at once.

        A stream without packets in the part comes from the recording instead (its first
        0.1 s, packets dropped): from the piece ffmpeg cannot learn an audio track's
        parameters, and the header could not be written ("sample rate not set") - the
        smart cut failed and the keyframe cut was used whenever a track was silent in a
        part."""
        if not side:
            os.replace(fsutil.os_path(video), fsutil.os_path(out))
            return
        # ffmpeg shifts each input to start at 0; put the sample at frame a's time to 0
        if os.path.getsize(fsutil.os_path(side)) == 0:      # no stream had a packet: nothing was written
            start, counts = None, []
        else:
            start, counts = start_time(side, self.ffprobe), packet_counts(side, self.ffprobe)
        offset = 0.0 if start is None else start - float(self.frame_pts(part.a) * self.tb)
        inputs, maps, filters = [], [], []
        for k, st in enumerate(streams):
            if k < len(counts) and counts[k]:
                inputs += ["-itsoffset", f"{offset:.5f}", "-i", side]
                maps += ["-map", f"{k + 1}:{k}"]
                if st.codec_type == "subtitle":
                    # its first teletext packet can come back without a timestamp (the rest
                    # of a PES whose header lay before the seek); ffmpeg would mux it with a
                    # guessed one ("Timestamps are unset ... deprecated"). noise sees a
                    # missing pts as INT64_MIN, real ones are >= 0 here.
                    filters += [f"-bsf:{k + 1}", "noise=drop=lt(pts\\,0)"]
            else:
                inputs += ["-t", "0.1", "-i", self.src]
                maps += ["-map", f"{k + 1}:{st.index}"]
                filters += [f"-bsf:{k + 1}", "noise=drop=1"]
                self.log(f"part {part.a}..{part.b - 1}: no packets of stream #{st.index} ({st.codec_name})")
        self._run(["-i", video, *inputs, "-map", "0:v", *maps, "-c", "copy", *filters,
                   *NO_MUX_DELAY, "-f", "mpegts", out], f"mux part {part.a}..{part.b - 1}")

    # -- whole job
    def cut(self, segments: Sequence[tuple[float, float]], output: str, work_dir: str | None = None,
            progress: Callable[[float, str], None] | None = None,
            should_cancel: Callable[[], bool] | None = None, keep_temp: bool = False) -> list[PartPlan]:
        """Cut keeping *segments* (seconds, video-relative, end exclusive) frame-exactly."""
        if fsutil.realpath(self.src) == fsutil.realpath(output):
            raise ValueError("output must differ from input")
        self.should_cancel = should_cancel          # also stops a running ffmpeg (_run)
        work_dir = work_dir or fsutil.from_os(tempfile.mkdtemp(
            prefix=b"tvcutter-", dir=fsutil.os_path(os.path.dirname(output) or ".")))
        frames = [(int(round(s * self.fps)), min(self.total_frames, int(round(e * self.fps))))
                  for s, e in segments]
        frames = [(a, b) for a, b in frames if b > a]
        if not frames:
            raise ValueError("nothing to keep")
        plans, parts = [], []
        total_steps = len(frames) * 5 + 1
        step = [0]

        def advance(desc):
            if should_cancel and should_cancel():
                raise Cancelled()
            step[0] += 1
            if progress:
                progress(min(1.0, step[0] / total_steps), desc)

        def tmp(name):
            path = os.path.join(work_dir, name)
            self.temp_files.append(path)
            return path

        try:
            for i, (a, b) in enumerate(frames):
                part = self.plan(a, b)
                plans.append(part)
                self.log(f"part {i + 1}: frames {a}..{b - 1} head={part.head} middle={part.middle} tail={part.tail}")
                desc = f"part {i + 1}/{len(frames)}"
                pieces = []
                if part.head:
                    pieces.append(tmp(f"p{i:03d}_head.ts"))
                    self.encode(*part.head, pieces[-1])
                advance(desc)
                if part.middle:
                    pieces.append(tmp(f"p{i:03d}_mid.ts"))
                    self.copy_middle(part, pieces[-1])
                advance(desc)
                if part.tail:
                    pieces.append(tmp(f"p{i:03d}_tail.ts"))
                    self.encode(*part.tail, pieces[-1])
                advance(desc)
                video = tmp(f"p{i:03d}_video.ts")
                if len(pieces) == 1:
                    os.replace(fsutil.os_path(pieces[0]), fsutil.os_path(video))
                else:
                    self.concat(pieces, video, tmp(f"p{i:03d}_video.txt"))
                side = tmp(f"p{i:03d}_side.ts")
                streams = self.copy_audio(a, b, side)
                advance(desc)
                parts.append(tmp(f"p{i:03d}.ts"))
                self.mux(video, side if streams else None, streams, part, parts[-1])
                advance(desc)
            if len(parts) == 1:
                os.replace(fsutil.os_path(parts[0]), fsutil.os_path(output))
            else:
                self.concat(parts, output, tmp("parts.txt"))
            advance("done")
            return plans
        except BaseException:
            try:
                os.remove(fsutil.os_path(output))
            except OSError:
                pass
            raise
        finally:
            if not keep_temp:
                for p in self.temp_files:
                    try:
                        os.remove(fsutil.os_path(p))
                    except OSError:
                        pass
                try:
                    os.rmdir(fsutil.os_path(work_dir))
                except OSError:
                    pass
