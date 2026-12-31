"""Fixed-range ACV and SHACV sweeps with independently selected load limits.

The sinusoid is generated here. Neither the UI nor the network can provide a
table, a device address, a phase increment, a gain or a control byte.
"""

import math
import struct
from dataclasses import dataclass

from ..decoders.adc import single
from ..decoders.scan_axis import intervals
from ..ocpt import Timing
from ..ocpt_run import _packet
from . import dac
from .common import RANGE, Internal, _finish, _setup

WAVE_COUNTS = {"ACV": 500, "SHACV": 1000}
AVERAGES = {25: 3, 50: 7, 100: 15}
WAVE_QUERY = _packet(67)
PROFILE = _packet(63)
ZERO = _packet(11, 32768)


@dataclass(frozen=True, kw_only=True)
class Scan(Internal):
    end_mv: int
    step_mv: int
    amplitude_mv: int

    def settings(self):
        return dict(
            method=self.method,
            start_mv=self.mv,
            end_mv=self.end_mv,
            step_mv=self.step_mv,
            amplitude_mv=self.amplitude_mv,
            frequency=self.frequency,
            period_ms=self.period_ms,
        )

    def metadata(self):
        return {
            "扫描范围 / mV": f"{self.mv} → {self.end_mv}",
            "电位增量 / mV": self.step_mv,
            "正弦幅度 / mV": self.amplitude_mv,
            "周期 / ms": self.period_ms,
            "频率 / Hz": self.frequency,
            "参与平均的交流周期数": self.timing.low,
            "计划末点 / V": coordinate(self, self.count),
        }


def alternating_check(method, width, frequency, up, *, ratio=1.0):
    if (
        type(method) is not str
        or method not in WAVE_COUNTS
        or type(width) is not int
        or width not in (10, 20)
        or type(frequency) is not int
        or frequency not in AVERAGES
        or type(up) is not bool
    ):
        raise ValueError("请核对内置电阻交流方法、电位范围、频率和方向")
    mv = -width if up else width
    return compile_plan(
        dict(
            method=method,
            start_mv=mv,
            end_mv=-mv,
            step_mv=2,
            amplitude_mv=5,
            frequency=frequency,
            period_ms=200,
        ),
        ratio=ratio,
    )


