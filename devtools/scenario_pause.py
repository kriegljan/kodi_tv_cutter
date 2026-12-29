#!/usr/bin/env python3
"""Reproduce wrong pause positions in a running Kodi with the editor open.

Each variation starts playing at START s, performs a key sequence and pauses;
the editor's frame is compared with the expected position.
Usage: scenario_pause.py [start_seconds] [repeats] [pause_action]"""

import re
import sys
import time

import kodirpc

FPS = 25
START = float(sys.argv[1]) if len(sys.argv) > 1 else 180.0
REPEATS = int(sys.argv[2]) if len(sys.argv) > 2 else 2
PAUSE = sys.argv[3] if len(sys.argv) > 3 else "number8"   # e.g. "pause" (remote/keyboard pause key)


def rpc(method, params=None):
    return kodirpc.call(method, params).get("result")


def key(k):
    rpc("Input.ExecuteAction", {"action": f"number{k}"})


def kodi_time():
    t = rpc("Player.GetProperties", {"playerid": 1, "properties": ["time"]})["time"]
    return t["hours"] * 3600 + t["minutes"] * 60 + t["seconds"] + t["milliseconds"] / 1000


def editor():
    lbl = rpc("XBMC.GetInfoLabels", {"labels": ["Control.GetLabel(406)"]})["Control.GetLabel(406)"]
    m = re.search(r"frame (\d+)\s+(\w+)", lbl)
    return (int(m.group(1)), m.group(2)) if m else (None, lbl)


def ensure_playing_at(t):
    """Get near *t* (+-5 s) using only the editor's number keys, then play."""
    frame, mode = editor()
    if mode == "PAUSED":
        key(8)
        time.sleep(0.5)
    for _ in range(40):
        diff = t - kodi_time()
        if abs(diff) <= 5:
            break
        for size, fwd, back in ((120, 9, 7), (30, 6, 4), (10, 3, 1)):
            if abs(diff) >= size * 0.8 or size == 10:
                key(fwd if diff > 0 else back)
                break
        time.sleep(1.2)
    time.sleep(1.5)


# (name, keys, delta seconds, delay between keys, wait before pause)
VARIATIONS = [
    ("pause only", [], 0, 0.0, 1.0),
    ("9 then pause at once", [9], 120, 0.0, 0.0),
    ("9 then pause 0.3s", [9], 120, 0.0, 0.3),
    ("9 then pause 1s", [9], 120, 0.0, 1.0),
    ("6 6 6 quickly then pause", [6, 6, 6], 90, 0.05, 0.0),
    ("7 then pause at once", [7], -120, 0.0, 0.0),
    ("4 4 then pause at once", [4, 4], -60, 0.05, 0.0),
    ("3 then pause at once", [3], 10, 0.0, 0.0),
    ("9 7 then pause", [9, 7], 0, 0.1, 0.0),
    ("9 wait 3s then pause", [9], 120, 0.0, 3.0),
    ("6 6 then pause at once", [6, 6], 60, 0.05, 0.0),
    ("1 then pause at once", [1], -10, 0.0, 0.0),
]

results = []
for rep in range(REPEATS):
    for name, keys, delta, gap, wait in VARIATIONS:
        ensure_playing_at(START)
        before = kodi_time()
        t0 = time.monotonic()
        for k in keys:
            key(k)
            time.sleep(gap)
        time.sleep(wait)
        rpc("Input.ExecuteAction", {"action": PAUSE})
        elapsed = time.monotonic() - t0
        time.sleep(2.0)
        frame, mode = editor()
        got = frame / FPS if frame is not None else float("nan")
        expected = before + delta + elapsed
        err = got - expected
        flag = "  <-- WRONG" if abs(err) > 3 else ""
        results.append((name, err))
        print(f"{name:26s} before {before:7.2f}  expected {expected:7.2f}  editor {got:7.2f} "
              f"({mode})  error {err:+7.2f}{flag}", flush=True)

bad = [r for r in results if abs(r[1]) > 3]
print(f"\n{len(bad)} of {len(results)} pauses wrong")
