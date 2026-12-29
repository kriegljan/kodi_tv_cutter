"""Control ids and geometry of the editor window (1080i coordinates).
Shared by devtools/gen_skin.py (skin XML) and editor_window.py.

     recording title                   Cut list
    +----------------------------+  +-----------------+
    |                            |  | cut list        |
    |   video (windowed)         |  |                 |
    |   / exact frame (paused)   |  |                 |
    |                            |  | [    Pause    ] |
    |                            |  | [Cut]  [Abort]  |
    +----------------------------+  +-----------------+
    time / duration  PAUSED                     status
    [f-5] ... [f-1] [ f ] | [f+1] ... [f+5]   frame strip, | = cut bar
    ==========================================  timeline (green = kept, red = cut)
                                  [Key mapping]
"""

# headings above the video and the cut list
TITLE_Y, HEADING_H = 12, 40
# video area (videowindow + exact frame image while paused)
VIDEO_X, VIDEO_Y, VIDEO_W, VIDEO_H = 30, 58, 1280, 720

# right panel: list and buttons from the top to the bottom edge of the video
PANEL_X, PANEL_W = 1340, 550
BUTTON_H, BUTTON_GAP = 60, 10
BUTTON_Y = VIDEO_Y + VIDEO_H - 2 * BUTTON_H - BUTTON_GAP
LIST_Y, LIST_ITEM_H = VIDEO_Y, 50
LIST_H = BUTTON_Y - 20 - LIST_Y
BUTTON_W = (PANEL_W - BUTTON_GAP) // 2

# strip of frames around the current position: 5 before, current, 5 after. Cuts lie
# between frames: the red cut bar sits in a wider gap after the current frame (the
# big picture), where a mark cuts
STRIP_COUNT = 11
STRIP_CURRENT = STRIP_COUNT // 2
THUMB_W, THUMB_H, THUMB_GAP = 160, 90, 10
CUT_GAP, CUT_BAR_W, CUT_BAR_OVER = 30, 8, 14     # gap at the bar, bar width, bar beyond the thumbs
STRIP_LEFT = (1920 - (STRIP_COUNT * THUMB_W + (STRIP_COUNT - 2) * THUMB_GAP + CUT_GAP)) // 2
INFO_Y = VIDEO_Y + VIDEO_H + 10
STRIP_TOP = INFO_Y + 56


def thumb_x(i: int) -> int:
    """Left edge of thumbnail *i* of the strip."""
    x = STRIP_LEFT + i * (THUMB_W + THUMB_GAP)
    return x + (CUT_GAP - THUMB_GAP if i > STRIP_CURRENT else 0)


CUT_BAR_X = thumb_x(STRIP_CURRENT) + THUMB_W + (CUT_GAP - CUT_BAR_W) // 2

TIMELINE_LEFT, TIMELINE_W = 30, 1860
TIMELINE_TOP, TIMELINE_H = STRIP_TOP + 140, 22
MAX_TIMELINE_CUTS = 30
# "Key mapping" button, bottom right
KEYS_BUTTON_X, KEYS_BUTTON_Y, KEYS_BUTTON_W, KEYS_BUTTON_H = 1640, 1022, 250, 48

# control ids
BACKGROUND = 100
VIDEO = 2
BIG_IMAGE = 300
TITLE_LABEL = 404
CUT_LIST = 50
BUTTON_PLAY = 60
BUTTON_CUT = 62
BUTTON_ABORT = 63
BUTTON_KEYS = 64          # "Key mapping" (opens script-tvcutter-keymapping.xml)
# invisible focus control "on the video": while it has the focus, left/right step and
# OK marks (key layout "remote"); up/down move the focus to the cut list / buttons.
# 1x1 px, so a mouse click on the video cannot hit it.
EDIT_FOCUS = 70
EDIT_FOCUS_FRAME = 71     # border around the video while EDIT_FOCUS has the focus
STRIP_CUT_BAR = 242       # red bar between the current and the next frame
THUMB_BASE = 201          # 201..211
THUMB_CUT_BASE = 221      # 221..231 red box = frame lies in a (complete) cut
THUMB_LABEL_BASE = 251    # 251..261
INFO_LABEL = 401
STATUS_LABEL = 402
CUT_LIST_LABEL = 403      # "Cut list" above the list
STATE_LABEL = 406         # invisible "frame N PAUSED|PLAYING" for devtools (JSON-RPC Control.GetLabel)
TIMELINE_BG = 500
TIMELINE_CUT_BASE = 501   # 501..530
TIMELINE_PENDING = 540
TIMELINE_POS = 541

# controls only shown while paused (exact frame view)
PAUSED_ONLY = [BIG_IMAGE, STRIP_CUT_BAR] + [THUMB_BASE + i for i in range(STRIP_COUNT)] \
    + [THUMB_LABEL_BASE + i for i in range(STRIP_COUNT)]

# "press a key" dialog (settings > Assign keys): script-tvcutter-keycapture.xml
CAPTURE_X, CAPTURE_Y, CAPTURE_W, CAPTURE_H = 410, 330, 1100, 420
CAPTURE_TITLE = 11        # "Press the key for:"
CAPTURE_ACTION = 12       # name of the action
CAPTURE_COUNTDOWN = 13    # seconds left
CAPTURE_MESSAGE = 14      # e.g. "arrows cannot be assigned"
CAPTURE_HINT = 15         # "Back: cancel"

# "Key mapping" dialog (button in the editor): script-tvcutter-keymapping.xml
MAPPING_X, MAPPING_Y, MAPPING_W, MAPPING_H = 210, 100, 1500, 880
MAPPING_HEADING = 20
MAPPING_LIST = 21         # actions: label = name, label2 = keys, property "info"
MAPPING_INFO = 22         # description of the focused row
MAPPING_CHANGE = 23       # "Change keys..." (the Assign keys list)
MAPPING_CLOSE = 24
MAPPING_ITEM_H = 72

# "Send logs to the developer" result (settings > Help): script-tvcutter-link.xml
LINK_X, LINK_Y, LINK_W, LINK_H = 360, 290, 1200, 500
LINK_HEADING = 31
LINK_IMAGE = 32           # QR code of the link
LINK_TEXT = 33            # "Give this link to the developer: ..."
LINK_OK = 34
