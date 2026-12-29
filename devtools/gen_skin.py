#!/usr/bin/env python3
"""Generate the editor skin XML and its textures. Layout constants are shared
with kodiui/editor_window.py via resources/lib/kodiui/layout.py."""

import struct
import sys
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "script.tvcutter" / "resources" / "lib"))
from kodiui import layout as L  # noqa: E402

SKIN = ROOT / "script.tvcutter" / "resources" / "skins" / "default"
OUT = SKIN / "1080i" / "script-tvcutter-editor.xml"
CAPTURE_OUT = SKIN / "1080i" / "script-tvcutter-keycapture.xml"
MAPPING_OUT = SKIN / "1080i" / "script-tvcutter-keymapping.xml"
LINK_OUT = SKIN / "1080i" / "script-tvcutter-link.xml"
KEPT_GREEN = "FF2E9E4A"     # timeline: parts that stay in the cut file
ACCENT = "FF12A0C7"


def png(path, w, h, pixel):
    """Write an RGBA PNG; pixel(x, y) -> (r, g, b, a)."""
    raw = b"".join(b"\x00" + b"".join(bytes(pixel(x, y)) for x in range(w)) for y in range(h))

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def textures():
    media = SKIN / "media"
    media.mkdir(parents=True, exist_ok=True)
    png(media / "white.png", 8, 8, lambda x, y: (255, 255, 255, 255))
    # 32x32 frame, 4 px border, transparent inside; used with border="4" (nine-slice)
    png(media / "frame.png", 32, 32,
        lambda x, y: (255, 255, 255, 255 if min(x, y, 31 - x, 31 - y) < 4 else 0))


def image(cid, x, y, w, h, color="FFFFFFFF", texture="white.png", aspect="stretch", border=0):
    b = f' border="{border}"' if border else ""
    return (f'\t\t<control type="image" id="{cid}">\n\t\t\t<left>{x}</left><top>{y}</top>'
            f'<width>{w}</width><height>{h}</height>\n\t\t\t<texture{b}>{texture}</texture>'
            f'<colordiffuse>{color}</colordiffuse><aspectratio>{aspect}</aspectratio>\n\t\t</control>\n')


def label(cid, x, y, w, h, font="font13", align="left", color="FFFFFFFF", text="", shadow="FF000000"):
    return (f'\t\t<control type="label" id="{cid}">\n\t\t\t<left>{x}</left><top>{y}</top>'
            f'<width>{w}</width><height>{h}</height>\n\t\t\t<font>{font}</font>'
            f'<align>{align}</align><aligny>center</aligny><textcolor>{color}</textcolor>'
            f'<shadowcolor>{shadow}</shadowcolor><label>{text}</label>\n\t\t</control>\n')


def button(cid, x, y, w, h, nav):
    nav_xml = "".join(f"<on{k}>{v}</on{k}>" for k, v in nav.items())
    return (f'\t\t<control type="button" id="{cid}">\n\t\t\t<left>{x}</left><top>{y}</top>'
            f'<width>{w}</width><height>{h}</height>\n'
            f'\t\t\t<label>-</label><font>font13</font><align>center</align><aligny>center</aligny>'
            f'<textcolor>FFDDDDDD</textcolor><focusedcolor>FFFFFFFF</focusedcolor>\n'
            f'\t\t\t<texturefocus colordiffuse="{ACCENT}">white.png</texturefocus>'
            f'<texturenofocus colordiffuse="FF303030">white.png</texturenofocus>\n'
            f'\t\t\t{nav_xml}\n\t\t</control>\n')


def edit_focus():
    """Invisible 1x1 button: holds the focus "on the video" (left/right = itself)."""
    return (f'\t\t<control type="button" id="{L.EDIT_FOCUS}">\n\t\t\t<left>{L.VIDEO_X}</left>'
            f'<top>{L.VIDEO_Y}</top><width>1</width><height>1</height>\n'
            f'\t\t\t<label></label><texturefocus></texturefocus><texturenofocus></texturenofocus>\n'
            f'\t\t\t<onleft>{L.EDIT_FOCUS}</onleft><onright>{L.EDIT_FOCUS}</onright>'
            f'<onup>{L.CUT_LIST}</onup><ondown>{L.BUTTON_PLAY}</ondown>\n\t\t</control>\n')


