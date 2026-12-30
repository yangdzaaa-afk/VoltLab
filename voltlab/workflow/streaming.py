"""Incremental offline acquisition. Only committed measurements are visible to analysis."""

import time
from copy import deepcopy
from math import ceil

from voltlab.data import TraceName, phases
from voltlab.workflow.incoming import attach_measurement, measurement
from voltlab.workflow.sessions import Recorder, Recording, describe_items


class Stream(Recording):
    """Record every channel on a worker thread. Preview only the chosen channel."""

    def __init__(
        self,
        source,
        settings,
        *,
        channel=0,
        seconds=0,
        follow=False,
        idle=0,
        folder=None,
        follow_phase=False,
    ):
        if type(channel) is not int or not 0 <= channel < len(source.items):
            raise ValueError("请选择有效的显示通道")
        if type(seconds) not in (float, int) or not 0 <= seconds <= 600:
            raise ValueError("请核对离线接收时长")
        if type(follow) is not bool or (follow and (source.path is None or seconds)):
            raise ValueError("跟随写入只适用于正在追加的 VLRX 文件")
        if type(idle) not in (int, float) or (idle != 0 and (not follow or not 0.1 <= idle <= 86400)):
            raise ValueError("跟随超时需为 0（手动结束）或 0.1 至 86400 秒")
        self.source = source
        self.seconds = seconds
        self.follow = follow
        self.idle = idle
        self.remaining = None
        self.tail = 0
        self.context = dict(channel=channel, method=source.method, origin=source.origin, idle=idle)
        self.message = ""
        self.waiting = ""
        self.phased = getattr(source, "phased", False)
        if (
            type(follow_phase) is not bool
            or follow_phase
            and (not self.phased or settings.get("mode", "raw") != "raw" or settings.get("recipe"))
        ):
            raise ValueError("跟随阶段只适用于未处理的分时试读曲线")
        if self.phased:
            self.context.update(phased=True, followPhase=follow_phase and len(source.items) > 1)
        self.measurement = measurement(source)
        items = attach_measurement(source.items, self.measurement)
        meta = describe_items(items, planned=source.lengths if self.phased else source.planned)
        super().__init__(items, dict(settings, capture=self.context), meta, folder, capture=True)
        self.total = source.planned

    @property
    def channel(self):
        # The preview, title and selected row share one draft context, applied
        # only to committed raw points. Changing the displayed channel does
        # not change those raw points or the last saved analysis revision.
        if self.phased:
            return phases.selected(self.items, self.settings["capture"])
        return self.settings["capture"]["channel"]

    def _received(self):
        return max(self.counts) if self.phased else super()._received()

    def can_switch(self, current, channel):
        if type(channel) is not int or not 0 <= channel < len(self.items):
            return False
        return (
            self.phased
            or self.items[current][1][0] == self.items[channel][1][0]
            or (
                self.source.method == "ECN"
                and len(self.items) == 2
                and {self.items[current][1][0], self.items[channel][1][0]} == {"t", "U"}
            )
        )

    def change(self, settings, note="", *, channel=None, persist=True):
        current = self.channel if self.phased else self.settings["capture"]["channel"]
        if self.phased:
            if note and channel is None and settings is self.settings:
                return super().change(settings, note, persist=persist)
            auto = self.settings["capture"]["followPhase"] if channel is None else channel == -1
            if auto and (settings.get("mode", "raw") != "raw" or settings.get("recipe")):
                if channel == -1:
                    raise ValueError("请先切回原始曲线并关闭处理步骤，再跟随阶段")
                auto = False
            if channel == -1:
                channel = current
            if channel is not None and (
                not self.can_switch(current, channel) or self.counts[channel] < 2
            ):
                raise ValueError("该通道尚未收到两个完整点")
        if channel is None:
            channel = current
        if not self.can_switch(current, channel):
            raise ValueError("请选择相同坐标类型的有效显示通道")
        if self.items[current][1][0] != self.items[channel][1][0] and (
            settings.get("mode", "raw") != "raw" or settings.get("recipe")
        ):
            raise ValueError("两路的量纲不同，请先切回原始曲线并取消处理步骤，再切换通道")
        if (
            settings.get("mode") == "netCharge"
            and self.source.method == "BE"
            and self.items[channel][0].metadata.get("电解阶段") == "预电解"
        ):
            raise ValueError("请先切回电流或累积电量，再查看预电解")
        context = dict(self.context, channel=channel)
        if self.phased:
            context["followPhase"] = auto
        return super().change(dict(settings, capture=context), note, persist=persist)

    def snapshot(self):
        selected, info, _, _ = self.view()
        return selected, info

    def view(self):
        """One consistent draft and all committed raw channels under the same lock."""
        with self.lock:
            items, info = self._snapshot()
            current = self.items[self.channel][0]
            conditions = current.metadata
            count = self.counts[self.channel]
            # Multiple Y columns describe the same sample window.
            info.update(
                points=count,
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
                    remaining=self.remaining,
                    pendingBytes=self.tail,
                    sampleBytes=self.source.sample_bytes,
                ),
            )
            options = deepcopy(self.settings)
            if self.phased:
                info["points"] = sum(self.counts)
                info["capture"].update(
                    phased=True,
                    counts=self.counts.copy(),
                    followPhase=options["capture"]["followPhase"],
                    requested=options["capture"]["channel"],
                    labels=[name.metadata["通道"] for name, _ in self.items],
                )
                if not items:
                    return [], info, [], options
                rows = phases.available(self.items, options)
                info["capture"]["shift"] = options.get("shift")
                index = options["capture"]["channel"]
                return [rows[index]], info, rows, options
            return items[self.channel : self.channel + 1], info, items, options

    def _write(self, rec, capture, state):
        items = attach_measurement(capture.traces(TraceName), self.measurement)
        meta = describe_items(items, planned=self.source.lengths if self.phased else self.source.planned)
        counts = capture.counts if self.phased else [capture.count] * len(items)
        self._commit(rec, counts, state, items=items, meta=meta)

    def _work(self):
        rec = None
        try:
            with self.source.open() as (fp, capture, previous):
                elapsed = 0
                last = time.monotonic()
                last_complete = 0.0
                was_paused = False
                last_commit = last
                target = 0.0
                while True:
                    now = time.monotonic()
                    paused = self.paused.is_set()
                    if not paused and not was_paused:
                        elapsed += now - last
                    was_paused = paused
                    last = now
                    read = False
                    before = capture.count
                    remaining = None
                    if self.stop.is_set():
                        capture.finish("已手动结束离线接收")
                    elif not paused and elapsed >= target:
                        try:
                            previous = self.source.verify(fp, previous)
                            read = capture.advance(fp, follow=self.follow)
                        except (OSError, ValueError) as exc:
                            capture.finish(str(exc))
                        received = capture.receiver.offset + len(capture.receiver.pending)
                        if self.phased:
                            target = self.seconds * capture.count / self.total
                        else:
                            target = self.seconds * min(1.0, received / (capture.spec.size * self.total))
                    if self.idle and not capture.closed:
                        # A stream of lone bytes must not keep a stalled point alive.
                        if capture.count > before:
                            last_complete = elapsed
                        remaining = max(0, ceil(last_complete + self.idle - elapsed))
                        if not remaining and not paused:
                            pending = len(capture.receiver.pending)
                            reason = f"连续 {self.idle:g} 秒没有完整新点，已停止跟随"
                            if pending:
                                reason += f"。下一点仅收到 {pending}/{capture.spec.size} 字节"
                            if capture.waiting:
                                reason += f"（{capture.waiting}）"
                            capture.finish(reason)
                    with self.lock:
                        self.remaining = None if capture.closed else remaining
                        self.tail = len(capture.receiver.pending)
                        self.waiting = capture.waiting
                        self.message = capture.issue
                        revisions = bool(self.pending)
                    done = capture.closed
                    ready = (max(capture.counts) if self.phased else capture.count) >= 2
                    changed = capture.count > (sum(self.counts) if self.phased else self.counts[0])
                    due = changed and (rec is None or now - last_commit >= 0.075)
                    if ready and (done or due or revisions):
                        if rec is None:
                            rec = Recorder(
                                self.path,
                                self.meta,
                                self.initial,
                                "capture",
                                temporary_id=self.temporary_id,
                            )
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
