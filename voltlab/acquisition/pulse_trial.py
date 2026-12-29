"""Offline pulse trials on a parallel load with one series RC branch.

All voltages are in the original reference scale. Each phase is linear or
open circuit. The capacitor voltage is continuous across phases and cycles.
"""

from itertools import accumulate
from math import exp, expm1

import numpy as np

from .checks.integrated import EDGE, EPS, TICK
from .decoders import pulse_clock as clock
from .decoders.adc import single
from .decoders.pulse_adc import Pulse
from .framing import coordinates
from .synthetic import count, records

METHODS = ("dpa", "ddpa", "tpa", "ipad")
R = 10000.0
TAU = 0.5


def _phases(k, f):
    if k == "ipad":
        voltages = ("ei", "peak", "ret", "stay", "ox", "red")
        times = ("t1", "forward", "backward", "stayT", "oxT", "redT")
        opened = ()
    elif k == "tpa":
        voltages = ("e1", "e2", "e3")
        times = ("t1", "t2", "t3")
        opened = (0,) if f["open1"] == "on" else ()
    else:
        n = 6 if k == "ddpa" else 3
        voltages = ("clean", "e1", "e2", "clean2", "e3", "e4")[:n]
        times = ("cleanT", "t1", "t2", "cleanT2", "t3", "t4")[:n]
        opened = tuple(i for i in (0, 3) if f.get("open" + str(1 + i // 3)) == "on")
    return [f[v] for v in voltages], [f[t] for t in times], opened


def _program(k, f, n):
    volts, times, opened = _phases(k, f)
    base = dict(
        method=k.upper(),
        length=n,
        full_scale=10.0,
        adc_zero=0.0,
        adc_gain=1.0,
        overflow_at=9.8,
        interval=clock.period(times),
        positive="anodic",
        sensitivity=f["sens"],
    )
    if k == "ipad":
        ticks = 2 * int(EDGE / TICK + EPS) + sum(int(single(single(t) / TICK) + EPS) for t in times[1:3])
        info = "分别核对采样窗积分和按全部六段时长折算的电量。"
        if ticks > 65535:
            info += "积分计数超过原厂 16 位。本次只合成平均值，按 65535 计数编码。"
        spec = Pulse(**base, mode=4, divider=min(65535, ticks))
        axis = {}
    else:
        spec = Pulse(**base, mode=0, divisors=clock.divisors(k.upper(), times))
        axis = {"durations": times}
        if k == "tpa" and f["incr"]:
            axis["third"] = [f["e3"], f["ef"], f["incr"] / 1000]
            volts[2] = np.fromiter(coordinates(spec, axis), float, count=n)
            info = "以第三脉冲步进后的参比电位作横轴，按整步止于设定范围内，另存周期时间。"
        elif k == "tpa":
            info = "仅记录第三脉冲电流，前两个脉冲用于调节初态。"
        else:
            info = (
                "分别读出四次脉冲，另存两对差值。" if k == "ddpa" else "分别读出两次脉冲和前减后的差值。"
            )
        info += "按脉冲末三分之一取平均。"
    return spec, axis, times, volts, opened, info


def _phase(a, b, t, prefix, span, cap, extrema=None):
    """Final capacitor voltage and exact mean of (E + E - Vc) over one window."""
    slope = (b - a) / t
    drift = slope * TAU
    transient = a - cap - drift
    end = b - (drift + transient * exp(-t / TAU))
    if not span:
        return end, None
    average = (
        a
        + slope * (prefix + span / 2)
        + drift
        + transient * exp(-prefix / TAU) * (-expm1(-span / TAU)) / (span / TAU)
    )
    if extrema is not None:

        def instantaneous(s):
            return a + slope * s + drift + transient * np.exp(-s / TAU)

        stop = prefix + span
        extrema.extend([instantaneous(prefix), instantaneous(stop)])
        # dI/dt changes sign at most once on a linear ramp. For an
        # invalid root use the endpoint already included in the range.
        if slope:
            valid = (transient * drift > 0) & (np.abs(transient) >= abs(drift))
            ratio = np.divide(drift, transient, out=np.ones_like(transient), where=valid)
            root = np.clip(-TAU * np.log(ratio), prefix, stop)
            extrema.append(instantaneous(root))
    return end, average


def _loop(k, times, volts, opened, cap, extrema=None):
    samples = []
    for j, (t, v) in enumerate(zip(times, volts, strict=True)):
        if not t:
            continue
        if j in opened:
            # At open circuit the capacitor can discharge through both equal resistors.
            cap = cap * exp(-t / (2 * TAU))
            continue
        a = volts[j - 1] if k == "ipad" and j in (1, 2) else v
        if k == "ipad":
            width = (0.01, t, t, 0.01, 0, 0)[j]
            offset = 0 if j == 3 else t - width
        else:
            width = t / 3 if j in clock.MEASURED[k.upper()] else 0
            offset = t - width
        cap, avg = _phase(a, v, t, offset, width, cap, extrema)
        if width:
            samples.append((avg, width))
    return cap, samples


def _inputs(k, times, volts, opened, start, n):
    # One entire cycle maps Vc to gain*Vc + c[j]. Even when the
    # third pulse changes, only the additive term depends on the cycle.
    effective = sum(t * (0.5 if j in opened else 1.0) for j, t in enumerate(times))
    gain = exp(-effective / TAU)
    offset, _ = _loop(k, times, volts, opened, np.zeros(n))
    initial = np.fromiter(
        accumulate(offset[:-1], lambda old, c: gain * old + c, initial=start), float, count=n
    )
    extrema = [] if k == "ipad" else None
    _, pairs = _loop(k, times, volts, opened, initial, extrema)
    if k == "ipad":
        average = sum(v * dt for v, dt in pairs) / sum(dt for _, dt in pairs) / R
        return [np.max(extrema, axis=0) / R, np.min(extrema, axis=0) / R, average]
    return [v / R for v, _ in pairs]


def trial(k, f, n):
    if k not in METHODS or type(n) is not int or not 2 <= n <= 100000:
        raise ValueError("计时脉冲试读需要 2 至 100,000 周期，请调整重复次数或第三脉冲增量")
    spec, axis, times, volts, opened, info = _program(k, f, n)
    current = _inputs(k, times, volts, opened, f["ei"], n)
    signals = [i / spec.sensitivity for i in current]
    div = spec.divisors or (1, 1, spec.divider)
    columns = [count(v, spec.full_scale, d) for v, d in zip(signals, div, strict=True)]
    if k == "ipad":
        info += "两路辅助码记录积分窗内的模拟极值。"
    if any(np.any(abs(v) > spec.overflow_at) for v in signals):
        info += "有读数接近或超出量程，满量程处会削顶。"
    note = "模拟两个 10 kΩ 电阻和 50 µF 电容，静置时已平衡。" + info
    return records(spec, axis, [columns]), spec.method + " · 脉冲试读", note


def describe(spec, axis, design, source, info, a):
    f = design["fields"]
    n = a.shape[1]
    j = np.arange(n)
    quiet = float(f["qt"])
    info.update({"模拟电阻 / Ω": R, "模拟时间常数 / s": TAU, "静置时间 / s": quiet})
    if spec.method == "IPAD":
        times = [float(f[k]) for k in ("t1", "forward", "backward", "stayT", "oxT", "redT")]
        window = 0.02 + times[1] + times[2]
        info["积分窗 / ms"] = 1000 * window
        info["各段时长 / ms"] = [t * 1000 for t in times]
        info["电量说明"] = "采样窗积分不含清洗阶段。接收累积电量按整个周期折算。"
        source["积分开始 / s"] = quiet + j * sum(times) + times[0] - 0.01
        source["积分结束 / s"] = source["积分开始 / s"] + window
        source["采样窗累积电量 / C"] = np.cumsum(a[1] * window)
    else:
        times = axis["durations"]
        for pulse, i in enumerate(clock.MEASURED[spec.method], 1):
            key = 3 if spec.method == "TPA" else pulse
            source[f"脉冲 {key} 结束 / s"] = quiet + j * sum(times) + sum(times[: i + 1])
        if spec.method == "DDPA":
            source["差值 1−2 / A"] = a[1] - a[2]
            source["差值 3−4 / A"] = a[3] - a[4]
        if "third" in axis:
            info["坐标来源"] = "按第三脉冲步长取范围内完整步，首点已前进一步"
            info["电位增量 / mV"] = float(f["incr"])
            info["周期 / s"] = info.pop("采样间隔 / s")
    source["名义周期末 / s"] = quiet + (j + 1) * sum(times)
