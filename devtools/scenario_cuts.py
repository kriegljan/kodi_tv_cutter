#!/usr/bin/env python3
"""Scene cuts in a real Kodi: snapping marks (asks first) and the previous / next cut keys.

Run it through with_clean_cutlists.py (cut lists and own keys are moved aside
and restored afterwards):

    with_clean_cutlists.py scenario_cuts.py Cinderella

Own keys Green = next scene cut, Red = previous scene cut are written to
keys.json before the editor opens. Cuts lie at the red bar after the frame in
the big picture. On Cinderella (VOX, 25 fps):
  - paused: Green x3 lands on increasing frames (the frame before each cut),
    Red goes back one
  - OK at 1900 (end of the open cut from 0:00) -> asks, No -> the mark stays
  - OK 10 frames before the ad (last kept 3255 = 02:10.05) -> asks, Yes -> 3255;
    undo (2) moves it back, the mark stays; undo again removes it
  - OK 10 frames before the end of the ads (last ad frame 8369, first kept 8370 =
    05:34.20) -> asks, Yes -> 8370; then the repeat prompt proposes 06:55.10
  - playing: Green jumps forward and playback goes on
Screenshots (Kodi's debug.screenshotpath) show the cut bar. Needs the settings
"Offer to move a mark ..." and "Find scene cuts ..." on (default).
"""

import json
import os
import re
import sys
import time

from kodi_goto import goto
from scenario_background import open_editor, rpc, state
from scenario_keys import KEYS, YESNO, answer_yesno, key, key_mapping_rows, labels, top_window
from scenario_workflow import editor

bad = 0


def report(step, ok, detail=""):
    global bad
    bad += not ok
    print(f"{step:60s} {detail}{'' if ok else '   <-- WRONG'}", flush=True)


def status():
    return labels("Control.GetLabel(402)")["Control.GetLabel(402)"]


def row(i):
    name = f"Container(50).ListItemAbsolute({i}).Label"
    return labels(name)[name]


EDIT_FOCUS, PLAY = 70, 60


def focus_id():
    v = labels("System.CurrentControlId")["System.CurrentControlId"]
    return int(v) if v.isdigit() else v


def shot(label):
    """Kodi screenshot; prints the file (in Kodi's debug.screenshotpath)."""
    rpc("Input.ExecuteAction", {"action": "screenshot"})
    time.sleep(1.5)
    try:
        with open(os.path.expanduser("~/.kodi/userdata/guisettings.xml")) as f:
            folder = re.search(r'id="debug.screenshotpath">([^<]*)<', f.read()).group(1)
        newest = max((os.path.join(folder, n) for n in os.listdir(folder)), key=os.path.getmtime)
    except (OSError, AttributeError, ValueError):
        newest = "?"
    print(f"    screenshot ({label}): {newest}")
    time.sleep(5)                                # the "screenshot saved" toast closes
    f = focus_id()
    print(f"    focus after the screenshot toast: {f}{'' if f == EDIT_FOCUS else ' (moved off the video)'}")
    if f == PLAY:
        key("left", wait=0.8)                    # Play -> video (skin navigation)


def answer(yes, expect=None, timeout=10.0):
    """Wait for the yes/no dialog, check its text, answer it. Returns the text."""
    if not wait_for(lambda: top_window() == YESNO or None, timeout):
        report("question asked", False, "no dialog")
        return ""
    text = labels("Control.GetLabel(9)")["Control.GetLabel(9)"]
    if expect is not None:
        report(f"question mentions {expect}", expect in text, repr(text))
    answer_yesno(yes)
    time.sleep(0.5)
    report("focus back on the video after the question", focus_id() == EDIT_FOCUS, f"focus {focus_id()}")
    return text


