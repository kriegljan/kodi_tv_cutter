"""Translations: every language file has every string, with the same placeholders,
and the German texts work where the add-on puts them together."""

import os
import re
import sys
import unittest
import xml.etree.ElementTree as ET

import helpers

STUBS = os.path.join(os.path.dirname(__file__), "kodistubs")
if STUBS not in sys.path:
    sys.path.insert(0, STUBS)

import xbmcaddon  # noqa: E402  (stub)

from tvcutter.keys import Key, KeyBindings  # noqa: E402
from kodiui import keys_dialog as KD  # noqa: E402

LANG_DIR = helpers.ROOT / "script.tvcutter" / "resources" / "language"


def read_po(path):
    """{id: (msgid, msgstr)} with escapes resolved."""
    text = path.read_text(encoding="utf-8")
    entries = re.findall(r'msgctxt "#(\d+)"\nmsgid "((?:[^"\\]|\\.)*)"\nmsgstr "((?:[^"\\]|\\.)*)"', text)
    unescape = lambda s: s.replace('\\"', '"').replace("\\n", "\n")  # noqa: E731
    return {int(i): (unescape(a), unescape(b)) for i, a, b in entries}


EN = read_po(LANG_DIR / "resource.language.en_gb" / "strings.po")
LANGUAGES = sorted(d.name for d in LANG_DIR.iterdir() if d.name != "resource.language.en_gb")


class LanguageFilesTest(unittest.TestCase):
    def test_german_exists(self):
        self.assertIn("resource.language.de_de", LANGUAGES)   # Kodi: lower-case folder names

    def test_every_string_translated_with_the_same_placeholders(self):
        for lang in LANGUAGES:
            po = read_po(LANG_DIR / lang / "strings.po")
            self.assertEqual(set(po), set(EN), f"{lang}: ids differ from en_gb - translate the new strings")
            for sid, (msgid, msgstr) in po.items():
                self.assertEqual(msgid, EN[sid][0], f"{lang} #{sid}: msgid not the current English text")
                self.assertTrue(msgstr, f"{lang} #{sid}: empty translation")
                self.assertEqual(msgid.count("{}"), msgstr.count("{}"), f"{lang} #{sid}: placeholders")
                self.assertEqual(msgid.count("\n"), msgstr.count("\n"), f"{lang} #{sid}: line breaks")

    def test_tmdb_help_names_the_real_menu_entries(self):
        """The TMDB help (#32266) and the wrong-key message (#32089) lead to the key by
        the setting's real labels; the help names the naming dialog's TMDB entry."""
        for lang in ["resource.language.en_gb"] + LANGUAGES:
            po = read_po(LANG_DIR / lang / "strings.po")
            text = lambda sid: po[sid][1] or po[sid][0]  # noqa: E731  (en_gb: msgstr empty)
            path = f"{text(32150)} > {text(32154).split(' (')[0]}"          # Output > Your TMDB API key
            self.assertIn(path, text(32266), lang)
            self.assertIn(path, text(32089), lang)
            self.assertIn(text(32080), text(32265), lang)                   # "Search The Movie Database..."
            self.assertIn(text(32080), text(32266), lang)

    def test_ffmpeg_hints_name_the_real_settings(self):
        """The hints for desktops (#32008 Linux, #32009 Windows/macOS) lead to the path
        settings by their real labels: Cutting > ffmpeg binary, ffprobe binary."""
        for lang in ["resource.language.en_gb"] + LANGUAGES:
            po = read_po(LANG_DIR / lang / "strings.po")
            text = lambda sid: po[sid][1] or po[sid][0]  # noqa: E731
            path = f"{text(32130)} > {text(32034).split(' (')[0]}, {text(32035).split(' (')[0]}"
            for sid in (32008, 32009):
                self.assertIn(path, text(sid), f"{lang} #{sid}")

    def test_header_names_the_language(self):
        text = (LANG_DIR / "resource.language.de_de" / "strings.po").read_text(encoding="utf-8")
        self.assertIn('"Language: de_DE\\n"', text)

    def test_addon_xml_has_german_texts(self):
        meta = ET.parse(helpers.ROOT / "script.tvcutter" / "addon.xml").getroot() \
            .find("extension[@point='xbmc.addon.metadata']")
        for tag in ("summary", "description", "disclaimer"):
            self.assertIn("de_DE", [e.get("lang") for e in meta.findall(tag)], tag)


class GermanUiTest(unittest.TestCase):
    """The add-on's own texts in German (Kodi would load them for a German interface)."""

    def setUp(self):
        self.saved = dict(xbmcaddon._STRINGS)
        de = read_po(LANG_DIR / "resource.language.de_de" / "strings.po")
        xbmcaddon._STRINGS.update({sid: msgstr for sid, (_, msgstr) in de.items()})

    def tearDown(self):
        xbmcaddon._STRINGS.clear()
        xbmcaddon._STRINGS.update(self.saved)

    def test_key_names(self):
        names = KD.devices()
        self.assertEqual(Key("remote", "red").label(names), "Rot (Fernbedienung)")
        self.assertEqual(Key("keyboard", "p", ("ctrl", "shift")).label(names), "Strg+Umschalt+P (Tastatur)")
        self.assertEqual(Key("remote", "skipplus").short_label(names), "Sprung vor")
        self.assertEqual(Key(code=61595).label(names), "Tastencode 61595")
        self.assertEqual(Key("remote", "play", ("longpress",)).short_label(names), "Wiedergabe (lang gedrückt)")

    def test_key_mapping_rows(self):
        rows = {name: (keys, info) for name, keys, info in KD.mapping_rows(KeyBindings({"undo": Key("remote", "red")}),
                                                                          True)}
        self.assertEqual(rows["Marke setzen"][0], "OK, 5")
        self.assertEqual(rows["Rückgängig"][0], "2  +  Rot")
        self.assertIn("Eigene Taste: Rot (Fernbedienung)", rows["Rückgängig"][1])
        self.assertEqual(rows["Kleiner Schritt zurück (10 s, pausiert 1 Bild)"][0], "Links, 1")
        self.assertIn("Pausiert: geht 25 Bilder vor.", rows["Großer Schritt vor (120 s, pausiert 25 Bilder)"][1])
        self.assertEqual(rows["Wiedergabe / Pause"][0], "Wiedergabe, Pause, 8")
        self.assertEqual(rows["Editor verlassen"][0], "Stopp, Zurück")

    def test_every_german_text_formats(self):
        de = read_po(LANG_DIR / "resource.language.de_de" / "strings.po")
        for sid, (_, msgstr) in de.items():
            msgstr.format(*(["x"] * msgstr.count("{}")))      # no stray braces


if __name__ == "__main__":
    unittest.main()
