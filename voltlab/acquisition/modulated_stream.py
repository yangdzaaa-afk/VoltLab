"""Validated VLRX descriptions for modulated sweeps. No device access."""

import math

from voltlab.data.fourier import Sampling

from .checks.hydrodynamic import rotation
from .decoders.adc import single

BASE = {"start", "end", "frequency"}
FT = BASE | {"points", "segments", "amplitude"}
HM = BASE | {"increment", "rpm", "modulation", "cycles"}


def description(plan):
    names = FT if plan.method == "FTACV" else HM
    return {key: getattr(plan, key) for key in sorted(names)}


def clock(spec, axis):
    return Sampling(axis["points"], axis["frequency"], spec.length, axis["segments"])


def coordinates(spec, axis):
    ft = spec.method == "FTACV"
    if set(axis) != (FT if ft else HM) or any(
        type(v) not in (float, int) or not -10000 <= v <= 10000 for v in axis.values()
    ):
        raise ValueError("调制扫描记录的坐标字段无效")
    a, b, f = axis["start"], axis["end"], axis["frequency"]
    if max(abs(a), abs(b)) > 10 or not 0.01 - 1.0e-6 <= abs(a - b) <= 13.1 + 1.0e-6:
        raise ValueError("调制扫描记录的起止电位不符")
    if ft:
        grid = clock(spec, axis)
        amp = axis["amplitude"]
        if not 0.001 <= amp <= 0.5 or max(abs(a), abs(b)) + amp > 10 + 1.0e-6:
            raise ValueError("FTACV 交流幅值无效")
        if spec.divider != 1 or not math.isclose(spec.interval, 1 / (grid.points * f), rel_tol=1.0e-7):
            raise ValueError("FTACV 记录间隔和激励周期不符")
        return iter(grid.potential(a, b))
    inc, cycles = axis["increment"], axis["cycles"]
    if not 0.001 - 1.0e-9 <= abs(inc) <= 0.020000001 or (b - a) * inc <= 0 or not 1 <= f <= 5:
        raise ValueError("HMV 记录的增量、方向或频率不符")
    speeds = tuple(rotation(axis["rpm"], axis["modulation"]))
    if len(speeds) != 200 or type(cycles) is not int or not 1 <= cycles <= 10:
        raise ValueError("HMV 调制周期数无效")
    n = int(abs(single((b - a) / inc)) + 0.001)
    tick = single(1 / f / 200)
    divider = int((tick - single(0.00001)) / single(0.000002)) * 100 * cycles
    if (
        n != spec.length
        or not math.isclose(spec.interval, cycles / f, rel_tol=1.0e-7)
        or spec.divider != divider
    ):
        raise ValueError("HMV 记录点数、时序或累积除数不符")

    def positions():
        for i in range(1, n + 1):
            x = single(a + i * inc)
            if i == n:
                x = min(x, b) if inc > 0 else max(x, b)
            yield x

    return positions()


def describe(spec, axis):
    info = {
        "起始电位 / V": axis["start"],
        "终止电位 / V": axis["end"],
        "坐标来源": "采集索引重建",
        "灵敏度设定 / A V⁻¹": spec.sensitivity,
    }
    if spec.method == "FTACV":
        info.update(clock(spec, axis).metadata())
        info["交流幅值 / mV"] = float(f"{axis['amplitude'] * 1000:.7g}")
        info["电流方向"] = "采集负号 · FTACV"
    else:
        speeds = tuple(rotation(axis["rpm"], axis["modulation"]))
        info.update(
            {
                "最低目标转速 / rpm": min(speeds),
                "最高目标转速 / rpm": max(speeds),
                "中心转速 / rpm": axis["rpm"],
                "调制参数 / rpm": axis["modulation"],
                "调制频率 / Hz": axis["frequency"],
                "每步调制周期数": axis["cycles"],
                "电位间隔 / V": abs(axis["increment"]),
            }
        )
    return info
