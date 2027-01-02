"""Receive-only replay of a captured slot-13 payload. No device or run authority."""

from dataclasses import dataclass, replace
from hashlib import sha256
from types import SimpleNamespace

from voltlab.acquisition.decoders.adc import Channel, Point, Receiver, sweep
from voltlab.acquisition.samples import Samples
from voltlab.data import TraceName

from . import sample_route
from .native_program import adc
from .operating_plan import compile_operating_plan


@dataclass(frozen=True)
class Readback:
    raw: bytes
    potentials: tuple[float, ...]
    points: tuple[Point, ...]
    interval_s: float
    state: str
    remainder: bytes
    exit_frames_match: bool
    request: bytes
    spec: Channel
    bounds: tuple[float, float, float, bool]
    stop_tail: bytes = b""
    stop_sent: int | None = None
    quiet_ms: float | None = None

    def traces(self, *, synthetic=False):
        """Offline analysis curves for Session.save_analysis; never a device receipt."""
        if len(self.points) < 2:
            raise ValueError("不足两点，无法保存曲线，请保留原始字节")
        samples = Samples(self.spec)
        samples.append(self.points, self.raw, iter(self.potentials))
        start, low, high, up = self.bounds
        complete = self.state == "payload"
        issues = []
        if not complete:
            issues.append("主请求与实收字节数不一致，仅显示完整采样字")
        if self.stop_tail:
            issues.append("退出时另有字节，已单独保留")
        if not self.exit_frames_match:
            issues.append("退出帧缺失或不符，无法确认退出")
        capture = SimpleNamespace(
            title=f"{self.spec.method} · 缓存回读",
            receiver=SimpleNamespace(offset=2 * len(self.points), overflows=len(self.overloads)),
            axis=dict(start=start, low=low, high=high, up=up),
            origin="synthetic" if synthetic else "external",
            status="收齐预期字节" if complete else "异常截断",
            issue="。".join(issues),
            blocks=1,
            digest=sha256(self.raw),
            design=None,
            program=None,
        )
        items = samples.traces(capture, TraceName)
        for name, _ in items:
            name.metadata.update(
                {
                    "格式": "VoltLab 离线缓存回读 · 模式 1",
                    "扫描主请求": self.request.hex(),
                    "起始方向": "正向" if up else "负向",
                    "未换算尾码": self.remainder.hex(),
                    "退出队列原码": self.stop_tail.hex(),
                    "中止字节数": self.stop_sent,
                    "退出前静默 / ms": self.quiet_ms,
                    "退出帧核对": "匹配" if self.exit_frames_match else "缺失或不符",
                    "保护说明": "回读后检查 ADC 溢出，未执行实时过流保护",
                }
            )
        return items

    @property
    def overloads(self):
        """Retrospective ADC overloads only. No assertion of live protection."""
        return tuple(p.index for p in self.points if p.overflow)


def decode(row, coeff, request, raw, *, exit_frames=()):
    """Decode the original payload separately from the captured exit exchanges.

    request excludes the synchronization echo. exit_frames contains (tx, rx)
    pairs including that echo. Neither a payload nor matching exchanges
    establish line silence, cell state or permission for another measurement.
    """
    audit = compile_operating_plan(row)
    plan = audit["operationalPlan"]
    fields = plan["fields"]
    if plan["tech"] not in ("cv", "lsv") or fields.get("openCircuit") == "on":
        raise ValueError("缓存扫描回读需要已确定起止电位的 CV 或 LSV")
    native = adc(plan, ratio=coeff["ratio"])
    if native.timing.mode != 1 or native.timing.count != audit["nominalPoints"]:
        raise ValueError("扫描模式或点数与缓存回读不符")
    if request != native.request:
        raise ValueError("缓存扫描主请求与计划或标定不符")
    spec = sample_route.channel(native, audit, coeff)
    receiver = Receiver(spec)
    if not isinstance(raw, (bytes, bytearray, memoryview)):
        raise TypeError("缓存回读需要原始字节")
    raw = bytes(raw)
    points = tuple(receiver.feed(raw))
    bounds = sample_route.scan_bounds(fields)
    axis = sweep(spec, *bounds)
    echo = b"\x55\xaa"
    return Readback(
        raw,
        tuple(next(axis) for _ in points),
        points,
        spec.interval,
        receiver.close(),
        bytes(receiver.pending),
        tuple(exit_frames) == tuple((echo + packet, echo) for packet, _ in native.finish),
        native.request,
        spec,
        bounds,
    )


def decode_link_trace(row, coeff, trace, payload):
    """Replay already recorded Link transactions. Never open a port or resume a run.

    payload contains the completed conversions, excluding the partial word and
    the post-stop queue, which the shared collector records separately.
    """
    steps = trace["steps"]
    launches = [i for i, step in enumerate(steps) if step["slot"] == 13]
    if len(launches) != 1 or steps[launches[0]].get("complete") is not True:
        raise ValueError("需要单次完整的扫描主请求记录")
    start = launches[0]
    series, stop = trace["series"], trace["stop"]
    spec = series["spec"]
    if spec.get("method") != row["tech"].upper() or spec.get("mode") != 1:
        raise ValueError("缓存扫描与记录方法或模式不符")
    if len(payload) != 2 * series["received"]:
        raise ValueError("已收点数与缓存原码不符")
    partial = bytes.fromhex(series.get("partial_hex", ""))
    tail = bytes.fromhex(stop.get("tail_hex", ""))
    if (
        len(partial) != series.get("partial_bytes", 0)
        or len(partial) > 1
        or len(tail) != stop.get("trailing_bytes")
        or stop.get("partial_hex", "") != partial.hex()
        or stop.get("partial_bytes", 0) != len(partial)
    ):
        raise ValueError("中止时残字或尾码记录不符")
    frames = []
    for step in steps[start + 1 :]:
        if not (step.get("complete") is True and step.get("body_started") is True):
            frames = []
            break
        pairs = [(e.get("tx"), e.get("rx")) for e in step.get("echo", ())]
        if pairs != [("55", "55"), ("AA", "AA")]:
            frames = []
            break
        packet = bytes.fromhex(step["request_hex"])
        if step["slot"] != int.from_bytes(packet[:2], "little"):
            frames = []
            break
        frames.append((b"\x55\xaa" + packet, b"\x55\xaa"))
    result = decode(
        row, coeff, bytes.fromhex(steps[start]["request_hex"]), payload + partial, exit_frames=frames
    )
    return replace(result, stop_tail=tail, stop_sent=stop["sent"], quiet_ms=stop.get("quiet_ms"))