def compile_plan(settings, *, ratio=1.0):
    """One leg in the native 500/1000-sample, 10 mV sine range."""
    if (
        type(settings) is not dict
        or set(settings)
        != {"method", "start_mv", "end_mv", "step_mv", "amplitude_mv", "frequency", "period_ms"}
        or type(settings["method"]) is not str
        or settings["method"] not in WAVE_COUNTS
        or any(type(v) is not int for k, v in settings.items() if k != "method")
    ):
        raise ValueError("交流扫描需完整的整数 mV、Hz 和 ms 参数")
    method = settings["method"]
    mv, end, step = settings["start_mv"], settings["end_mv"], settings["step_mv"]
    amp, frequency, period = settings["amplitude_mv"], settings["frequency"], settings["period_ms"]
    if not 11 <= frequency <= 100 or not 1 <= amp <= 8:
        raise ValueError("当前交流波形分支核对 11–100 Hz、1–8 mV 振幅")
    if not 100 <= period <= 50000 or (period - 100) * frequency < 1000:
        raise ValueError("交流周期至少需要 100 ms 加一个完整正弦周期，最大 50 s，不自动延长")
    if max(abs(mv), abs(end)) + amp > 10000 or not 1 <= step <= 50:
        raise ValueError("请核对交流叠加电位和 1–50 mV 步长")
    up = end > mv
    width = max(abs(mv), abs(end))
    count = intervals(method, mv / 1000, end / 1000, step / 1000)
    if count < 2:
        raise ValueError("交流扫描至少需要两个完整台阶")
    first, fine = dac.bias(mv / 1000, ratio)
    n = WAVE_COUNTS[method]
    # 0x72caac..0x72cc1a: truncate the window after the 50 ms
    # allowance. Beyond twenty cycles the first cycle is discarded.
    cycles = min(65535 // (n // 5), max(1, int((single(period / 1000) - single(0.05)) * frequency)))
    skip = int(cycles > 20)
    averages = cycles - skip
    base = list(_setup(3, 32768, 4, pole=3))
    base[10] = (_packet(4, first), 2)
    setup = (
        *base[:17],
        (_packet(74, 5), 3),
        (WAVE_QUERY, 0),
        *base[17:],
        (PROFILE, 0),
        (_packet(120, 4), 5),
        (_packet(117, 3), 115),
    )
    args = [0] * 37
    args[:5] = [32768, first, fine, *dac.increment((step if up else -step) / 1000, ratio)]
    args[7] = RANGE
    args[9] = 65536 - 100_000_000 // (frequency * n)
    args[15] = count
    args[17:19] = [n, averages * n // 5]
    args[20:22] = [skip, 1]
    args[23:26] = [1, cycles, int(up)]
    args[29:36] = [125, 250, 375, 500, 517, 1, n // 5]
    t = Timing(single(period / 1000), count, 0, args[9], 0, 0, averages, 0)
    return Scan(
        method,
        mv,
        period / 1000,
        count,
        t,
        setup,
        _packet(24, *args),
        ((ZERO, 2), *_finish()),
        width=width,
        period_ms=period,
        end_mv=end,
        step_mv=step,
        amplitude_mv=amp,
        frequency=frequency,
        up=up,
        phase_count=n // 5,
    )


def resolve(settings):
    p = compile_plan(settings)
    if p.width > 20 or p.width + p.amplitude_mv > 25:
        raise ValueError("当前交流夹具端点限 ±20 mV，叠加振幅后限 ±25 mV")
    return p


def calibrated(plan, ratio):
    if not isinstance(plan, Scan):
        raise ValueError("交流扫描缺少完整的波形和电位参数")
    return compile_plan(plan.settings(), ratio=ratio)


def verification(plan, ratio):
    return dict(ratio=ratio, dc=list(struct.unpack_from("<4H", plan.request, 6)))


def identifier(plan):
    return WAVE_COUNTS[plan.method] + (10 if plan.up else -10) * plan.amplitude_mv


def tables(plan):
    n = WAVE_COUNTS[plan.method]
    key = identifier(plan)
    amp = single((plan.amplitude_mv if plan.up else -plan.amplitude_mv) / 1000)
    unit = single(0.01 / 32768)
    pi = single(math.pi)
    words = tuple(
        int(single(single(math.sin(single(j / n * 2 * pi))) * amp) / unit + 32768.001)
        for j in range(n + 100)
    )
    if (
        not 1 <= plan.amplitude_mv <= 8
        or min(words) != int(32768.001 - abs(amp) / unit)
        or max(words) != int(32768.001 + abs(amp) / unit)
    ):
        raise ValueError("交流波形表幅度异常")
    return (
        (_packet(23, n + 100, 0, key), struct.pack(f"<{n + 100}H", *words)),
        (_packet(23, 4, 32766, key), struct.pack("<4H", *([32768] * 4))),
    )


def prepare(link, plan):
    current = int.from_bytes(link.request(WAVE_QUERY, size=2), "little")
    info = link.trace["wave"] = dict(previous=current, selected=identifier(plan), replies=[])
    if current != identifier(plan):
        for packet, data in tables(plan):
            reply = link.request(packet, table=data, size=1, timeout=1.0)
            info["replies"].append(reply[0])
        # The legacy host ignores the reply values. Check the resulting
        # identifier before measuring rather than interpreting a status byte.
        after = int.from_bytes(link.request(WAVE_QUERY, size=2), "little")
        info["verified"] = after
        if after != identifier(plan):
            raise IOError("交流波形编号未更新，已取消测量")


def coordinate(plan, j):
    start = single(plan.mv / 1000)
    delta = single((plan.step_mv if plan.up else -plan.step_mv) / 1000)
    value = single(start + j * delta)
    if j == plan.count:
        end = single(plan.end_mv / 1000)
        value = min(value, end) if plan.up else max(value, end)
    return value


def coordinates(plan):
    for j in range(1, plan.count + 1):
        yield coordinate(plan, j)
