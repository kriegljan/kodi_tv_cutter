import os
import tempfile

PROFILE_DIR = tempfile.mkdtemp(prefix="tvcutter-profile-")
SETTINGS = {"ffmpeg_path": "", "ffprobe_path": "", "tvh_enabled": False, "tvh_host": "localhost",
            "tvh_port": 9981, "tvh_user": "", "tvh_pass": "", "tvh_path_remote": "", "tvh_path_local": "",
            "local_folder": "", "detect_repeat": False, "start_with_cut": True,
            "block_jump_to_time": False, "output_folder": "", "output_subfolder": False,
            "tmdb_key": "", "tmdb_language": "de-DE", "repeat_search_seconds": 180, "nice_level": 15, "cut_mode": 0, "key_layout": 0,
            "frame_step_small": 1, "frame_step_medium": 5, "frame_step_large": 25,
            "second_step_small": 10, "second_step_medium": 30, "second_step_large": 120,
            "snap_marks": False, "snap_range": 2, "cut_skipping": False, "run_mode": 0, "ask_delete": True,
            "audio_decode_check": False}

_STRINGS = {}


def _load_strings():
    po = os.path.join(os.path.dirname(__file__), "..", "..", "script.tvcutter", "resources",
                      "language", "resource.language.en_gb", "strings.po")
    ctx = None
    with open(po, encoding="utf-8") as f:
        for line in f:
            if line.startswith('msgctxt "#'):
                ctx = int(line.split("#")[1].rstrip('"\n'))
            elif line.startswith("msgid ") and ctx is not None:
                _STRINGS[ctx] = line[len('msgid "'):].rstrip('"\n')
                ctx = None


_load_strings()


class Addon:
    def __init__(self, id=None):
        pass

    def getAddonInfo(self, key):
        return {"id": "script.tvcutter", "name": "TV Cutter", "profile": PROFILE_DIR, "version": "0.0.0-test",
                "path": os.path.join(os.path.dirname(__file__), "..", "..", "script.tvcutter")}[key]

    def getLocalizedString(self, sid):
        if sid not in _STRINGS:
            raise KeyError(f"string id {sid} missing in strings.po")
        return _STRINGS[sid]

    def getSettingBool(self, key):
        return bool(SETTINGS[key])

    def getSettingString(self, key):
        return str(SETTINGS[key])

    def getSettingInt(self, key):
        return int(SETTINGS[key])
