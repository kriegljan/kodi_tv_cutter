"""ffmpeg/ffprobe missing at start: Kodi is asked to install FFmpeg Tools (it only
asks if a repository has it), else a hint for the platform (kodiui/tools_setup.py)."""

import os
import sys
import tempfile
import unittest

import helpers  # noqa: F401  (sets sys.path)

STUBS = os.path.join(os.path.dirname(__file__), "kodistubs")
if STUBS not in sys.path:
    sys.path.insert(0, STUBS)

import xbmc  # noqa: E402  (stub)
import xbmcaddon  # noqa: E402  (stub)
import xbmcgui  # noqa: E402  (stub)
import xbmcvfs  # noqa: E402  (stub)

from kodiui import tools_setup as TS  # noqa: E402

INSTALL = "InstallAddon(tools.ffmpeg-tools)"


class ToolsSetup(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        saved = (os.environ.get("PATH", ""), xbmcvfs.SPECIAL_ROOT[0], TS.OS_RELEASE,
                 xbmcaddon.SETTINGS["ffmpeg_path"], xbmcaddon.SETTINGS["ffprobe_path"])

        def restore():
            (os.environ["PATH"], xbmcvfs.SPECIAL_ROOT[0], TS.OS_RELEASE,
             xbmcaddon.SETTINGS["ffmpeg_path"], xbmcaddon.SETTINGS["ffprobe_path"]) = saved
            xbmc.COND.clear()
            xbmc.BUILTIN_HOOK.clear()
        self.addCleanup(restore)
        os.environ["PATH"] = ""                      # no system ffmpeg
        xbmcvfs.SPECIAL_ROOT[0] = os.path.join(self.tmp.name, "kodi")
        xbmcaddon.SETTINGS.update(ffmpeg_path="", ffprobe_path="")
        self.os_release("NAME=Ubuntu\nID=ubuntu\n")
        xbmc.BUILTINS.clear()
        xbmcgui.NOTIFICATIONS.clear()

    def os_release(self, text):
        TS.OS_RELEASE = os.path.join(self.tmp.name, "os-release")
        with open(TS.OS_RELEASE, "w") as f:
            f.write(text)

    def fake_programs(self, folder):
        os.makedirs(folder, exist_ok=True)
        for name in ("ffmpeg", "ffprobe"):
            path = os.path.join(folder, name)
            with open(path, "w") as f:
                f.write("#!/bin/sh\n")
            os.chmod(path, 0o755)
        return folder

    def test_programs_found_nothing_asked(self):
        bin_dir = self.fake_programs(os.path.join(self.tmp.name, "bin"))
        xbmcaddon.SETTINGS.update(ffmpeg_path=os.path.join(bin_dir, "ffmpeg"),
                                  ffprobe_path=os.path.join(bin_dir, "ffprobe"))
        tools = TS.ensure_tools()
        self.assertEqual(tools["ffprobe"], os.path.join(bin_dir, "ffprobe"))
        self.assertNotIn(INSTALL, xbmc.BUILTINS)
        self.assertEqual(xbmcgui.NOTIFICATIONS, [])

    def test_libreelec_installs_ffmpeg_tools(self):
        """The user says Yes to Kodi's "Add-on required" question: the programs arrive
        in the FFmpeg Tools folder and TV Cutter carries on - no hint."""
        self.os_release('NAME="LibreELEC"\nVERSION="12.2.1"\n')
        tools_bin = os.path.join(self.tmp.name, "kodi", "home", "addons", "tools.ffmpeg-tools", "bin")
        xbmc.BUILTIN_HOOK.append(lambda cmd: cmd == INSTALL and self.fake_programs(tools_bin))
        tools = TS.ensure_tools()
        self.assertEqual(tools, {"ffmpeg": os.path.join(tools_bin, "ffmpeg"),
                                 "ffprobe": os.path.join(tools_bin, "ffprobe")})
        self.assertIn(INSTALL, xbmc.BUILTINS)
        self.assertEqual(xbmcgui.NOTIFICATIONS, [])

    def test_libreelec_declined_hint_names_the_repository(self):
        self.os_release('NAME="LibreELEC"\n')
        self.assertIsNone(TS.ensure_tools())
        self.assertIn(INSTALL, xbmc.BUILTINS)
        self.assertIn("install the add-on", xbmcgui.NOTIFICATIONS[-1])
        self.assertIn("Install from repository > LibreELEC Add-ons > Program add-ons", xbmcgui.NOTIFICATIONS[-1])

    def test_coreelec(self):
        self.os_release('NAME="CoreELEC"\n')
        self.assertIsNone(TS.ensure_tools())
        self.assertIn("CoreELEC Add-ons", xbmcgui.NOTIFICATIONS[-1])

    def test_ffmpeg_tools_installed_but_broken_not_offered_again(self):
        self.os_release('NAME="LibreELEC"\n')
        xbmc.COND["System.HasAddon(tools.ffmpeg-tools)"] = True
        self.assertIsNone(TS.ensure_tools())
        self.assertNotIn(INSTALL, xbmc.BUILTINS)
        self.assertIn("FFmpeg Tools", xbmcgui.NOTIFICATIONS[-1])

    def test_desktop_linux_hint(self):
        self.assertIsNone(TS.ensure_tools())        # InstallAddon tried: no repository has it
        self.assertIn(INSTALL, xbmc.BUILTINS)
        self.assertIn("sudo apt install ffmpeg", xbmcgui.NOTIFICATIONS[-1])
        self.assertIn("Cutting > ffmpeg binary, ffprobe binary", xbmcgui.NOTIFICATIONS[-1])

    def test_windows_and_macos_hint(self):
        for platform in ("System.Platform.Windows", "System.Platform.OSX"):
            xbmc.COND.clear()
            xbmc.COND[platform] = True
            TS.OS_RELEASE = os.path.join(self.tmp.name, "missing")
            self.assertIsNone(TS.ensure_tools())
            self.assertIn("ffmpeg.org/download.html", xbmcgui.NOTIFICATIONS[-1], platform)

    def test_android_hint(self):
        xbmc.COND["System.Platform.Android"] = True
        xbmc.COND["System.Platform.Linux"] = True     # Kodi says Linux on Android too
        self.assertIsNone(TS.ensure_tools())
        self.assertIn("Android", xbmcgui.NOTIFICATIONS[-1])

    def test_elec_name(self):
        self.os_release('NAME="LibreELEC"\nID=libreelec\n')
        self.assertEqual(TS.elec_name(), "LibreELEC")
        self.assertEqual(TS.elec_name(os.path.join(self.tmp.name, "none")), "")


if __name__ == "__main__":
    unittest.main()