def edit_focus_frame():
    b = 6
    return (f'\t\t<control type="image" id="{L.EDIT_FOCUS_FRAME}">\n\t\t\t<left>{L.VIDEO_X - b}</left>'
            f'<top>{L.VIDEO_Y - b}</top><width>{L.VIDEO_W + 2 * b}</width><height>{L.VIDEO_H + 2 * b}</height>\n'
            f'\t\t\t<texture border="4" colordiffuse="{ACCENT}">frame.png</texture>'
            f'<visible>Control.HasFocus({L.EDIT_FOCUS})</visible>\n\t\t</control>\n')


def cut_list():
    w, h = L.PANEL_W, L.LIST_ITEM_H

    def layout(tag, focused):
        hi = (f'<control type="image"><left>0</left><top>2</top><width>{w}</width><height>{h - 4}</height>'
              f'<texture colordiffuse="{ACCENT}">white.png</texture>'
              f'<visible>Control.HasFocus({L.CUT_LIST})</visible></control>') if focused else ""
        return (f'\t\t\t<{tag} height="{h}" width="{w}">{hi}\n'
                f'\t\t\t\t<control type="label"><left>12</left><top>0</top><width>{w - 140}</width>'
                f'<height>{h}</height><font>font13</font><aligny>center</aligny>'
                f'<label>$INFO[ListItem.Label]</label></control>\n'
                f'\t\t\t\t<control type="label"><left>{w - 130}</left><top>0</top><width>118</width>'
                f'<height>{h}</height><font>font12</font><align>right</align><aligny>center</aligny>'
                f'<textcolor>FFBBBBBB</textcolor><label>$INFO[ListItem.Label2]</label></control>\n'
                f'\t\t\t</{tag}>\n')
    return (f'\t\t<control type="list" id="{L.CUT_LIST}">\n'
            f'\t\t\t<left>{L.PANEL_X}</left><top>{L.LIST_Y}</top><width>{w}</width><height>{L.LIST_H}</height>\n'
            f'\t\t\t<ondown>{L.BUTTON_PLAY}</ondown><onleft>{L.EDIT_FOCUS}</onleft><orientation>vertical</orientation>\n'
            + layout("itemlayout", False) + layout("focusedlayout", True) + '\t\t</control>\n')


