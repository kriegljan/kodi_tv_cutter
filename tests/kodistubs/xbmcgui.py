NOTIFICATION_INFO, NOTIFICATION_WARNING, NOTIFICATION_ERROR = "info", "warning", "error"

NOTIFICATIONS = []
SELECT_ANSWERS = []  # queue of indices returned by Dialog.select
SELECT_CALLS = []    # (heading, items) of every Dialog.select
YESNO_ANSWER = [True]
YESNO_ANSWERS = []   # queue, overrides YESNO_ANSWER
INPUT_ANSWERS = []   # queue of strings returned by Dialog.input
YESNO_CALLS = []     # keyword arguments of every Dialog.yesno (labels, default button)
DLG_YESNO_NO_BTN, DLG_YESNO_YES_BTN, DLG_YESNO_CUSTOM_BTN = 10, 11, 12
PROGRESS = []        # (percent, message) of every DialogProgress.update
PROGRESS_CANCEL = []  # queue: DialogProgress.iscanceled() answers (then False)


class Dialog:
    def notification(self, heading, message, icon=NOTIFICATION_INFO, time=5000, sound=True):
        NOTIFICATIONS.append(message)

    def textviewer(self, heading, text, usemono=False):
        NOTIFICATIONS.append(heading + "\n" + text)

    def select(self, heading, items, *args, **kwargs):
        SELECT_CALLS.append((heading, items))
        return SELECT_ANSWERS.pop(0) if SELECT_ANSWERS else -1

    def yesno(self, heading, message, *args, **kwargs):
        NOTIFICATIONS.append(message)
        YESNO_CALLS.append(kwargs)
        return YESNO_ANSWERS.pop(0) if YESNO_ANSWERS else YESNO_ANSWER[0]

    def input(self, heading, defaultt="", type=0, option=0, autoclose=0):
        NOTIFICATIONS.append(heading)
        return INPUT_ANSWERS.pop(0) if INPUT_ANSWERS else ""

    def ok(self, heading, message):
        NOTIFICATIONS.append(message)
        return True


class DialogProgress:
    """Kodi's modal progress window with Cancel (cancel latches until close)."""

    def create(self, heading, message=""):
        self.canceled = False

    def update(self, percent=0, message=""):
        PROGRESS.append((percent, message))

    def iscanceled(self):
        if not self.canceled and PROGRESS_CANCEL:
            self.canceled = PROGRESS_CANCEL.pop(0)
        return self.canceled

    def close(self):
        pass


class DialogProgressBG:
    def create(self, heading, message=""):
        pass

    def update(self, percent=0, heading="", message=""):
        pass

    def close(self):
        pass


class ListItem:
    def __init__(self, label="", label2="", path=""):
        self.label, self.label2, self.path = label, label2, path
        self.props = {}

    def setProperty(self, key, value):
        self.props[key] = value

    def setArt(self, art):
        self.art = dict(art)


class Action:
    def __init__(self, action_id, code=0):
        self._id = action_id
        self._code = code

    def getId(self):
        return self._id

    def getButtonCode(self):
        return self._code


class Control:
    def __init__(self, cid):
        self.id = cid
        self.visible = True
        self.label = ""
        self.image = ""
        self.pos = (0, 0)
        self.width = 0

    def setVisible(self, v):
        self.visible = v

    def setLabel(self, text):
        self.label = text

    def getLabel(self):
        return self.label

    def setImage(self, path, useCache=True):
        self.image = path

    def setText(self, text):
        self.label = text

    def setPosition(self, x, y):
        self.pos = (x, y)

    def setWidth(self, w):
        self.width = w

    # list control
    def reset(self):
        self.items = []

    def addItems(self, items):
        self.items = getattr(self, "items", []) + list(items)

    def size(self):
        return len(getattr(self, "items", []))

    def getSelectedPosition(self):
        return getattr(self, "selected", -1)

    def selectItem(self, pos):
        self.selected = pos


class WindowXMLDialog:
    def __init__(self, xml_file, addon_path, skin="default", res="720p", *args, **kwargs):
        self.xml_file = xml_file
        self.controls = {}
        self.closed = False

    def getControl(self, cid):
        return self.controls.setdefault(cid, Control(cid))

    def doModal(self):
        self.onInit()

    def setFocusId(self, cid):
        self.focus = cid

    def getFocusId(self):
        if getattr(self, "focus", None) is None:
            raise RuntimeError("no control has the focus")
        return self.focus

    def show(self):
        self.onInit()

    def close(self):
        self.closed = True


class WindowXML(WindowXMLDialog):
    pass


_WINDOW_PROPS = {}


class Window:
    def __init__(self, wid=0):
        self.props = _WINDOW_PROPS.setdefault(wid, {})

    def setProperty(self, k, v):
        self.props[k] = v

    def getProperty(self, k):
        return self.props.get(k, "")

    def clearProperty(self, k):
        self.props.pop(k, None)
