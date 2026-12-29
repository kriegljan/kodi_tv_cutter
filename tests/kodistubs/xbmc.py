"""Minimal fake of Kodi's xbmc module for smoke tests (not a full emulation)."""

LOGDEBUG, LOGINFO, LOGWARNING, LOGERROR = 0, 1, 2, 3

LOG = []
BUILTINS = []
JSONRPC = []
COND = {}            # condition -> answer of getCondVisibility (set by tests)
BUILTIN_HOOK = []    # [callable(cmd)] run by executebuiltin (tests: InstallAddon installs)


class _PlayerState:
    playing_file = None
    time = 0.0
    paused = False
    total = 3600.0
    seeks = []


STATE = _PlayerState()


def log(msg, level=LOGDEBUG):
    LOG.append((level, msg))


def sleep(ms):
    pass


def getCondVisibility(cond):
    if cond in COND:                       # tests: System.HasAddon(...), System.Platform.*
        return COND[cond]
    if cond == "Player.Paused":
        return STATE.paused
    if cond == "System.HasModalDialog":
        return getattr(STATE, "modal", False)
    if cond.startswith("Window.IsVisible(yesnodialog) | Window.IsVisible(selectdialog)"):
        return getattr(STATE, "modal", False) and not getattr(STATE, "busy", False)
    if cond == "System.IdleShutdownInhibited":
        return getattr(STATE, "idle_inhibited", False)
    if cond == "Window.IsActive(fullscreenvideo)":
        return getattr(STATE, "fullscreen", False)
    return False


INFOLABELS = {"System.BuildVersion": "21.3 (stub)"}


def getInfoLabel(label):
    return INFOLABELS.get(label, "")


def executebuiltin(cmd, wait=False):
    BUILTINS.append(cmd)
    for hook in BUILTIN_HOOK:
        hook(cmd)


def executeJSONRPC(cmd):
    JSONRPC.append(cmd)
    return '{"result": "OK"}'


class Player:
    def isPlayingVideo(self):
        return STATE.playing_file is not None and not getattr(STATE, "audio", False)

    def isPlaying(self):
        return STATE.playing_file is not None

    def isPlayingAudio(self):
        return STATE.playing_file is not None and getattr(STATE, "audio", False)

    def getPlayingFile(self):
        return STATE.playing_file

    def getTime(self):
        return STATE.reported_time if getattr(STATE, "reported_time", None) is not None else STATE.time

    def getTotalTime(self):
        return STATE.total

    def seekTime(self, t):
        STATE.time = t
        STATE.seeks.append(t)

    def pause(self):
        STATE.paused = not STATE.paused

    def stop(self):
        STATE.playing_file = None
        STATE.paused = False

    def play(self, item=None, listitem=None, windowed=False):
        if isinstance(item, PlayList):
            STATE.playlist = item
            item = item.items[0][0]
        STATE.audio = False
        STATE.playing_file = item
        STATE.paused = False
        STATE.windowed = windowed
        STATE.plays = getattr(STATE, "plays", 0) + 1


PLAYLIST_MUSIC, PLAYLIST_VIDEO = 0, 1


class PlayList:
    def __init__(self, playlist_id):
        self.id = playlist_id
        self.items = []

    def clear(self):
        self.items = []

    def add(self, url, listitem=None, index=-1):
        self.items.append((url, listitem))

    def size(self):
        return len(self.items)


class Monitor:
    def abortRequested(self):
        return False

    def waitForAbort(self, timeout=0):
        return True  # tests: background loops exit immediately