def main():
    textures()
    x0, x1 = L.PANEL_X, L.PANEL_X + L.BUTTON_W + L.BUTTON_GAP
    y0, y1 = L.BUTTON_Y, L.BUTTON_Y + L.BUTTON_H + L.BUTTON_GAP
    parts = ['<?xml version="1.0" encoding="UTF-8"?>\n',
             "<!-- generated by devtools/gen_skin.py - do not edit by hand -->\n",
             f'<window>\n\t<defaultcontrol always="true">{L.BUTTON_PLAY}</defaultcontrol>\n\t<controls>\n']
    parts.append(image(L.BACKGROUND, 0, 0, 1920, 1080, color="FF000000"))
    parts.append(f'\t\t<control type="videowindow" id="{L.VIDEO}">\n\t\t\t<left>{L.VIDEO_X}</left>'
                 f'<top>{L.VIDEO_Y}</top><width>{L.VIDEO_W}</width><height>{L.VIDEO_H}</height>\n\t\t</control>\n')
    # paused: exact current frame over the video (Kodi's paused picture may be off)
    parts.append(image(L.BIG_IMAGE, L.VIDEO_X, L.VIDEO_Y, L.VIDEO_W, L.VIDEO_H, texture="", aspect="keep"))
    parts.append(edit_focus_frame())
    parts.append(edit_focus())
    # headings: recording title above the video, "Cut list" above the list
    parts.append(label(L.TITLE_LABEL, L.VIDEO_X, L.TITLE_Y, L.VIDEO_W, L.HEADING_H, font="font13",
                       color="FFFFD000"))
    parts.append(label(L.CUT_LIST_LABEL, L.PANEL_X, L.TITLE_Y, L.PANEL_W, L.HEADING_H, font="font13",
                       color="FFBBBBBB"))
    # right panel
    parts.append(image(0, L.PANEL_X, L.LIST_Y, L.PANEL_W, L.LIST_H, color="FF181818"))
    parts.append(cut_list())
    parts.append(button(L.BUTTON_PLAY, x0, y0, L.PANEL_W, L.BUTTON_H,
                        {"up": L.CUT_LIST, "down": L.BUTTON_CUT, "left": L.EDIT_FOCUS}))
    parts.append(button(L.BUTTON_CUT, x0, y1, L.BUTTON_W, L.BUTTON_H,
                        {"up": L.BUTTON_PLAY, "down": L.BUTTON_KEYS, "right": L.BUTTON_ABORT,
                         "left": L.EDIT_FOCUS}))
    parts.append(button(L.BUTTON_ABORT, x1, y1, L.BUTTON_W, L.BUTTON_H,
                        {"up": L.BUTTON_PLAY, "down": L.BUTTON_KEYS, "left": L.BUTTON_CUT,
                         "right": L.BUTTON_CUT}))
    parts.append(button(L.BUTTON_KEYS, L.KEYS_BUTTON_X, L.KEYS_BUTTON_Y, L.KEYS_BUTTON_W, L.KEYS_BUTTON_H,
                        {"up": L.BUTTON_ABORT, "left": L.EDIT_FOCUS}))
    # frame strip: red box = frame inside a complete cut; the red cut bar after the
    # current frame (= the big picture) is where a mark cuts
    for i in range(L.STRIP_COUNT):
        x = L.thumb_x(i)
        parts.append(image(L.THUMB_BASE + i, x, L.STRIP_TOP, L.THUMB_W, L.THUMB_H, texture="", aspect="keep"))
        parts.append(image(L.THUMB_CUT_BASE + i, x - 4, L.STRIP_TOP - 4, L.THUMB_W + 8, L.THUMB_H + 8,
                           color="FFE02020", texture="frame.png", border=4))
        parts.append(label(L.THUMB_LABEL_BASE + i, x, L.STRIP_TOP + L.THUMB_H + 6, L.THUMB_W, 26,
                           font="font10", align="center"))
    parts.append(image(L.STRIP_CUT_BAR, L.CUT_BAR_X, L.STRIP_TOP - L.CUT_BAR_OVER, L.CUT_BAR_W,
                       L.THUMB_H + 2 * L.CUT_BAR_OVER, color="FFFF1010"))
    # info, status
    parts.append(label(L.INFO_LABEL, L.STRIP_LEFT, L.INFO_Y, 760, 40, font="font13"))
    parts.append(label(L.STATUS_LABEL, 800, L.INFO_Y, 1090, 40, font="font12", align="right", color="FFFFD000"))
    # for devtools only (frame number + mode): fully transparent, also its shadow
    parts.append(label(L.STATE_LABEL, L.TIMELINE_LEFT, L.KEYS_BUTTON_Y, 400, 30, font="font10",
                       color="00000000", shadow="00000000"))
    # timeline: green = kept, red = cut out
    parts.append(image(L.TIMELINE_BG, L.TIMELINE_LEFT, L.TIMELINE_TOP, L.TIMELINE_W, L.TIMELINE_H, color=KEPT_GREEN))
    for i in range(L.MAX_TIMELINE_CUTS):
        parts.append(image(L.TIMELINE_CUT_BASE + i, L.TIMELINE_LEFT, L.TIMELINE_TOP, 1, L.TIMELINE_H,
                           color="FFD02020"))
    parts.append(image(L.TIMELINE_PENDING, L.TIMELINE_LEFT, L.TIMELINE_TOP - 6, 3, L.TIMELINE_H + 12,
                       color="FFFF8000"))
    parts.append(image(L.TIMELINE_POS, L.TIMELINE_LEFT, L.TIMELINE_TOP - 8, 4, L.TIMELINE_H + 16))
    parts.append("\t</controls>\n</window>\n")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text("".join(parts).replace('<control type="image" id="0">', '<control type="image">'),
                   encoding="utf-8")
    print(OUT)
    capture_dialog()
    mapping_dialog()
    link_dialog()


