"""ffprobe wrapper: stream info and keyframe positions."""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass, field
from fractions import Fraction

from . import fsutil


@dataclass
class Stream:
    index: int
    codec_type: str
    codec_name: str
    language: str = ""
    channels: int = 0


@dataclass
class MediaInfo:
    path: str
    duration: float
    start_time: float          # container start PTS in seconds (DVB: rarely 0)
    fps: Fraction
    width: int
    height: int
    video_codec: str
    field_order: str = ""
    video_start_time: float = 0.0
    video_index: int = 0
    sample_aspect_ratio: str = "1:1"
    profile: str = ""
    level: int = 0
    pix_fmt: str = "yuv420p"
    has_b_frames: int = 0
    video_bit_rate: int = 0        # 0 = unknown (typical for DVB recordings)
    time_base: Fraction = Fraction(1, 90000)
    size: int = 0                  # file size in bytes
    streams: list[Stream] = field(default_factory=list)
    summary: list[str] = field(default_factory=list)   # for the log (see summarize)

    @property
    def interlaced(self) -> bool:
        return self.field_order in ("tt", "bb", "tb", "bt")

    @property
    def video_offset(self) -> float:
        """First video frame relative to the container start (ffmpeg -ss origin)."""
        return max(0.0, self.video_start_time - self.start_time)

    @property
    def audio_streams(self) -> list[Stream]:
        return [s for s in self.streams if s.codec_type == "audio"]


def _parse_rate(text: str | None) -> Fraction | None:
    if not text or text in ("0/0", "0"):
        return None
    try:
        rate = Fraction(text)
    except (ValueError, ZeroDivisionError):
        return None
    return rate if 1 <= rate <= 120 else None


def _parse_tb(text: str | None) -> Fraction:
    try:
        tb = Fraction(text)
        return tb if tb > 0 else Fraction(1, 90000)
    except (TypeError, ValueError, ZeroDivisionError):
        return Fraction(1, 90000)


def parse_ffprobe_json(path: str, data: dict, require_fps: bool = True) -> MediaInfo:
    """Build :class:`MediaInfo` from ``ffprobe -of json -show_format -show_streams``.
    Without *require_fps* a file whose frame rate ffprobe cannot tell gets fps 0
    (enough to look at its streams - the sound check does that with a cut)."""
    streams = []
    video = None
    for s in data.get("streams", []):
        tags = s.get("tags", {}) or {}
        st = Stream(index=int(s["index"]), codec_type=s.get("codec_type", ""),
                    codec_name=s.get("codec_name", ""), language=tags.get("language", ""),
                    channels=int(s.get("channels", 0) or 0))
        streams.append(st)
        if st.codec_type == "video" and video is None and s.get("disposition", {}).get("attached_pic", 0) == 0:
            video = s
    if video is None:
        raise ValueError(f"no video stream in {path}")
    fmt = data.get("format", {})
    # avg_frame_rate is the real frame rate for DVB; r_frame_rate may report the
    # field rate (50) for interlaced H.264.
    fps = _parse_rate(video.get("avg_frame_rate")) or _parse_rate(video.get("r_frame_rate"))
    if fps is None:
        if require_fps:
            raise ValueError(f"cannot determine frame rate of {path}")
        fps = Fraction(0)
    return MediaInfo(
        path=path,
        duration=float(fmt.get("duration") or video.get("duration") or 0.0),
        start_time=float(fmt.get("start_time") or 0.0),
        fps=fps,
        width=int(video.get("width", 0)),
        height=int(video.get("height", 0)),
        video_codec=video.get("codec_name", ""),
        field_order=video.get("field_order", ""),
        video_start_time=float(video.get("start_time") or fmt.get("start_time") or 0.0),
        video_index=int(video.get("index", 0)),
        sample_aspect_ratio=video.get("sample_aspect_ratio") or "1:1",
        profile=video.get("profile", ""),
        level=int(video.get("level", 0) or 0),
        pix_fmt=video.get("pix_fmt") or "yuv420p",
        has_b_frames=int(video.get("has_b_frames", 0) or 0),
        video_bit_rate=int(video.get("bit_rate", 0) or 0) if str(video.get("bit_rate", "")).isdigit() else 0,
        time_base=_parse_tb(video.get("time_base")),
        size=int(fmt.get("size", 0) or 0),
        streams=streams,
        summary=summarize(data),
    )


