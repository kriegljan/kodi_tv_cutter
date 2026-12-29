#!/usr/bin/env python3
"""Editing workflow with real remote keys while music waits in the background.

Starts a music playlist, opens the editor on the first recording and runs
CYCLES times:  pause, frame steps 3/6/9/1, mark (5), play, 9 x3, pause (8),
play, 6, pause, 4 x3, mark (5) = cut complete, play, 7 x2, pause, 7, play,
6 6 4  (start with an empty cut list; overlapping cuts merge)
Then the end phase: 9 until the end, then play/pause/7/4/5 there.

All keys go through Kodi's keymap (Input.ButtonEvent, remote "R1"), like a
real remote. After every step:
  * only the recording plays (no music) and the editor is in front
  * Kodi's pause state matches the editor
  * position: paused -> exact frame; playing -> Kodi time within +-2 s
  * (cut list rows are printed for information)

    scenario_workflow.py CYCLES RECORDING_NAME_PART MUSIC_FILE [MUSIC_FILE...]
    (a recording of >= 8 minutes, e.g. Cinderella)
"""

import re
import sys
import time

import kodirpc
from scenario_background import open_editor, rpc, start_music, state

DIGITS = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine"]
FRAME_STEPS = {3: 1, 6: 5, 9: 25, 1: -1, 4: -5, 7: -25}       # paused (default settings)
SECOND_STEPS = {3: 10, 6: 30, 9: 120, 1: -10, 4: -30, 7: -120}  # playing


def press(button):
    rpc("Input.ButtonEvent", {"button": button, "keymap": "R1"})


def kodi_time():
    pid = rpc("Player.GetActivePlayers")[0]["playerid"]
    t = rpc("Player.GetProperties", {"playerid": pid, "properties": ["time"]})["time"]
    return t["hours"] * 3600 + t["minutes"] * 60 + t["seconds"] + t["milliseconds"] / 1000


def editor():
    # control 406: invisible "frame N PAUSED|PLAYING" (the visible info line has no frame number)
    labels = rpc("XBMC.GetInfoLabels", {"labels": ["Control.GetLabel(406)", "Container(50).NumItems"]})
    m = re.search(r"frame (\d+)\s+(\w+)", labels["Control.GetLabel(406)"])
    cuts = int(labels["Container(50).NumItems"] or 0)
    return (int(m.group(1)), m.group(2), cuts) if m else (None, labels["Control.GetLabel(406)"], cuts)