def capture_dialog():
    """"Press the key for: <action>" (settings > Assign keys). No focusable control:
    every key goes to the dialog's onAction."""
    x, y, w, h = L.CAPTURE_X, L.CAPTURE_Y, L.CAPTURE_W, L.CAPTURE_H
    pad = 40
    parts = ['<?xml version="1.0" encoding="UTF-8"?>\n',
             "<!-- generated by devtools/gen_skin.py - do not edit by hand -->\n",
             "<window>\n\t<controls>\n",
             image(0, 0, 0, 1920, 1080, color="C0000000"),
             image(0, x, y, w, h, color="FF202020"),
             image(0, x, y, w, 6, color=ACCENT),
             label(L.CAPTURE_TITLE, x + pad, y + 40, w - 2 * pad - 120, 40, font="font13", color="FFBBBBBB"),
             label(L.CAPTURE_COUNTDOWN, x + w - pad - 120, y + 40, 120, 60, font="font45", align="right",
                   color="FFFFD000"),
             label(L.CAPTURE_ACTION, x + pad, y + 110, w - 2 * pad, 70, font="font37"),
             label(L.CAPTURE_MESSAGE, x + pad, y + 220, w - 2 * pad, 40, font="font13", color="FFFF8060"),
             label(L.CAPTURE_HINT, x + pad, y + h - 80, w - 2 * pad, 40, font="font12", color="FFBBBBBB"),
             "\t</controls>\n</window>\n"]
    CAPTURE_OUT.write_text("".join(parts).replace('<control type="image" id="0">', '<control type="image">'),
                           encoding="utf-8")
    print(CAPTURE_OUT)


