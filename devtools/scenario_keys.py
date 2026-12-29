#!/usr/bin/env python3
"""Settings > Editor > Assign keys... with real key presses, music in the background.

Goes through Kodi's add-on settings to the "Assign keys..." entry and assigns:
  Undo      <- Play (built-in key of play/pause: asks -> No: nothing changes)
  Undo      <- Red
  Next mark <- Green
  Small step forward <- Red (already Undo: asks -> No), then Scroll Lock (keyboard)
  Set mark  <- Left (refused: navigation), then Back (cancel)
After every key: the music behind the dialogs still plays (the capture keymap
took the key), no other window opened. Then opens the editor on the recording
and uses the own keys: Red = undo, Green = jump to the next mark, Scroll Lock
= one frame forward. Own keys, cut lists and the music playlist are restored at the end.

    scenario_keys.py RECORDING_NAME_PART MUSIC_FILE [MUSIC_FILE...]
"""

import json
import os
import re
import sys
import time

import kodirpc
from scenario_background import open_editor, rpc, start_music, state
from scenario_workflow import editor

DATA = os.path.expanduser("~/.kodi/userdata/addon_data/script.tvcutter")
KEYS = os.path.join(DATA, "keys.json")
CUTLISTS = os.path.join(DATA, "cutlists")
LAUNCH = os.path.expanduser("~/.kodi/userdata/keymaps/zz_tvcutter_dev_launch.xml")
SETTINGS, SELECT, YESNO, NOTIFICATION = 10140, 12000, 10100, 10107
bad = 0


def builtin(cmd):
    """Run a Kodi builtin (JSON-RPC has no method for it): temporary key -> builtin."""
    with open(LAUNCH, "w") as f:
        f.write(f"<keymap><global><keyboard><launch_app2_pc_icon>{cmd}</launch_app2_pc_icon>"
                "</keyboard></global></keymap>")
    rpc("Input.ExecuteAction", {"action": "reloadkeymaps"})
    time.sleep(0.5)
    rpc("Input.ButtonEvent", {"button": "launch_app2_pc_icon", "keymap": "KB"})
    time.sleep(0.3)
    os.remove(LAUNCH)
    rpc("Input.ExecuteAction", {"action": "reloadkeymaps"})


def labels(*names):
    return rpc("XBMC.GetInfoLabels", {"labels": list(names)})


def focused():
    return labels("System.CurrentControl")["System.CurrentControl"]


def top_window():
    """Topmost window or dialog (the capture dialog has an id >= 13000)."""
    return rpc("GUI.GetProperties", {"properties": ["currentwindow"]})["currentwindow"]["id"]


def key(button, keymap="R1", wait=0.8):
    rpc("Input.ButtonEvent", {"button": button, "keymap": keymap})
    time.sleep(wait)


def check(step, window=None, music=True, extra=None):
    global bad
    playing, _ = state()
    win = top_window()
    problems = []
    if window is not None and win != window:
        problems.append(f"window {win} != {window}")
    if music and not (len(playing) == 1 and playing[0].startswith("audio:") and playing[0].endswith("@1")):
        problems.append(f"music should play on: {playing}")
    if extra:
        problems.append(extra)
    bad += bool(problems)
    print(f"{step:52s} window {win:6d} {playing}{'   <-- WRONG: ' + ', '.join(problems) if problems else ''}",
          flush=True)


def own_keys():
    try:
        with open(KEYS) as f:
            return {a: (k["device"], k["name"]) if k["name"] else ("code", k["code"])
                    for a, k in json.load(f)["keys"].items()}
    except FileNotFoundError:
        return {}


def walk_to(label, max_steps=30, direction="Input.Down"):
    for _ in range(max_steps):
        if focused().startswith(label):
            return True
        rpc(direction)
        time.sleep(0.25)
    return focused().startswith(label)


def open_assign_keys():
    builtin("Addon.OpenSettings(script.tvcutter)")
    time.sleep(2)
    rpc("Input.Left")                       # settings list -> categories
    time.sleep(0.4)
    if not walk_to("Editor"):
        sys.exit(f"category 'Editor' not found (focus: {focused()})")
    rpc("Input.Right")
    time.sleep(0.4)
    if not walk_to("Assign keys"):
        sys.exit(f"'Assign keys...' not found (focus: {focused()})")
    rpc("Input.Select")
    time.sleep(1.5)
    check("settings > Editor > Assign keys...", SELECT)


