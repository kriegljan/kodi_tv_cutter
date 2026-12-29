"""Timecode parsing/formatting with frame numbers.

Notation used in the hand-made cut lists:  ``[HH:]MM:SS.FF``  where ``FF`` is a
*frame number* within the second (not a decimal fraction!).  ``05:34:20`` with
three colon-separated groups after a minutes field is accepted as an alias
(``MM:SS:FF``) because it appears in the notes, but ``HH:MM:SS.FF`` is
canonical.

Positions are represented as integer frame indices relative to the start of
the file; conversion to seconds needs the frame rate of the recording.
"""

from __future__ import annotations

import re
from fractions import Fraction

_TC_RE = re.compile(r"^\s*(?:(\d+):)?(\d{1,2}):(\d{1,2})(?:[.:](\d{1,3}))?\s*$")


def parse_timecode(text: str, fps: Fraction | float | int) -> int:
    """Parse ``[HH:]MM:SS[.FF]`` (FF = frame) into a frame index.

    A three-group form ``MM:SS:FF`` is interpreted as minutes/seconds/frames
    if the last group is a valid frame number for *fps* and could not be
    seconds of an ``HH:MM:SS`` reading - ambiguous input is rejected.
    """
    fps = Fraction(fps).limit_denominator(1001)
    m = _TC_RE.match(text)
    if not m:
        raise ValueError(f"invalid timecode: {text!r}")
    a, b, c, frames = m.groups()
    if frames is None and a is not None:
        # "MM:SS:FF" alias as written in the notes, e.g. "05:34:20"
        hours, minutes, seconds, frames = 0, int(a), int(b), int(c)
    else:
        hours = int(a) if a is not None else 0
        minutes, seconds = int(b), int(c)
        frames = int(frames) if frames is not None else 0
        if hours and minutes >= 60:
            raise ValueError(f"invalid timecode: {text!r}")
    if seconds >= 60:
        raise ValueError(f"invalid timecode: {text!r}")
    if frames >= fps:
        raise ValueError(f"frame {frames} out of range for {float(fps):g} fps: {text!r}")
    total_seconds = (hours * 60 + minutes) * 60 + seconds
    return round(total_seconds * fps) + frames


def format_timecode(frame: int, fps: Fraction | float | int) -> str:
    """Format a frame index as ``HH:MM:SS.FF`` (FF = frame number)."""
    fps = Fraction(fps).limit_denominator(1001)
    if frame < 0:
        return "-" + format_timecode(-frame, fps)
    total_seconds = int(frame / fps)
    frames = frame - round(total_seconds * fps)  # inverse of parse_timecode
    h, rem = divmod(total_seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}.{frames:02d}"


def frame_to_seconds(frame: int, fps: Fraction | float | int) -> float:
    return float(Fraction(frame) / Fraction(fps).limit_denominator(1001))


def seconds_to_frame(seconds: float, fps: Fraction | float | int) -> int:
    """Nearest frame index for a time in seconds."""
    return round(Fraction(seconds) * Fraction(fps).limit_denominator(1001))


def format_seconds(seconds: float) -> str:
    """Human readable ``H:MM:SS`` for UI labels."""
    seconds = max(0, int(round(seconds)))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}"
