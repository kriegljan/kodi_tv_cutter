"""Shared test helpers: import path setup, tool/sample discovery, ground truth."""

from __future__ import annotations

import json
import os
import shutil
import sys
import unittest
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LIB = ROOT / "script.tvcutter" / "resources" / "lib"
FIXTURES = Path(__file__).resolve().parent / "fixtures"
if str(LIB) not in sys.path:
    sys.path.insert(0, str(LIB))

from tvcutter.timecode import parse_timecode  # noqa: E402

SAMPLES = Path(os.environ.get("TVCUTTER_SAMPLES", Path.home() / "Documents" / "recording_tests"))
FFMPEG = os.environ.get("TVCUTTER_FFMPEG") or shutil.which("ffmpeg")
FFPROBE = os.environ.get("TVCUTTER_FFPROBE") or shutil.which("ffprobe")

requires_ffmpeg = unittest.skipUnless(FFMPEG and FFPROBE, "ffmpeg/ffprobe not found (set TVCUTTER_FFMPEG/TVCUTTER_FFPROBE)")


@dataclass
class TruthCut:
    last_kept: int | None   # frame index of the last frame kept before the cut (None = from start)
    first_kept: int         # frame index of the first frame kept after the cut
    ad_end: int | None      # first frame after the ads (repeat case), see ground_truth.json
    first_new: int | None = None  # first frame after a repeat that was not shown before

    @property
    def start(self) -> int:
        """First removed frame."""
        return 0 if self.last_kept is None else self.last_kept + 1

    @property
    def end(self) -> int:
        """First kept frame (exclusive end of the removed range)."""
        return self.first_kept


def load_ground_truth() -> dict:
    with open(FIXTURES / "ground_truth.json", encoding="utf-8") as f:
        return json.load(f)["recordings"]


def truth_cuts(entry: dict, fps=None) -> list[TruthCut]:
    fps = fps or entry["fps"]
    return [TruthCut(parse_timecode(c["last_kept"], fps) if c.get("last_kept") else None,
                     parse_timecode(c["first_kept"], fps),
                     parse_timecode(c["ad_end"], fps) if c.get("ad_end") else None,
                     parse_timecode(c["first_new"], fps) if c.get("first_new") else None)
            for c in entry["cuts"]]


def available_samples() -> list[Path]:
    return [SAMPLES / name for name in load_ground_truth() if (SAMPLES / name).exists()]