def mapping_dialog():
    """"Key mapping": actions with their keys, the description of the focused row next
    to the list, "Change keys..." (the Assign keys list) and "Close"."""
    x, y, w, h = L.MAPPING_X, L.MAPPING_Y, L.MAPPING_W, L.MAPPING_H
    pad, list_w, ih = 30, 900, L.MAPPING_ITEM_H
    list_h = (h - 120 - 30) // ih * ih
    info_x, info_w = x + pad + list_w + 30, w - 3 * pad - list_w
    btn_w, btn_y = (info_w - 20) // 2, y + h - 30 - 60

    def item(focused):
        hi = (f'<control type="image"><width>{list_w}</width><height>{ih - 4}</height>'
              f'<texture colordiffuse="{ACCENT}">white.png</texture>'
              f'<visible>Control.HasFocus({L.MAPPING_LIST})</visible></control>') if focused else ""
        return (f'<itemlayout height="{ih}" width="{list_w}">' if not focused else
                f'<focusedlayout height="{ih}" width="{list_w}">') + hi + \
            (f'<control type="label"><left>16</left><top>4</top><width>{list_w - 32}</width><height>36</height>'
             f'<font>font13</font><aligny>center</aligny><label>$INFO[ListItem.Label]</label></control>'
             f'<control type="label"><left>16</left><top>38</top><width>{list_w - 32}</width><height>28</height>'
             f'<font>font12</font><aligny>center</aligny><textcolor>FFBBBBBB</textcolor>'
             f'<label>$INFO[ListItem.Label2]</label></control>') + \
            ("</focusedlayout>" if focused else "</itemlayout>")

    parts = ['<?xml version="1.0" encoding="UTF-8"?>\n',
             "<!-- generated by devtools/gen_skin.py - do not edit by hand -->\n",
             f'<window>\n\t<defaultcontrol always="true">{L.MAPPING_LIST}</defaultcontrol>\n\t<controls>\n',
             image(0, 0, 0, 1920, 1080, color="C0000000"),
             image(0, x, y, w, h, color="FF202020"),
             image(0, x, y, w, 6, color=ACCENT),
             label(L.MAPPING_HEADING, x + pad, y + 24, w - 2 * pad, 50, font="font37"),
             image(0, x + pad, y + 90, list_w, list_h, color="FF181818"),
             f'\t\t<control type="list" id="{L.MAPPING_LIST}">\n\t\t\t<left>{x + pad}</left><top>{y + 90}</top>'
             f'<width>{list_w}</width><height>{list_h}</height>\n'
             f'\t\t\t<onright>{L.MAPPING_CHANGE}</onright><orientation>vertical</orientation>\n'
             f'\t\t\t{item(False)}\n\t\t\t{item(True)}\n\t\t</control>\n',
             f'\t\t<control type="textbox" id="{L.MAPPING_INFO}">\n\t\t\t<left>{info_x}</left><top>{y + 96}</top>'
             f'<width>{info_w}</width><height>{btn_y - y - 96 - 30}</height>\n\t\t\t<font>font13</font>'
             f'<textcolor>FFDDDDDD</textcolor>'
             f'<label>$INFO[Container({L.MAPPING_LIST}).ListItem.Property(info)]</label>\n\t\t</control>\n',
             button(L.MAPPING_CHANGE, info_x, btn_y, btn_w, 60,
                    {"left": L.MAPPING_LIST, "right": L.MAPPING_CLOSE, "up": L.MAPPING_LIST}),
             button(L.MAPPING_CLOSE, info_x + btn_w + 20, btn_y, btn_w, 60,
                    {"left": L.MAPPING_CHANGE, "up": L.MAPPING_LIST}),
             "\t</controls>\n</window>\n"]
    MAPPING_OUT.write_text("".join(parts).replace('<control type="image" id="0">', '<control type="image">'),
                           encoding="utf-8")
    print(MAPPING_OUT)


def link_dialog():
    """"Send logs to the developer": heading, QR code of the uploaded log, the link as
    text and "OK" (kodiui/send_logs.py LinkDialog)."""
    x, y, w, h = L.LINK_X, L.LINK_Y, L.LINK_W, L.LINK_H
    pad = 30
    qr = h - 90 - pad
    text_x = x + pad + qr + 40
    parts = ['<?xml version="1.0" encoding="UTF-8"?>\n',
             "<!-- generated by devtools/gen_skin.py - do not edit by hand -->\n",
             f'<window>\n\t<defaultcontrol always="true">{L.LINK_OK}</defaultcontrol>\n\t<controls>\n',
             image(0, 0, 0, 1920, 1080, color="C0000000"),
             image(0, x, y, w, h, color="FF202020"),
             image(0, x, y, w, 6, color=ACCENT),
             label(L.LINK_HEADING, x + pad, y + 24, w - 2 * pad, 50, font="font37"),
             image(0, x + pad, y + 90, qr, qr),                        # white quiet zone around the code
             image(L.LINK_IMAGE, x + pad + 10, y + 100, qr - 20, qr - 20, texture="", aspect="keep"),
             f'\t\t<control type="textbox" id="{L.LINK_TEXT}">\n\t\t\t<left>{text_x}</left><top>{y + 96}</top>'
             f'<width>{x + w - pad - text_x}</width><height>{h - 96 - pad - 60 - 20}</height>\n'
             f'\t\t\t<font>font13</font><textcolor>FFDDDDDD</textcolor>\n\t\t</control>\n',
             button(L.LINK_OK, x + w - pad - 240, y + h - pad - 60, 240, 60, {}),
             "\t</controls>\n</window>\n"]
    LINK_OUT.write_text("".join(parts).replace('<control type="image" id="0">', '<control type="image">'),
                        encoding="utf-8")
    print(LINK_OUT)


if __name__ == "__main__":
    main()
