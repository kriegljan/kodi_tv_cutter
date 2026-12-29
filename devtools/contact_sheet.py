#!/usr/bin/env python3
"""Render contact sheets of the frames around cut points, labelled with
VideoReDo-style timecodes (MM:SS.FF) and frame index.

    contact_sheet.py OUT_DIR                      # all marks from ground_truth.json
    contact_sheet.py OUT_DIR FILE.ts 02:10.05     # frames around one timecode

Uses the add-on's exact seeking (FrameCache.build_command), so the sheets
also verify the frame index <-> ffmpeg seek mapping.
"""

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "script.tvcutter" / "resources" / "lib"))
sys.path.insert(0, str(ROOT / "tests"))

from tvcutter.probe import probe  # noqa: E402
from tvcutter.seek import KeyframeIndex  # noqa: E402
from tvcutter.timecode import format_timecode, parse_timecode  # noqa: E402

BEFORE, AFTER, COLS = int(os.environ.get("CS_BEFORE", 6)), int(os.environ.get("CS_AFTER", 6)), 6


def sheet(src: str, center: int, out_png: str, title: str = "") -> None:
    info = probe(src)
    kf = KeyframeIndex(src, "ffprobe", info.video_start_time, info.video_offset)
    first = max(0, center - BEFORE)
    count = center + AFTER - first
    fps = int(info.fps)
    # label: frame index -> MM:SS.FF (drawtext expressions)
    n = f"(n+{first})"
    label = (f"%{{eif\\:floor({n}/{fps * 60})\\:d\\:2}}\\:%{{eif\\:mod(floor({n}/{fps})\\,60)\\:d\\:2}}"
             f".%{{eif\\:mod({n}\\,{fps})\\:d\\:2}}  #%{{eif\\:{n}\\:d}}")
    mark = f"if(eq({n}\\,{center})\\,1\\,0)"
    vf = (f"drawbox=x=0:y=0:w=iw:h=ih:color=yellow:t=6:enable='{mark}',"
          f"drawtext=text='{label}':x=6:y=h-24:fontsize=18:fontcolor=white:box=1:boxcolor=black@0.6,"
          f"tile={COLS}x{(count + COLS - 1) // COLS}:padding=4:color=gray")
    plan = kf.plan(first / info.fps)
    trim = max(0.0, plan.skip - 0.5 / float(info.fps))
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{plan.input_ss:.5f}",
           "-i", src, "-map", "0:v:0",
           "-vf", f"trim=start={trim:.5f},trim=end_frame={count},yadif=0:-1:1,scale=320:180,{vf}",
           "-frames:v", "1", "-update", "1", out_png]
    subprocess.run(cmd, check=True)
    print(f"{out_png}: {title} frames {format_timecode(first, info.fps)} .. "
          f"{format_timecode(first + count - 1, info.fps)} (yellow = {format_timecode(center, info.fps)})")


def main():
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    if len(sys.argv) == 4:
        src, tc = sys.argv[2], sys.argv[3]
        info = probe(src)
        center = parse_timecode(tc, info.fps)
        sheet(src, center, str(out / f"{Path(src).stem[:20]}_{tc.replace(':', '-')}.png"), tc)
        return
    import helpers
    for name, entry in helpers.load_ground_truth().items():
        src = str(helpers.SAMPLES / name)
        if not os.path.exists(src):
            continue
        short = name.split("-")[0].split(",")[0].strip().replace(" ", "_")
        for i, c in enumerate(entry["cuts"]):
            for key in ("last_kept", "first_kept", "ad_end"):
                if c.get(key):
                    center = parse_timecode(c[key], entry["fps"])
                    sheet(src, center, str(out / f"{short}_{i}_{key}.png"), f"{name} {key} {c[key]}")


if __name__ == "__main__":
    main()
