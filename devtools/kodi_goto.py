#!/usr/bin/env python3
"""Drive the TV Cutter editor in a running Kodi to an exact frame using only
the number keys (like a user with a remote): kodi_goto.py FRAME

Reads the current frame from the editor's invisible state label (control 406)."""

import re
import sys
import time

import kodirpc

STEPS = [(25, 9, 7), (5, 6, 4), (1, 3, 1)]  # (frames, forward key, back key)


def current_frame():
    res = kodirpc.call("XBMC.GetInfoLabels", {"labels": ["Control.GetLabel(406)"]})["result"]
    m = re.search(r"frame (\d+)", res["Control.GetLabel(406)"])
    return int(m.group(1)) if m else None


def goto(target):
    for _ in range(200):
        cur = current_frame()
        if cur is None:
            raise SystemExit("editor not visible")
        diff = target - cur
        if diff == 0:
            return cur
        for size, fwd, back in STEPS:
            if abs(diff) >= size or size == 1:
                kodirpc.call("Input.ExecuteAction", {"action": f"number{fwd if diff > 0 else back}"})
                break
        time.sleep(0.25)
    raise SystemExit("did not converge")


if __name__ == "__main__":
    print(goto(int(sys.argv[1])))