def wait_for(cond, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        value = cond()
        if value:
            return value
        time.sleep(0.2)
    return None


LOG = os.path.expanduser("~/.kodi/temp/kodi.log")


def main():
    # with_clean_cutlists.py moved the user's own keys aside (if any) and puts them
    # back; the keys written here must not stay when the user had none
    try:
        run()
    finally:
        if os.path.exists(KEYS):
            os.remove(KEYS)
    print("OK" if not bad else f"{bad} problem(s)")
    sys.exit(1 if bad else 0)


def run():
    log_start = os.path.getsize(LOG) if os.path.exists(LOG) else 0
    os.makedirs(os.path.dirname(KEYS), exist_ok=True)
    with open(KEYS, "w") as f:
        json.dump({"version": 1, "keys": {
            "next_cut": {"device": "remote", "name": "green", "mods": [], "code": 0},
            "prev_cut": {"device": "remote", "name": "red", "mods": [], "code": 0}}}, f)
    open_editor(sys.argv[1] if len(sys.argv) > 1 else "Cinderella")
    time.sleep(3)
    rows = key_mapping_rows(["Jump to the next scene cut", "Jump to the previous scene cut"])
    report("own keys in the Key mapping window", "Green" in rows["Jump to the next scene cut"]
           and "Red" in rows["Jump to the previous scene cut"], repr(rows))

    print("--- paused: next / previous cut (the frame before the cut: the bar lies on it)")
    key("pause", wait=1.5)
    frames = [editor()[0]]
    for i in range(3):
        before = frames[-1]
        t0 = time.time()
        key("green", wait=0.1)
        f = wait_for(lambda: (lambda x: x if x is not None and x != before else None)(editor()[0]))
        frames.append(f)
        report(f"Green #{i + 1}", f is not None and f > before, f"frame {before} -> {f}  ({time.time() - t0:.2f} s)")
    t0 = time.time()
    key("red", wait=0.1)
    f = wait_for(lambda: (lambda x: x if x == frames[-2] else None)(editor()[0]), 5)
    report("Red: back to the previous cut", f == frames[-2], f"frame {f} ({time.time() - t0:.2f} s)")
    time.sleep(1.5)
    shot(f"cut bar on the cut after frame {f}")

    print("--- snapping a mark (the recording starts with an open cut: 1st OK = its end)")
    key("pause", wait=1.0)                       # play, skip 120 s, pause near frame 3000
    key("skipplus", wait=1.5)
    key("pause", wait=1.5)
    goto(1900)
    key("select", wait=0.2)                      # end of the open cut: after 1900 (a cut is nearby)
    answer(False)                                # No: the mark stays
    report("No -> mark stays (kept again from 01:16.01)", "01:16.01" in row(0), f"row {row(0)!r}")
    goto(3245)                                   # 10 frames before the ad (last kept 3255)
    t0 = time.time()
    key("select", wait=0.1)
    wait_for(lambda: top_window() == YESNO or None, 10)
    print(f"    question after {time.time() - t0:.2f} s")
    answer(True, "between 00:02:10.05 and 00:02:10.06")
    ok = wait_for(lambda: "02:10.05" in row(1) or None, 5)
    report("Yes -> last kept 02:10.05", bool(ok), f"row {row(1)!r}, status {status()!r}")
    report("cut bar on the cut (frame 3255 in the picture)", editor()[0] == 3255, f"frame {editor()[0]}")
    time.sleep(1.5)
    shot("snapped start mark, bar between 3255 and 3256")
    key("two", wait=1.0)                         # undo: moved back
    report("undo -> back to 02:09.20", "02:09.20" in row(1), f"row {row(1)!r}, status {status()!r}")
    key("two", wait=1.0)                         # undo: mark removed
    report("undo again -> mark removed", editor()[2] == 1, f"rows {editor()[2]}")
    goto(3245)
    key("select", wait=0.1)
    answer(True)
    wait_for(lambda: "02:10.05" in row(1) or None, 5)
    key("pause", wait=1.0)                       # play, +120 s +30 s +30 s (~310 s), pause
    key("skipplus", wait=1.0)
    key("forward", wait=1.0)
    key("forward", wait=1.0)
    key("pause", wait=1.5)
    goto(8359)                                   # 10 frames before the last ad frame (8369)
    key("select", wait=0.1)
    answer(True, "between 00:05:34.19 and 00:05:34.20")
    ok = wait_for(lambda: "05:34.20" in row(1) or None, 5)
    report("Yes -> kept again from 05:34.20", bool(ok), f"row {row(1)!r}")
    # the cut is complete: the repeat detection runs on the snapped end and asks
    prompt = wait_for(lambda: top_window() == YESNO or None, 20)
    text = labels("Control.GetLabel(9)")["Control.GetLabel(9)"] if prompt else ""
    report("repeat prompt proposes 06:55.10", "06:55.10" in text, repr(text))
    if prompt:
        answer_yesno(False)

    print("--- playing: next cut")
    key("pause", wait=2.0)                       # play
    f0, mode, _ = editor()
    key("green", wait=2.0)
    f1, mode1, _ = editor()
    playing, _ = state()
    report("Green while playing -> jumped forward, plays on",
           mode1 == "PLAYING" and f1 is not None and f0 is not None and f1 > f0,
           f"{mode} {f0} -> {mode1} {f1}  {playing}")

    with open(LOG, "rb") as f:
        f.seek(log_start)
        new = f.read().decode("utf-8", "replace").splitlines()
    errors = [line.strip() for line in new if "script.tvcutter" in line
              and ("ERROR" in line or "scene cut" in line.lower() or "snapped" in line)]
    print("--- log:")
    for line in errors[-12:]:
        print("   ", line[:200])
    report("no errors in the log", not any("ERROR" in e for e in errors))


if __name__ == "__main__":
    main()
