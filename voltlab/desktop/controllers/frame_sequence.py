"""Rehearse a frozen, bounded acquisition sequence with an in-memory ADC endpoint."""

from copy import deepcopy
from time import monotonic, sleep

from voltlab.acquisition import dummy
from voltlab.desktop.controllers import planned_capture
from voltlab.workflow import sequence_plan
from voltlab.workflow.instrument import InstrumentStream

MODE = "memory-usb"


def frozen(row):
    if not isinstance(row, dict) or row.get("tech") not in ("it", "cv", "lsv"):
        raise ValueError("采集帧序列只支持内阻 i–t、CV、LSV，不切换接线或替代方法")
    x = sequence_plan.freeze(row, planned_capture.resolve)
    p = x["program"]
    if set(p) != {"internal", "points", "interval"} or p["internal"]["method"] not in (
        "i-t",
        "CV",
        "LSV",
    ):
        raise ValueError("程序不在已验证的合成帧驱动范围内")
    x["scope"] = "internal-resistor-only"  # Same wiring contract as the single-plan entry
    return x


def prepare(group, i, total, row, opts):
    f = frozen(row)
    p = f["program"]
    method = p["internal"]["method"]
    batch = dict(
        key=group["key"], title=group["title"], trial=True, step=i + 1, total=total, transport=MODE
    )
    settings = dict(
        mode="raw",
        basis="raw",
        shift="",
        area="",
        currentSign="record",
        limit=100,
        paper=deepcopy(opts.get("paper") or {}),
        sample=row["name"],
        batch=batch,
        conditionsFrom=deepcopy(row),
        plannedDeviceCheck=deepcopy(f),
    )
    return dict(
        sample=row["name"],
        plan=deepcopy(row),
        frozen=f,
        source="合成 USB 帧 · " + method,
        type=method,
        kind="t" if method == "i-t" else "E",
        count=p["points"],
        lengths=[p["points"]],
        channels=1,
        labels=["模拟输入"],
        choices=["raw"],
        digest="",
        settings=settings,
        warnings=[],
        state="pending",
        file="",
        check=None,
    )


def memory_driver(seconds):
    def emit(port, *, confirmed, internal, interval, points, trace, ready, received, cancel):
        if port != MODE or confirmed is not True:
            raise ValueError("内存驱动不接受真实端口")
        spec = dummy.resolve(internal, interval, points).channel(dict(zero=0.0, gain=1.0))
        trace["firmware"] = {"version": "synthetic/memory-1"}
        ready(spec)
        start = monotonic()
        try:
            for j in range(points):
                due = start + seconds * (j + 1) / points
                while not cancel() and (delay := due - monotonic()) > 0:
                    sleep(min(delay, 0.02))
                if cancel():
                    break
                # Deterministic packet fixture, not a measured signal or model of a sample.
                word = (32768 + j % 29 - 14) * spec.divider
                received(word.to_bytes(spec.size, "little"), monotonic() - start)
            trace["series"] = {"state": "cancelled" if cancel() else "complete"}
        finally:
            trace.update(closed=True, exit_sequence="sent")

    return emit


class FrameRun(InstrumentStream):
    record_source = "capture"

    def _items(self, state):
        result = super()._items(state)
        for name, _ in result:
            m = name.metadata
            for original, label in (("端口关闭", "模拟端已关闭"), ("退出序列", "模拟退出序列")):
                if original in m:
                    m[label] = m.pop(original)
            m.update(
                {
                    "格式": "VoltLab USB 合成原码",
                    "来源": "内存采集帧；未连接设备或样品",
                    "端口": MODE,
                    "连接位置": "仅本机内存",
                    "试读方案": self.editor_plan,
                    "合成采集帧": True,
                    "接收时钟": "模拟驱动回放时的单调时钟，不是仪器采样时钟",
                }
            )
        return result

    def _save(self, description, state=None):
        if state == "stopped" and self.message:
            # A transport error is not a confirmed operator stop. Commit the raw
            # prefix but retain the VLT's original incomplete state.
            super()._save(description)
            with self.lock:
                self.accepting = False
                self.state = "incomplete"
            return
        super()._save(description, state)

    def _failed_start(self):
        self.diagnostic = {"source": MODE, "message": "模拟端未产生有效记录；未打开真实端口"}

    def __init__(self, step, seconds):
        self.editor_plan = deepcopy(step["plan"])
        f = frozen(self.editor_plan)
        if f != step["frozen"] or step["settings"]["plannedDeviceCheck"] != f:
            raise ValueError("序列计划或编译结果已变化；本项未运行")
        if type(seconds) not in (int, float) or not 0 <= seconds <= 30:
            raise ValueError("显示时长仅限 0–30 秒")
        p = f["program"]
        super().__init__(
            port=MODE,
            confirmed=True,
            interval=p["interval"],
            points=p["points"],
            internal=p["internal"],
            settings=deepcopy(step["settings"]),
            driver=memory_driver(seconds),
        )
        self.waiting = "准备合成 USB 帧；不开设备端口"
