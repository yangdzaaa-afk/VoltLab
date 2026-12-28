"""Incremental offline acquisition. Only committed measurements are visible to analysis."""

import time
from copy import deepcopy

from voltlab.data import TraceName
from voltlab.workflow.sessions import Recorder, Recording, describe_items


class Stream(Recording):
    """Record every channel on a worker thread. Preview only the chosen channel."""

    def __init__(self, source, settings, *, channel=0, seconds=0, follow=False, folder=None):
        if type(channel) is not int or not 0 <= channel < len(source.items):
            raise ValueError("请选择有效的显示通道")
        if type(seconds) not in (float, int) or not 0 <= seconds <= 600:
            raise ValueError("请核对离线接收时长")
        if follow and (source.path is None or seconds):
            raise ValueError("跟随写入只适用于正在追加的 VLRX 文件")
        self.source = source
        self.channel = channel
        self.seconds = seconds
        self.follow = follow
        self.context = dict(channel=channel, method=source.method, origin=source.origin)
        self.message = ""
        self.waiting = ""
        meta = describe_items(source.items, planned=source.planned)
        super().__init__(source.items, dict(settings, capture=self.context), meta, folder)
        self.total = source.planned

    def change(self, settings, note=""):
        return super().change(dict(settings, capture=self.context), note)

    def snapshot(self):
        selected, info, _, _ = self.view()
        return selected, info

    def view(self):
        """One consistent revision for the display, all channels and their settings."""
        with self.lock:
            items, info = self._snapshot()
            current = self.items[self.channel][0]
            conditions = current.metadata
            count = self.counts[self.channel]
            # Multiple Y columns describe the same sample window.
            info.update(
                points=count,
                revision=self.saved_revision,
                capture=dict(
                    channel=self.channel,
                    channels=len(self.items),
                    method=self.source.method,
                    origin=self.source.origin,
                    waiting=self.waiting,
                    issue=self.message,
                    blocks=conditions.get("输入块数", 0),
                    overflows=conditions.get("溢出点数", 0),
                    follow=self.follow,
                ),
            )
            return items[self.channel : self.channel + 1], info, items, deepcopy(self.published)

    def _write(self, rec, capture, state):
        items = capture.traces(TraceName)
        meta = describe_items(items, planned=self.source.planned)
        counts = [capture.count] * len(items)
        self._commit(rec, counts, state, items=items, meta=meta)

    def _work(self):
        rec = None
        try:
            with self.source.open() as (fp, capture, previous):
                elapsed = 0
                last = time.monotonic()
                last_commit = last
                target = 0.0
                while True:
                    now = time.monotonic()
                    paused = self.paused.is_set()
                    if not paused:
                        elapsed += now - last
                    last = now
                    read = False
                    if self.stop.is_set():
                        capture.finish("已手动结束离线接收")
                    elif not paused and elapsed >= target:
                        try:
                            previous = self.source.verify(fp, previous)
                            read = capture.advance(fp, follow=self.follow)
                        except (OSError, ValueError) as exc:
                            capture.finish(str(exc))
                        received = capture.receiver.offset + len(capture.receiver.pending)
                        target = self.seconds * min(1.0, received / (capture.spec.size * self.total))
                    with self.lock:
                        self.waiting = capture.waiting
                        self.message = capture.issue
                        revisions = bool(self.pending)
                    done = capture.closed
                    ready = capture.count >= 2
                    changed = capture.count > self.counts[0]
                    due = changed and (rec is None or now - last_commit >= 0.075)
                    if ready and (done or due or revisions):
                        if rec is None:
                            rec = Recorder(self.path, self.meta, self.initial, "capture")
                        state = ("stopped" if capture.issue else "complete") if done else None
                        self._write(rec, capture, state)
                        last_commit = now
                    if done:
                        if not ready:
                            with self.lock:
                                self.state = "stopped"
                                self.accepting = False
                                self.message = (
                                    capture.issue or "输入结束"
                                ) + "，不足两个完整点，未生成记录"
                        break
                    if not read or elapsed < target:
                        self.stop.wait(0.045)
        except Exception as exc:
            with self.lock:
                self.error = str(exc) or type(exc).__name__
                self.state = "error"
                self.accepting = False
        finally:
            if rec is not None:
                rec.close()
