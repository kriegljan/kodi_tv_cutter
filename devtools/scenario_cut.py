#!/usr/bin/env python3
"""Live scenario in a running Kodi (one JSON-RPC connection):
open the first recording, close the START cut before FIRST_KEPT (the cut lies at the
bar after the frame in the picture), set an open cut,
press Cut, enter a name, wait for the background cut. Screenshots go to
Kodi's debug.screenshotpath."""

import sys
import time

import kodirpc
from kodi_goto import goto

FIRST_KEPT = int(sys.argv[1]) if len(sys.argv) > 1 else 1775   # Dame 00:35.25 @ 50 fps
OPEN_CUT_AT = float(sys.argv[2]) if len(sys.argv) > 2 else 100.0
NAME = sys.argv[3] if len(sys.argv) > 3 else "Dame Test"


def rpc(method, params=None):
    return kodirpc.call(method, params).get("result")


def key(k):
    rpc("Input.ExecuteAction", {"action": f"number{k}"})


def shot(label):
    rpc("Input.ExecuteAction", {"action": "screenshot"})
    print("screenshot:", label)
    time.sleep(1)


def seek(seconds):
    rpc("Player.Seek", {"playerid": 1, "value": {"time": {
        "hours": 0, "minutes": int(seconds // 60), "seconds": int(seconds % 60), "milliseconds": 0}}})


def window():
    return rpc("GUI.GetProperties", {"properties": ["currentwindow"]})["currentwindow"]["label"]


rpc("Addons.ExecuteAddon", {"addonid": "script.tvcutter"})
time.sleep(2)
print("recording:", rpc("XBMC.GetInfoLabels", {"labels": ["ListItem.Label"]}))
rpc("Input.Select")
time.sleep(4)
# 1) close the START cut: frame before the first kept one in the picture, cut bar after it
seek(FIRST_KEPT / 50 - 1.5)
time.sleep(1.2)
key(8)                       # pause
time.sleep(2.5)
print("at frame", goto(FIRST_KEPT - 1))
time.sleep(1)
key(5)
time.sleep(2.5)
shot("start cut closed before the first kept frame (red boxes left of the bar)")
# 2) open cut later in the film
key(8)                       # play
time.sleep(0.5)
seek(OPEN_CUT_AT)
time.sleep(1.2)
key(8)                       # pause
time.sleep(2.5)
key(5)                       # last kept frame -> open cut
time.sleep(1.5)
shot("open cut")
# 3) Cut button (focus starts on Play/Pause; Cut is below it)
rpc("Input.Down")
rpc("Input.Select")
time.sleep(1.5)
print("dialog:", window())
shot("name dialog")
rpc("Input.SendText", {"text": NAME, "done": True})
time.sleep(1.5)
print("window after cut:", window())