def list_item(name):
    """Focus the row of the select dialog that starts with *name*; its label and label2."""
    for direction in ("Input.Down", "Input.Up"):
        for _ in range(15):
            v = labels("ListItem.Label", "ListItem.Label2")
            if v["ListItem.Label"] == name or v["ListItem.Label"].startswith((name + ":", name + " (")):
                return v["ListItem.Label"], v["ListItem.Label2"]
            rpc(direction)
            time.sleep(0.2)
    sys.exit(f"row {name!r} not found")


def capture(name, expect_action=None, music=True):
    """Select the row of action *name*: the capture dialog for it must open (*music*:
    the music still plays behind it - not inside the editor, there the recording plays)."""
    expect_action = expect_action or name
    list_item(name)
    rpc("Input.Select")
    time.sleep(1.2)
    win = top_window()
    shown = labels("Control.GetLabel(12)")["Control.GetLabel(12)"]
    check(f"'{name}' selected -> capture dialog", None, music=music,
          extra=None if win >= 13000 and shown.startswith(expect_action) else f"capture dialog? {win} {shown!r}")


def key_mapping_rows(names):
    """With the focus on the editor's video: open the Key mapping window (button bottom
    right), read the keys of the rows *names*, close it and go back to the video."""
    for _ in range(3):                      # video -> Pause -> Cut -> Key mapping
        key("down", wait=0.5)
    key("select", wait=1.5)
    rows = {n: list_item(n)[1] for n in names}
    key("back", wait=1.0)                   # close the window
    key("back", wait=1.0)                   # from the button back to the video
    return rows


def answer_yesno(yes):
    """Focus Yes/No in the confirm dialog and press it."""
    want = "Yes" if yes else "No"
    for move in ("Input.Left", "Input.Right", "Input.Left", "Input.Right"):
        if focused() == want:
            break
        rpc(move)
        time.sleep(0.3)
    rpc("Input.Select")
    time.sleep(1.2)


def decline_scene_cut(timeout=3.0):
    """After a mark near a scene cut the editor asks whether to move the mark there
    (settings > Editor > Scene cuts): answer No, so the mark stays where the keys put
    it. Returns the question, or None if none came within *timeout* s."""
    end = time.time() + timeout
    while time.time() < end:
        if top_window() == YESNO:
            text = labels("Control.GetLabel(9)")["Control.GetLabel(9)"]
            answer_yesno(False)
            print(f"    (scene cut question answered No: {text[:70]!r})")
            return text
        time.sleep(0.2)
    return None


BACKUP = CUTLISTS + ".scenario-backup"   # stays if the script dies: restore by hand


def move_cutlists_aside():
    """The editor starts with an empty cut list (restore_cutlists() puts them back)."""
    if os.path.exists(BACKUP):
        sys.exit(f"{BACKUP} exists - restore it first")
    os.makedirs(BACKUP)
    for name in os.listdir(CUTLISTS) if os.path.isdir(CUTLISTS) else []:
        os.rename(os.path.join(CUTLISTS, name), os.path.join(BACKUP, name))


def close_editor():
    """Leave an open editor (answer "save?" with No). Must happen *before* the cut
    lists are restored: the editor deletes or saves the list of its recording when
    it closes - after a restore that would hit the user's real cut list."""
    for _ in range(5):
        playing, win = state()
        video = any(p.startswith("video:") for p in playing)
        if win == YESNO and video:
            answer_yesno(False)       # e.g. the repeat prompt: the editor is still behind it
            continue
        if win < 13000 or not video:
            return
        key("stop", wait=1.5)
        if top_window() == YESNO:
            answer_yesno(False)
        time.sleep(1.5)


def close_dialogs():
    """Back out of TV Cutter's dialogs (yes/no = No, list, settings) before own keys
    are restored: a still open Assign keys list would save over the restored file."""
    for _ in range(6):
        playing, win = state()
        if win == 10000 or (win >= 13000 and any(p.startswith("video:") for p in playing)):
            return                    # home, or the editor (close_editor() handles it)
        rpc("Input.Back")
        time.sleep(1.2)


