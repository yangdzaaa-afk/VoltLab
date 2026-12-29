"""Synthetic potential programs for VLRX. No device commands or serial transport."""

from math import ceil, exp, expm1, log10

import numpy as np

from voltlab.data.potential_program import parse

from .decoders.adc import Channel
from .decoders.charge_adc import Charge, SweepStep
from .decoders.pulse_adc import Pulse

TAU = 0.1


def _spec(plan, sensitivity):
    base = dict(
        method=plan.method,
        mode=1,
        length=plan.count,
        full_scale=2.5,
        adc_gain=1.0,
        adc_zero=0.0,
        interval=plan.rows[0].dt,
        overflow_at=2.4,
        positive="anodic",
        sensitivity=sensitivity,
    )
    if plan.method == "CA":
        return Channel(**base)
    if plan.method == "CC":
        return Charge(**base)
    if plan.method == "STEP":
        return Pulse(**base)
    # Mode 1 has identical signed current conversion for both SSF slots.
    # Integrate just the holds below, resetting the origin at each boundary.
    return SweepStep(**base, phase="sweep")


def resolve(spec, axis, origin):
    if origin != "synthetic" or set(axis) != {"stages"}:
        raise ValueError("分段试读仅接受明确标记的合成信号")
    plan = parse(spec.method, axis["stages"])
    if _spec(plan, spec.sensitivity) != spec:
        raise ValueError("分段时序与试读通道设置不一致")
    return plan


def resistance(plan, sensitivity):
    # R in parallel with a series R-C branch. At every instant the sum
    # of the two branch voltages across R is bounded by 3 * max(abs(E)).
    peak = max(abs(plan.initial), *(max(abs(s.mv), abs(s.to_mv or 0)) / 1000 for s in plan.rows))
    return float(10 ** ceil(log10(max(1.0, 3 * peak / (2 * sensitivity)))))


def _voltage(plan, resistor, sensitivity):
    """Exact linear ramp/step solution, equilibrated at the initial potential."""
    cap = plan.initial
    for s in plan.spans():
        initial = s.mv / 1000
        final = s.to_mv / 1000 if s.sweep else initial
        rate = (final - initial) / s.seconds
        drop = initial - cap
        drift = rate * TAU
        t = s.dt * np.arange(1, s.points + 1)
        # Series resistance sees (E - Vc). Resolve each point directly
        # without accumulating a time-discretization error.
        branch = drop * np.exp(-t / TAU) - drift * np.expm1(-t / TAU)
        yield (initial + rate * t + branch) / (resistor * sensitivity)
        cap = final - (drop * exp(-s.seconds / TAU) - drift * expm1(-s.seconds / TAU))


def trial(plan, description, sensitivity):
    from .framing import header, pack

    spec = _spec(plan, sensitivity)
    r = resistance(plan, sensitivity)
    raw = np.empty(plan.count, dtype="<u2")
    start = 0
    for signal in _voltage(plan, r, sensitivity):
        stop = start + len(signal)
        raw[start:stop] = np.rint(32768 * (1 + signal / spec.full_scale))
        start = stop
    payload = memoryview(raw).cast("B")
    stride = max(3, len(payload) // 100) | 1
    data = header(spec, dict(stages=description), "synthetic") + b"".join(
        pack(payload[i : i + stride]) for i in range(0, len(payload), stride)
    )
    return data, f"{plan.method} · 当前方案 · {len(plan.rows) * plan.cycles} 段"


def describe(capture, info, source, values):
    plan = capture.program
    spec = capture.spec
    count = len(values)
    source.update(plan.columns(count))
    info.update(
        {
            "分段时序": capture.axis["stages"],
            "初始电位 / V": plan.initial,
            "静置时间 / s": plan.quiet,
            "循环次数": plan.cycles,
            "设定采样时长 / s": plan.cycles * plan.period,
            "模拟电阻 / Ω": resistance(plan, spec.sensitivity),
            "模拟时间常数 / s": TAU,
            "模拟条件": "电阻与串联 RC 并联，两个电阻等值。电容初值为初始电位，静置段不记点。",
            "坐标来源": "按设定时序取完整间隔，首点位于第一个采样周期末",
        }
    )
    if plan.skipped > 1e-9:
        info["不足一个采样周期的总时长 / s"] = plan.skipped
        info["时序说明"] = "各段尾部不足一个采样周期的时间计入下一段起点，不补点、不积分"
    if plan.method == "CC":
        # This trial uses the current-integrating branch. The separate
        # calibration branch must never be reported as measured current.
        source["电流 / A"] = source["信号电压 / V"] * np.float32(spec.sensitivity)
    if plan.method == "SSF":
        del info["当前分段"], info["采样间隔 / s"]
        info["通道说明"] = "扫描和阶跃依次记录，阶跃电量逐段从零累计"
        q = np.zeros(count)
        begin = 0
        for span in plan.rows:
            if begin >= count:
                break
            stop = min(begin + span.points, count)
            if not span.sweep:
                q[begin:stop] = np.cumsum(values[begin:stop]) * span.dt
            begin = stop
        source["阶跃段内累积电量 / C"] = q
