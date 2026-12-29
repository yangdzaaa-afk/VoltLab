"""ECN current input only, with all electrode clips disconnected.

The CHI660E uses a zero-resistance ammeter here. This is neither the
internal 1 kΩ resistor nor an electrolyte measurement. Only the detached
current-only host branch is allowed: no excitation, voltage offset,
deposition, accessories, external connect instruction or custom packets.
"""

import json
import struct
from dataclasses import asdict, dataclass

from . import ocpt_run
from .calibration import converter_fields
from .checks import noise, offsets
from .checks.common import CHECK
from .chi660 import isolated
from .decoders.potential_adc import Potential

INTERVALS = (0.1, 0.125, 0.2, 0.25, 0.5)
DURATIONS = (10, 20, 30)
MAX_ABS_CURRENT = 1e-4


@dataclass(frozen=True)
class CurrentInput:
    interval: float
    count: int
    method = "ECN"
    mode = 5

    def __post_init__(self):
        if (
            type(self.interval) not in (float, int)
            or self.interval not in INTERVALS
            or type(self.count) is not int
            or self.count * self.interval not in DURATIONS
        ):
            raise ValueError("断夹 ECN 电流检查限 10、20 或 30 秒，请核对采样间隔和点数")

    def channel(self, coeff):
        return noise.build("I", self.interval, self.count, first=coeff).spec

    def verify(self, spec):
        if type(spec) is not Potential or spec != self.channel(coefficient(spec)):
            raise ValueError("ECN 电流输入的标定或采样条件不符")

    def sequence(self, coeff):
        # In the host, +0xF98 controls testing counter/reference contacts.
        # There is no counter electrode in this mode. The dedicated detached
        # input verifies all seven offsets instead, before entering ECN.
        p = noise.build("I", self.interval, self.count, first=coeff)
        setup = tuple((k, d) for k, d in p.setup if k != CHECK)
        slots = tuple(int.from_bytes(packet[:2], "little") for packet, _ in setup)
        if (
            slots != (6, 126, 0, 8, 9, 43, 145, 39, 74, 3, 4, 11, 57, 46, 32, 34, 35, 93, 91, 92, 6, 6, 8)
            or p.request[:2] != b"\x1e\0"
            or p.reference
            or p.baseline is not None
            or any(k[:2] in (b"\x02\0", b"\x32\0") for k, _ in p.finish)
        ):
            raise ValueError("ECN 断夹电流设置与已核对的路径不符")
        return setup, p.request, p.finish


def resolve(selected, internal, interval, points):
    if type(selected) is not bool or (selected and internal is not None):
        raise ValueError("ECN 电流输入与内置电阻测试不能同时使用")
    return CurrentInput(interval, points) if selected else None


def coefficient(spec):
    return dict(channel=1, span=10.0, zero=spec.adc_zero, gain=spec.adc_gain)


def assess(words, numbers, spec):
    if (
        type(words) is not list
        or len(words) != 18
        or any(type(n) is not int or not 0 <= n <= 0xFFFFFFFF for n in words)
    ):
        raise ValueError("缺少 ECN 的原始标定")
    data = struct.pack("<18I", *words)
    coeff = converter_fields(data[:4], data)["rows"][0]
    if coefficient(spec) != coeff:
        raise ValueError("ECN 标定与采样通道不一致")
    result = offsets.summarize(numbers, coeff)
    return dict(
        kind="ecn-current",
        words=words,
        offsets=numbers,
        passed=result["passed"],
        largest_mV=max(abs(v["offset_V"]) for v in result["readings"]) * 1000,
    )


def recheck(report, spec):
    try:
        result = assess(report["words"], report["offsets"], spec)
        if json.dumps(result, sort_keys=True) != json.dumps(report, sort_keys=True):
            raise ValueError
        return result
    except (KeyError, TypeError, ValueError, OverflowError, RecursionError):
        raise ValueError("ECN 零偏原码与复算结果不符") from None


def decode(spec, raw, index, charge):
    point = spec.sample(raw, index, charge)
    if point.overflow or abs(point.values[0]) >= MAX_ABS_CURRENT:
        raise ValueError("ECN 断夹电流超出检查范围")
    return point


def _run(link, plan, coeff, ready, received, cancel, load_gate):
    spec = plan.channel(coeff)
    setup, request, finish = plan.sequence(coeff)
    series = link.trace["series"] = dict(
        spec=asdict(spec), received=0, state="initializing", isolated=True
    )
    ready(spec)
    if cancel():
        series["state"] = "cancelled"
        return
    try:
        zero = offsets.execute(link, coeff, cancel=cancel)
    except InterruptedError:
        if not cancel():
            raise
        series["state"] = "cancelled"
        return
    if link.trace.get("exit_sequence") != "sent":
        raise IOError("零偏检查未完整退出")
    report = assess(link.calibration["words"], [v["raw"] for v in zero["readings"]], spec)
    link.trace["connection_check"] = report
    if not report["passed"]:
        raise IOError("ECN 零偏超限，未启动采集")
    if cancel() or (load_gate is not None and load_gate(report) is not True) or cancel():
        series["state"] = "cancelled"
        return

    charge = 0.0

    def accept(raw, elapsed):
        nonlocal charge
        sample = decode(spec, raw, series["received"] + 1, charge)
        charge = sample.charge
        received(raw, elapsed)

    launched = complete = False
    link.trace["exit_sequence"] = "pending"
    try:
        for packet, delay in setup:
            if cancel():
                break
            link.request(packet, wait_ms=delay)
        else:
            if not cancel():
                link.request(request, stream=True)
                launched = True
                series["state"] = "receiving"
                complete = ocpt_run._collect(link, spec, accept, cancel)
    except BaseException:
        series["state"] = "interrupted"
        raise
    finally:
        if link.aligned:
            try:
                if launched:
                    ocpt_run._stop(link)
                for packet, delay in finish:
                    link.request(packet, wait_ms=delay)
                link.trace["exit_sequence"] = "sent"
            except BaseException:
                series["state"] = "interrupted"
                raise
    if complete and link.trace["stop"]["excess_bytes"]:
        series["state"] = "review"
        raise IOError("ECN 已分离额外尾部字节，请核对原码")
    series["state"] = "complete" if complete else "cancelled"


def acquire(port, *, confirmed, interval, points, trace, ready, received, cancel, load_gate=None):
    plan = CurrentInput(interval, points)
    with isolated(port, confirmed=confirmed, trace=trace) as link:
        ratio, rows = link.read_calibration()
        link.trace["ratio"] = ratio
        if link.profile() != 0:
            raise ValueError("ECN 电流输入只核对过配置 0")
        _run(link, plan, rows[0], ready, received, cancel, load_gate)