def _secs(value) -> str:
    try:
        return f"{float(value):.3f}"
    except (TypeError, ValueError):
        return "?"


def _hex(value) -> str:
    try:
        return f"0x{int(value):x}"
    except (TypeError, ValueError):
        return "?"


def summarize(data: dict) -> list[str]:
    """ffprobe's facts about a file, one line each, for the log: container, programs
    (PMT/PCR PIDs) and streams (PID, codec, layout, language, start). Enough to tell
    what a recording consists of and to build a similar test file."""
    fmt = data.get("format", {}) or {}
    try:
        size, rate = int(fmt.get("size") or 0) / 1e6, int(fmt.get("bit_rate") or 0) / 1e6
    except (TypeError, ValueError):
        size = rate = 0.0
    lines = [f"format {fmt.get('format_name', '?')}: start {_secs(fmt.get('start_time'))} s, "
             f"duration {_secs(fmt.get('duration'))} s, {size:.1f} MB, {rate:.2f} Mbit/s, "
             f"{fmt.get('nb_streams', '?')} streams, {fmt.get('nb_programs', 0)} programs"]
    for p in data.get("programs", []) or []:
        lines.append(f"program {p.get('program_id', '?')} ({_hex(p.get('program_id'))}): "
                     f"PMT {_hex(p.get('pmt_pid'))}, PCR {_hex(p.get('pcr_pid'))}, {p.get('nb_streams', '?')} streams")
    for st in data.get("streams", []) or []:
        kind = st.get("codec_type", "?")
        parts = [f"#{st.get('index', '?')}", st.get("id", ""), kind, st.get("codec_name", "?"), st.get("profile", "")]
        if kind == "video":
            parts += [f"{st.get('width', '?')}x{st.get('height', '?')}", st.get("field_order", ""),
                      f"{st.get('avg_frame_rate', '?')} fps", f"level {st.get('level', '?')}", st.get("pix_fmt", ""),
                      f"b-frames {st.get('has_b_frames', '?')}"]
        elif kind == "audio":
            parts += [f"{st.get('sample_rate', '?')} Hz", f"{st.get('channels', '?')} ch",
                      st.get("channel_layout", ""), f"{st.get('bit_rate', '?')} bit/s"]
        language = (st.get("tags") or {}).get("language", "")
        flags = [k for k, v in (st.get("disposition") or {}).items() if v]
        parts += [language, f"[{','.join(flags)}]" if flags else "",
                  f"start {_secs(st.get('start_time'))}", f"duration {_secs(st.get('duration'))}",
                  f"tb {st.get('time_base', '?')}"]
        lines.append(" ".join(str(x) for x in parts if x not in ("", None, "unknown")))
    return lines


def probe(path: str, ffprobe: str = "ffprobe", timeout: float = 60, require_fps: bool = True) -> MediaInfo:
    out = subprocess.run(fsutil.argv(
        [ffprobe, "-v", "error", "-of", "json", "-show_format", "-show_streams", "-show_programs", path]),
        capture_output=True, check=True, timeout=timeout)
    return parse_ffprobe_json(path, json.loads(out.stdout), require_fps)


def keyframes(path: str, start: float, end: float, ffprobe: str = "ffprobe",
              start_time: float = 0.0, timeout: float = 60) -> list[float]:
    """Keyframe times (seconds relative to file start) of the first video stream
    within ``[start, end]``. Uses packet flags, so nothing is decoded."""
    out = subprocess.run(fsutil.argv(
        [ffprobe, "-v", "error", "-select_streams", "v:0",
         "-read_intervals", f"{max(0.0, start)}%{end}",
         "-show_entries", "packet=pts_time,flags", "-of", "csv=p=0", path]),
        capture_output=True, check=True, timeout=timeout, encoding="utf-8", errors="replace")
    return parse_keyframe_csv(out.stdout, start_time)


def parse_keyframe_csv(text: str, start_time: float = 0.0) -> list[float]:
    times = []
    for line in text.splitlines():
        parts = line.strip().split(",")
        if len(parts) >= 2 and parts[0] not in ("", "N/A") and "K" in parts[1]:
            times.append(float(parts[0]) - start_time)
    return sorted(times)
