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


def parse_ffprobe_json(path: str, data: dict) -> MediaInfo:
    """Build :class:`MediaInfo` from ``ffprobe -of json -show_format -show_streams``."""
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
        raise ValueError(f"cannot determine frame rate of {path}")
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
    )


def probe(path: str, ffprobe: str = "ffprobe", timeout: float = 60) -> MediaInfo:
    out = subprocess.run(fsutil.argv(
        [ffprobe, "-v", "error", "-of", "json", "-show_format", "-show_streams", path]),
        capture_output=True, check=True, timeout=timeout)
    return parse_ffprobe_json(path, json.loads(out.stdout))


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
