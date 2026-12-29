#!/usr/bin/env python3
"""Evaluate the scene cut detection (tvcutter/cutdetect.py) on the sample recordings.

    cut_eval.py [--range S] [--offset S] [--step N] [-v]

For every boundary of tests/fixtures/cut_boundaries.json, marks are simulated
at every offset up to +-OFFSET seconds (default 1.5, every STEP frames) and
snapped with CutFinder.refine (search range +-RANGE s, default 2) - through
the add-on's own frame-exact decoding and audio envelope. Reported:

* snap: the mark lands exactly on the boundary (or inside "accept"),
* recall: the boundary is one of the detected cuts at all,
* skip: from 1 s before / after the boundary, one "next/previous cut" press
  lands on it.
"""

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "script.tvcutter" / "resources" / "lib"))
sys.path.insert(0, str(ROOT / "tests"))

import helpers  # noqa: E402
from tvcutter.cutdetect import CutFinder, ThumbDecoder  # noqa: E402
from tvcutter.probe import probe  # noqa: E402
from tvcutter.repeat import audio_envelope  # noqa: E402
from tvcutter.seek import KeyframeIndex  # noqa: E402


def cached_audio(path, kf):
    """Audio envelope of the whole recording, fetched once (the add-on fetches +-range only)."""
    env = []

    def audio(start, duration):
        if not env:
            env.extend(audio_envelope(helpers.FFMPEG, path, kf, 0.0, 1e5))
        a = int(round(start * 50))
        return env[a:a + int(round(duration * 50)) + 1]
    return audio


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--range", type=float, default=2.0)
    ap.add_argument("--offset", type=float, default=1.5)
    ap.add_argument("--step", type=int, default=1)
    ap.add_argument("-v", action="store_true")
    args = ap.parse_args()
    data = json.loads((helpers.FIXTURES / "cut_boundaries.json").read_text(encoding="utf-8"))["recordings"]
    totals = {}
    t_start = time.time()
    for name, rec in data.items():
        path = str(helpers.SAMPLES / name)
        if not Path(path).exists():
            print("missing:", path)
            continue
        info = probe(path, helpers.FFPROBE)
        kf = KeyframeIndex(path, helpers.FFPROBE, info.video_start_time, info.video_offset)
        last = int(info.duration * info.fps) - 1
        finder = CutFinder(info.fps, last, ThumbDecoder(helpers.FFMPEG, path, kf, info.fps, nice=0, threads=0),
                           audio=cached_audio(path, kf))
        fps = int(info.fps)
        radius = int(round(args.range * fps))
        for b in rec["boundaries"]:
            n = b["frame"]
            ok_range = range(b["accept"][0], b["accept"][1] + 1) if "accept" in b else range(n, n + 1)
            for kind in b["kinds"]:
                hits, fails = 0, []
                offs = range(-int(args.offset * fps), int(args.offset * fps) + 1, args.step)
                for off in offs:
                    snap = finder.refine(n + off, kind, radius)
                    got = snap.boundary if snap else None
                    if got in ok_range:
                        hits += 1
                    else:
                        fails.append((off, got))
                recall = any(c in ok_range for c in finder.index.candidates(n - radius, n + radius))
                skip = [finder.find_stop(n - fps, +1) in ok_range, finder.find_stop(n + fps, -1) in ok_range]
                g = totals.setdefault(b["group"], [0, 0, 0, 0, 0, 0])
                g[0] += hits
                g[1] += len(offs)
                g[2] += recall
                g[3] += 1
                g[4] += sum(skip)
                g[5] += 2
                flag = "" if hits == len(offs) else "   <-- " + ", ".join(
                    f"{o:+d}:{x}" for o, x in fails[:8]) + (" ..." if len(fails) > 8 else "")
                if args.v or flag:
                    print(f"{name[:18]:18s} {n:6d} kind {kind}: snap {hits:3d}/{len(offs)}  recall {recall}  "
                          f"skip {sum(skip)}/2{flag}")
    print()
    for g, (h, n, r, rn, s, sn) in totals.items():
        print(f"{g:5s}: snap exact {h / n:6.1%} ({h}/{n})   recall {r}/{rn}   one-press skip {s}/{sn}")
    print(f"({time.time() - t_start:.0f} s)")


if __name__ == "__main__":
    main()