def restore_cutlists():
    if not os.path.isdir(BACKUP):
        return
    try:
        close_editor()
    except OSError as e:          # Kodi not reachable: no editor that could still write
        print(f"(close_editor: {e!r})")
    for name in os.listdir(CUTLISTS) if os.path.isdir(CUTLISTS) else []:
        os.remove(os.path.join(CUTLISTS, name))          # made by this test
    for name in os.listdir(BACKUP):
        os.rename(os.path.join(BACKUP, name), os.path.join(CUTLISTS, name))
    os.rmdir(BACKUP)


def main():
    global bad
    print("--- settings > Assign keys")
    open_assign_keys()
    row_undo, row_next, row_step, row_mark = "Undo", "Jump to the next mark", "Small step forward", "Set mark"

    capture(row_undo, "Undo")
    key("play", wait=1.5)                   # built-in key of play/pause -> asks
    check("Play pressed -> 'built-in key ... instead?'", YESNO)
    answer_yesno(False)
    check("No -> back in the list, nothing assigned", SELECT,
          extra=None if own_keys() == {} else f"keys {own_keys()}")

    capture(row_undo, "Undo")
    key("red", wait=1.5)                    # normally opens Kodi's TV window
    check("Red pressed -> assigned, list again", SELECT,
          extra=None if own_keys() == {"undo": ("remote", "red")} else f"keys {own_keys()}")
    label, label2 = list_item(row_undo)
    print(f"    list row: {label!r} / {label2!r}")
    if "Red" not in label or "2" not in label2:
        bad += 1
        print("    <-- WRONG row text")

    capture(row_next, "Jump to the next mark")
    key("green", wait=1.5)
    check("Green -> Next mark", SELECT,
          extra=None if own_keys().get("nextmark") == ("remote", "green") else f"keys {own_keys()}")

    capture(row_step)
    key("red", wait=1.5)
    check("Red for small step -> 'already your key for Undo'", YESNO)
    answer_yesno(False)
    check("No -> unchanged", SELECT, extra=None if own_keys().get("undo") == ("remote", "red") else
          f"keys {own_keys()}")
    capture(row_step)
    key("scrolllock", "KB", wait=1.5)
    check("Scroll Lock (keyboard) -> small step forward", SELECT,
          extra=None if "fwd_small" in own_keys() else f"keys {own_keys()}")
    print(f"    small step key: {own_keys().get('fwd_small')}")

    capture(row_mark, "Set mark")
    key("left", wait=0.8)
    msg = labels("Control.GetLabel(14)")["Control.GetLabel(14)"]
    check("Left -> refused, dialog stays", None, extra=None if top_window() >= 13000 and msg else
          f"window {top_window()} message {msg!r}")
    key("back", wait=1.2)
    check("Back -> cancelled", SELECT, extra=None if "mark" not in own_keys() else f"keys {own_keys()}")

    capture(row_mark, "Set mark")
    for _ in range(12):                     # nothing pressed: closes after 10 s
        time.sleep(1)
        if top_window() < 13000:
            break
    check("nothing pressed -> closes after 10 s", SELECT,
          extra=None if "mark" not in own_keys() else f"keys {own_keys()}")
    leftover = os.path.exists(os.path.expanduser("~/.kodi/userdata/keymaps/script.tvcutter.capture.xml"))
    if leftover:
        bad += 1
        print("    <-- WRONG: capture keymap still installed")

    key("back", wait=1.0)
    check("Back -> settings", SETTINGS)
    key("back", wait=1.5)
    print("own keys:", own_keys())

    print("--- editor with the own keys (empty cut list)")
    move_cutlists_aside()
    open_editor(sys.argv[1])
    time.sleep(3)
    rows = key_mapping_rows(["Undo", "Jump to the next mark"])
    print(f"    Key mapping window: {rows}")
    if "Red" not in rows["Undo"] or "Green" not in rows["Jump to the next mark"]:
        bad += 1
        print("    <-- WRONG keys in the Key mapping window")

    def ed_check(step, frame=None, rows=None):
        global bad
        playing, win = state()
        f, mode, n = editor()
        problems = []
        if win < 13000:
            problems.append(f"window {win}")
        if len(playing) != 1 or not playing[0].startswith("video:"):
            problems.append(f"playing {playing}")
        if frame is not None and f != frame:
            problems.append(f"frame {f} != {frame}")
        if rows is not None and n != rows:
            problems.append(f"rows {n} != {rows}")
        bad += bool(problems)
        print(f"{step:52s} {mode!s:7s} frame {f!s:6s} rows {n!s:3s}"
              f"{'   <-- WRONG: ' + ', '.join(problems) if problems else ''}", flush=True)
        return f, n

    key("pause", wait=1.5)
    f0, _ = ed_check("pause (open cut from 0:00)", rows=1)
    key("select", wait=1.0)                       # OK = mark
    decline_scene_cut()
    ed_check("OK: mark = first kept frame", frame=f0, rows=1)
    for _ in range(4):
        key("skipplus", wait=0.5)
    key("select", wait=1.0)
    decline_scene_cut()
    f1, _ = ed_check("4 x Skip+, OK: mark = new open cut", frame=f0 + 100, rows=2)
    key("red", wait=1.2)
    ed_check("Red = undo (own key)", frame=f1, rows=1)
    key("select", wait=1.0)
    decline_scene_cut()
    ed_check("OK: mark again", frame=f1, rows=2)
    for _ in range(4):
        key("skipminus", wait=0.5)
    for _ in range(2):
        key("skipminus", wait=0.5)
    ed_check("6 x Skip-", frame=f0 - 50)
    key("green", wait=1.5)
    ed_check("Green = jump to the next mark (own key)", frame=f0)
    key("scrolllock", "KB", wait=1.0)
    ed_check("Scroll Lock = 1 frame forward (own key)", frame=f0 + 1)
    key("scrolllock", "KB", wait=1.0)
    ed_check("Scroll Lock again", frame=f0 + 2)

    print("--- Key mapping window > Change keys: Yellow for 'Medium step back'")
    for _ in range(3):
        key("down", wait=0.5)
    fid = labels("System.CurrentControlId")["System.CurrentControlId"]
    key("select", wait=1.5)
    check("video, 3 x down, OK on 'Key mapping'", None, music=False,
          extra=None if fid == "64" and top_window() >= 13000 else f"focus {fid}, window {top_window()}")
    key("skipplus", wait=1.0)               # must not reach the editor (checked below: no +25)
    key("right", wait=0.6)                  # list -> "Change keys..."
    key("select", wait=1.5)
    check("Change keys... -> Assign keys list", SELECT, music=False)
    capture("Medium step back", music=False)
    key("yellow", wait=1.5)
    check("Yellow -> Medium step back, list again", SELECT, music=False,
          extra=None if own_keys().get("back_medium") == ("remote", "yellow") else f"keys {own_keys()}")
    key("back", wait=1.5)                   # Assign keys list -> Key mapping window
    _, keys_row = list_item("Medium step back")
    check("back in the Key mapping window, row updated", None, music=False,
          extra=None if "Yellow" in keys_row else f"row {keys_row!r}")
    key("back", wait=1.0)
    key("back", wait=1.0)
    key("yellow", wait=1.2)
    ed_check("Yellow right away: 5 back (Skip+ in the window ignored)", frame=f0 + 2 - 5)
    key("stop", wait=1.5)                          # leave: "save?" -> No (cut list is restored anyway)
    answer_yesno(False)
    time.sleep(2)
    print("after the editor:", state())


if __name__ == "__main__":
    try:
        if os.path.exists(KEYS):
            os.rename(KEYS, KEYS + ".scenario-backup")
        start_music(sys.argv[2:])
        main()
    finally:
        if os.path.exists(LAUNCH):
            os.remove(LAUNCH)
        try:
            close_dialogs()
        except OSError as e:          # Kodi not reachable: nothing can save any more
            print(f"(close_dialogs: {e!r})")
        if os.path.exists(KEYS):
            os.remove(KEYS)
        if os.path.exists(KEYS + ".scenario-backup"):
            os.rename(KEYS + ".scenario-backup", KEYS)
        restore_cutlists()
        rpc("Player.Stop", {"playerid": 0})
        rpc("Playlist.Clear", {"playlistid": 0})
        print(f"\n{bad} wrong")
    sys.exit(1 if bad else 0)