class Run:
    def __init__(self, editor_win):
        self.win = editor_win
        self.bad = 0
        self.fps = None
        self.frame = None        # expected frame while paused

    def check(self, step, paused, expect_time=None, expect_frame=None, cuts=None, tol=2.0):
        playing, win = state()
        frame, mode, ncuts = editor()
        problems = []
        if win != self.win:
            problems.append(f"window {win}")
        if len(playing) != 1 or not playing[0].startswith("video:"):
            problems.append(f"playing {playing}")
        if mode != ("PAUSED" if paused else "PLAYING"):
            problems.append(f"editor {mode}")
        speed = playing[0].rsplit("@", 1)[-1] if playing else "?"
        if speed != ("0" if paused else "1"):
            problems.append(f"Kodi speed {speed}")
        t = kodi_time() if playing else float("nan")
        if expect_frame is not None and frame != expect_frame:
            problems.append(f"frame {frame} != {expect_frame}")
        if expect_time is not None and abs(t - expect_time) > tol:
            problems.append(f"time {t:.2f} != {expect_time:.2f}")
        # (cut list rows are only printed: a new list starts with an open cut at 0:00,
        # and overlapping cuts merge - the count is not simply "one more per cut")
        self.bad += bool(problems)
        print(f"{step:28s} {mode:7s} frame {frame}  kodi {t:8.2f}  cuts {ncuts}"
              f"{'   <-- WRONG: ' + ', '.join(problems) if problems else ''}", flush=True)
        return frame, t, ncuts

    def pause(self, button, cuts):
        press(button)
        time.sleep(2)
        frame, t, _ = self.check(f"pause ({button})", True, cuts=cuts)
        if self.fps is None and frame and t > 1:
            self.fps = min((25, 30, 50, 60), key=lambda f: abs(frame / t - f))
        self.frame = frame
        # the editor takes the frame at the key press; Kodi's player stops a bit later
        if frame is not None and self.fps and abs(frame / self.fps - t) > 1.0:
            self.bad += 1
            print(f"    <-- WRONG: Kodi at {t:.2f}s, editor frame {frame} = {frame / self.fps:.2f}s")

    def play(self, button, cuts):
        press(button)
        start = time.monotonic()
        time.sleep(2)
        before = self.frame / self.fps if self.frame is not None and self.fps else None
        self.check(f"play ({button})", False, cuts=cuts,
                   expect_time=None if before is None else before + time.monotonic() - start, tol=2.5)

    def frame_steps(self, digits, cuts):
        for d in digits:
            press(DIGITS[d])
            time.sleep(1.5)
            self.frame += FRAME_STEPS[d]
            self.check(f"  paused {d}", True, expect_frame=self.frame, cuts=cuts)

    def skips(self, digits, cuts):
        for d in digits:
            before = kodi_time()
            start = time.monotonic()
            press(DIGITS[d])
            time.sleep(2.5)
            self.check(f"  playing {d}", False, cuts=cuts, tol=2.5,   # mpeg2: GOP-sized seeks
                       expect_time=before + SECOND_STEPS[d] + time.monotonic() - start)

    def mark(self, cuts, label):
        press("five")
        time.sleep(1.5)
        self.check(f"mark (5): {label}", True, expect_frame=self.frame, cuts=cuts)


def main():
    cycles = int(sys.argv[1])
    start_music(sys.argv[3:])
    run = Run(open_editor(sys.argv[2]))
    time.sleep(3)
    print("editor:", state())
    cuts = editor()[2]
    for cycle in range(cycles):
        print(f"--- cycle {cycle + 1}")
        run.pause("pause", cuts)
        run.frame_steps([3, 6, 9, 1], cuts)
        run.mark(cuts, "cut start")
        run.play("play", cuts)
        run.skips([9, 9], cuts)
        run.pause("eight", cuts)
        run.play("play", cuts)
        run.skips([6], cuts)
        run.pause("pause", cuts)
        run.frame_steps([4, 4, 4], cuts)
        cuts += 1
        run.mark(cuts, "cut end")
        run.play("eight", cuts)
        run.skips([7, 7], cuts)
        run.pause("play", cuts)          # the play key toggles too
        run.frame_steps([7], cuts)
        run.play("pause", cuts)
        run.skips([6, 6, 4], cuts)
    print("--- end of the recording")
    for _ in range(6):                    # 9 until the editor stops at the end
        press("nine")
        time.sleep(2)
    end = [("play", 2.5), ("pause", 2), ("seven", 2), ("play", 2.5), ("seven", 2.5), ("pause", 2),
           ("four", 1.5), ("five", 1.5), ("play", 2.5), ("nine", 2.5), ("eight", 2), ("one", 1.5)]
    for button, wait in [("-", 0)] + end:
        if button != "-":
            press(button)
            time.sleep(wait)
        playing, win = state()
        frame, mode, ncuts = editor()
        speed = playing[0].rsplit("@", 1)[-1] if len(playing) == 1 else "?"
        ok = (win == run.win and len(playing) == 1 and playing[0].startswith("video:")
              and speed == ("0" if mode == "PAUSED" else "1"))
        run.bad += not ok
        print(f"end {button:6s} -> {mode:7s} frame {frame} {playing}{'' if ok else '   <-- WRONG'}", flush=True)
    print(f"\n{run.bad} wrong")
    return 1 if run.bad else 0


if __name__ == "__main__":
    sys.exit(main())
