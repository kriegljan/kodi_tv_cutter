#!/usr/bin/env python3
"""Key layout "remote" with real key presses (keyboard "KB" and remote "R1").

Checks after every key: which control has the focus, the editor's frame and
pause state, the number of cut list rows, and that only the recording plays.
Covers arrows on the video (playing / paused), FF/Rew, Skip, OK = mark,
moving into the buttons and the cut list and back, a fast series of presses,
and arrows inside a dialog (must not move the editor).

    scenario_remote.py RECORDING_NAME_PART MUSIC_FILE [MUSIC_FILE...]
"""

import sys
import time

from scenario_background import open_editor, rpc, start_music, state
from scenario_keys import decline_scene_cut
from scenario_workflow import editor, kodi_time

EDIT_FOCUS, CUT_LIST, PLAY, CUT, ABORT = 70, 50, 60, 62, 63
bad = 0


def key(button, keymap="R1", wait=1.0):
    rpc("Input.ButtonEvent", {"button": button, "keymap": keymap})
    time.sleep(wait)


def focus():
    v = rpc("XBMC.GetInfoLabels", {"labels": ["System.CurrentControlId"]})["System.CurrentControlId"]
    return int(v) if v.isdigit() else v


def check(step, focus_id=None, mode=None, frame=None, rows=None, window=13000, time_near=None, tol=2.5):
    global bad
    playing, win = state()
    f, m, n = editor() if win == 13000 else (None, None, None)
    fid = focus()
    problems = []
    if win != window:
        problems.append(f"window {win}")
    if len(playing) != 1 or not playing[0].startswith("video:"):
        problems.append(f"playing {playing}")
    if focus_id is not None and fid != focus_id:
        problems.append(f"focus {fid} != {focus_id}")
    if mode is not None and m != mode:
        problems.append(f"editor {m}")
    if frame is not None and f != frame:
        problems.append(f"frame {f} != {frame}")
    if rows is not None and n != rows:
        problems.append(f"rows {n} != {rows}")
    t = kodi_time() if playing else float("nan")
    if time_near is not None and abs(t - time_near) > tol:
        problems.append(f"time {t:.2f} != {time_near:.2f}")
    bad += bool(problems)
    print(f"{step:44s} focus {fid!s:4s} {m!s:7s} frame {f!s:6s} rows {n!s:3s}"
          f"{'   <-- WRONG: ' + ', '.join(problems) if problems else ''}", flush=True)
    return f, n


def main():
    start_music(sys.argv[2:])
    open_editor(sys.argv[1])
    time.sleep(3)
    _, rows = check("editor open", EDIT_FOCUS, "PLAYING")

    print("--- playing: arrows on the video = +-10 s")
    t = kodi_time()
    key("right", wait=1.5)
    check("R1 right", EDIT_FOCUS, "PLAYING", time_near=t + 10 + 1.5)
    t = kodi_time()
    key("left", wait=1.5)
    check("R1 left", EDIT_FOCUS, "PLAYING", time_near=t - 10 + 1.5)
    t = kodi_time()
    key("right", "KB", wait=1.5)
    check("KB right", EDIT_FOCUS, "PLAYING", time_near=t + 10 + 1.5)

    print("--- paused: arrows = 1 frame, FF/Rew = 5, Skip = 25")
    key("pause", wait=1.5)
    f, _ = check("R1 pause", EDIT_FOCUS, "PAUSED")
    for button, keymap, delta in [("right", "R1", 1), ("right", "R1", 1), ("left", "R1", -1),
                                  ("right", "KB", 1), ("left", "KB", -1),
                                  ("forward", "R1", 5), ("reverse", "R1", -5),
                                  ("skipplus", "R1", 25), ("skipminus", "R1", -25), ("skipplus", "R1", 25)]:
        key(button, keymap, wait=0.8)
        f += delta
        check(f"{keymap} {button}", EDIT_FOCUS, "PAUSED", frame=f)

    print("--- OK on the video = mark")
    key("select", wait=1.0)
    decline_scene_cut()
    _, rows = check("R1 select (OK): mark", EDIT_FOCUS, "PAUSED", frame=f)
    for _ in range(3):
        key("skipplus", wait=0.6)
        f += 25
    key("return", "KB", wait=1.0)
    decline_scene_cut()
    _, rows2 = check("75 frames on, KB return: mark", EDIT_FOCUS, "PAUSED", frame=f)

    print("--- fast series: 10 x right")
    for _ in range(10):
        key("right", wait=0.05)
    time.sleep(1.5)
    f += 10
    check("10 x right (50 ms apart)", EDIT_FOCUS, "PAUSED", frame=f)
    for _ in range(10):
        key("left", "KB", wait=0.05)
    time.sleep(1.5)
    f -= 10
    check("10 x KB left (50 ms apart)", EDIT_FOCUS, "PAUSED", frame=f)

    print("--- panel: arrows navigate, editor stays")
    key("down")
    check("R1 down -> Play button", PLAY, "PAUSED", frame=f)
    key("down")
    check("R1 down -> Cut", CUT, "PAUSED", frame=f)
    key("right")
    check("R1 right -> Abort", ABORT, "PAUSED", frame=f)
    key("left")
    check("R1 left -> Cut", CUT, "PAUSED", frame=f)
    key("left")
    check("R1 left -> video", EDIT_FOCUS, "PAUSED", frame=f)
    key("right")
    f += 1
    check("R1 right on the video: steps again", EDIT_FOCUS, "PAUSED", frame=f)
    key("up")
    check("R1 up -> cut list", CUT_LIST, "PAUSED", frame=f)
    key("left")
    check("R1 left -> video", EDIT_FOCUS, "PAUSED", frame=f)
    key("up")
    key("back")
    check("up, R1 back -> video", EDIT_FOCUS, "PAUSED", frame=f)
    key("left", "KB")
    f -= 1
    check("KB left on the video: steps", EDIT_FOCUS, "PAUSED", frame=f)
    key("down")
    key("left", "KB")
    check("down, KB left -> video", EDIT_FOCUS, "PAUSED", frame=f)
    key("down")
    key("select", wait=1.5)
    check("down, OK on Play button -> plays", PLAY, "PLAYING")
    key("back")
    check("R1 back -> video", EDIT_FOCUS, "PLAYING")
    key("pause", wait=1.5)
    f, _ = check("R1 pause", EDIT_FOCUS, "PAUSED")

    print("--- dialog in front: arrows must not move the editor")
    key("down")
    key("down")
    check("down, down -> Cut button", CUT, "PAUSED", frame=f)
    key("select", wait=2)
    _, win = state()
    print(f"    Cut pressed -> window {win} (dialog)")
    for button in ("right", "left", "down", "up", "skipplus", "pause"):
        key(button, wait=0.6)
    key("back", wait=1.5)      # cancel the naming dialog
    check("arrows/skip/pause in dialog, back", None, "PAUSED", frame=f)
    key("back")
    check("R1 back -> video", EDIT_FOCUS, "PAUSED", frame=f)
    print(f"\n{bad} wrong")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
