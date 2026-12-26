"""Background service: executes cut jobs (background mode) at low priority so Kodi
stays responsive, and removes a stale editor keymap."""

import json
import os
import queue
import sys
import threading

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "resources", "lib"))

import xbmc  # noqa: E402
import xbmcgui  # noqa: E402

from kodiui.common import ADDON_ID, ADDON_NAME, MSG_CUT, log  # noqa: E402
from kodiui import cutjob  # noqa: E402
from tvcutter import fsutil  # noqa: E402


class Service(xbmc.Monitor):
    def __init__(self):
        super().__init__()
        self.jobs = queue.Queue()
        self.worker = threading.Thread(target=self._work, daemon=True)
        self.worker.start()

    def onNotification(self, sender, method, data):
        # NotifyAll from our script arrives as method "Other.<message>"
        if sender != ADDON_ID or not method.endswith(MSG_CUT):
            return
        try:
            self.jobs.put(json.loads(data))
        except ValueError:
            log(f"bad job payload: {fsutil.redact(repr(data))}", xbmc.LOGERROR)

    def _work(self):
        while not self.abortRequested():
            try:
                job = self.jobs.get(timeout=1)
            except queue.Empty:
                continue
            try:
                self._run_job(job)
            except Exception as e:      # keep the worker alive for the next job
                log(f"cut job broke: {fsutil.redact(str(e))}", xbmc.LOGERROR)

    def _run_job(self, job):
        """Background mode: Kodi's small progress bar in the corner (see cutjob.py)."""
        dialog = xbmcgui.DialogProgressBG()
        heading = f"{ADDON_NAME}: {cutjob.movie_name(job)}"
        dialog.create(heading, "")
        try:
            result = cutjob.run(job, lambda percent, text: dialog.update(percent, heading, text),
                                self.abortRequested)
        finally:
            dialog.close()
        if not self.abortRequested():
            cutjob.finish(job, result, in_foreground=False)


if __name__ == "__main__":
    from kodiui import keymap
    keymap.remove_if_stale(max_age=0)        # left over from a crash before the last restart
    service = Service()
    while not service.abortRequested():
        if service.waitForAbort(5):
            break
        if keymap.remove_if_stale():
            log("removed stale editor keymap (editor no longer running)", xbmc.LOGWARNING)
