"""Run one local fit without blocking the desktop or the playback recorder."""

from copy import deepcopy
import threading
import time


class FitJob:
    def __init__(self, fn, *args):
        self.start = time.monotonic()
        self.cancel = threading.Event()
        self.progress = {}
        self.result = None
        self.error = ""
        self.thread = threading.Thread(target=self.run, args=(fn, args), name="VoltLabFit", daemon=True)
        self.thread.start()

    def update(self, progress):
        self.progress = progress

    def run(self, fn, args):
        try:
            self.result = fn(*args, notify=self.update, cancel=self.cancel)
        except Exception as e:
            self.error = str(e) or type(e).__name__

    def status(self, stop=False):
        if stop:
            self.cancel.set()
        active = self.thread.is_alive()
        cancelled = self.cancel.is_set()
        return dict(
            active=active,
            cancelled=cancelled,
            elapsed=time.monotonic() - self.start,
            progress=deepcopy(self.progress),
            error=self.error if not active else "",
            result=None if active or cancelled else self.result,
        )
