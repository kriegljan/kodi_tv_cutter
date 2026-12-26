#!/usr/bin/env python3
"""Player keys must never reach what Kodi played before the editor opened.

Starts a music playlist, opens the editor on the first recording and presses
every player key through Kodi's keymap (Input.ButtonEvent = real key press),
with the editor playing and paused. After each key it checks that only the
recording is playing and the editor is still in front.

    scenario_background.py MUSIC_FILE [MUSIC_FILE...]
"""

import sys
import time

import kodirpc

# (keymap, button) - keyboard and remote/CEC names of Kodi's player keys
KEYS = [("KB", "space"), ("KB", "p"), ("KB", "x"), ("KB", "f"), ("KB", "r"),
        ("KB", "period"), ("KB", "comma"), ("KB", "play_pause"), ("KB", "stop"),
        ("KB", "next_track"), ("KB", "prev_track"),
        ("R1", "play"), ("R1", "pause"), ("R1", "stop"),
        ("R1", "forward"), ("R1", "reverse"), ("R1", "skipplus"), ("R1", "skipminus")]


def rpc(method, params=None):
    r = kodirpc.call(method, params)
    if "error" in r:
        return {"error": r["error"].get("message")}
    return r.get("result")


def state():
    players = rpc("Player.GetActivePlayers") or []
    playing = []
    for p in players:
        item = rpc("Player.GetItem", {"playerid": p["playerid"], "properties": ["file"]})["item"]
        speed = rpc("Player.GetProperties", {"playerid": p["playerid"], "properties": ["speed"]})["speed"]
        playing.append(f"{p['type']}:{item.get('file', '').rsplit('/', 1)[-1]}@{speed}")
    win = rpc("GUI.GetProperties", {"properties": ["currentwindow"]})["currentwindow"]
    return playing, win["id"]


def wait_editor(timeout=20):
    for _ in range(timeout * 2):
        playing, win = state()
        if win >= 13000 and any(p.startswith("video:") for p in playing):
            return win
        time.sleep(0.5)
    sys.exit(f"editor did not start: {state()}")


def start_music(files):
    rpc("Playlist.Clear", {"playlistid": 0})
    for f in files:
        rpc("Playlist.Add", {"playlistid": 0, "item": {"file": f}})
    rpc("Player.Open", {"item": {"playlistid": 0, "position": 0}})
    time.sleep(2)
    rpc("GUI.ActivateWindow", {"window": "home"})
    time.sleep(1)
    print("before editor:", state()[0])


def open_editor(name=None):
    """Open the editor on the first recording (or the first whose label contains *name*)."""
    rpc("Addons.ExecuteAddon", {"addonid": "script.tvcutter"})
    time.sleep(2.5)
    for _ in range(20 if name else 0):
        if name in rpc("XBMC.GetInfoLabels", {"labels": ["ListItem.Label"]})["ListItem.Label"]:
            break
        rpc("Input.Down")
        time.sleep(0.4)
    rpc("Input.Select")
    return wait_editor()


def editor_mode():
    lbl = rpc("XBMC.GetInfoLabels", {"labels": ["Control.GetLabel(406)"]})["Control.GetLabel(406)"]
    return "PAUSED" if "PAUSED" in lbl else "PLAYING" if "PLAYING" in lbl else lbl


def main():
    start_music(sys.argv[1:])
    editor_win = open_editor()
    print("editor window", editor_win, state()[0])
    bad = 0
    for keymap, button in KEYS:
        rpc("Input.ButtonEvent", {"button": button, "keymap": keymap})
        time.sleep(2.5)
        playing, win = state()
        note = ""
        if win == 10100:                       # stop key -> "save cut list?" (editor closes after it)
            video = [p for p in playing if p.startswith("video:")]
            ok = video == playing and len(video) == 1          # Kodi itself must not have stopped
            bad += not ok
            print(f"{keymap}:{button:11s} -> save dialog, behind it {playing}{'' if ok else '   <-- WRONG'}",
                  flush=True)
            rpc("Input.Back")
            time.sleep(2)
            editor_win = open_editor()
            continue
        mode = editor_mode()
        video = [p for p in playing if p.startswith("video:")]
        ok = (win == editor_win and playing == video and len(video) == 1
              and video[0].endswith("@0" if mode == "PAUSED" else "@1"))
        bad += not ok
        print(f"{keymap}:{button:11s} -> window {win} editor {mode:7s} {playing}{note}"
              f"{'' if ok else '   <-- WRONG'}", flush=True)
        if win != editor_win or not video:
            rpc("Player.Stop", {"playerid": 0})
            time.sleep(1)
            editor_win = open_editor() if win != editor_win else wait_editor()
    # a remote app (Kore, web interface) starts music via JSON-RPC: no keymap can stop that
    rpc("Player.Open", {"item": {"playlistid": 0, "position": 1}})
    time.sleep(6)
    playing, win = state()
    ok = win == editor_win and len(playing) == 1 and playing[0].startswith("video:")
    bad += not ok
    print(f"JSON-RPC music  -> window {win} {playing}{'' if ok else '   <-- WRONG'}", flush=True)
    # stop key -> "save?" dialog; play key while it is open must not start anything
    rpc("Input.ButtonEvent", {"button": "stop", "keymap": "R1"})
    time.sleep(1)
    rpc("Input.ButtonEvent", {"button": "play", "keymap": "R1"})
    time.sleep(2.5)
    playing, win = state()
    ok = win == 10100 and len(playing) == 1 and playing[0].startswith("video:")
    bad += not ok
    print(f"stop, then play -> window {win} {playing}{'' if ok else '   <-- WRONG'}", flush=True)
    rpc("Input.Back")
    time.sleep(2)
    print("after closing  ->", state())
    print(f"\n{bad} wrong")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
