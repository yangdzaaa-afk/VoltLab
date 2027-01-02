"""21.02 fixed-range CA/CC slot 16. No relay or load selection here."""

from dataclasses import dataclass
from fractions import Fraction

from ..decoders.adc import single
from ..ocpt import Timing, _clock, _round_interval
from ..ocpt_run import _packet
from . import native_adc, step_levels
from .common import RANGE, Internal, _finish, _setup
from .native_adc import _range


@dataclass(frozen=True, kw_only=True)
class Program(Internal):
    first_mv: int
    second_mv: int

    def settings(self):
        return dict(
            method=self.method,
            start_mv=self.mv,
            first_mv=self.first_mv,
            second_mv=self.second_mv,
            segments=self.segments,
            hold_ms=self.hold_ms,
            sample_ms=self.hold_ms // (self.count // self.segments),
        )


def clock(ms, count, *, auxiliary=False):
    # The host rounds the fast clock before computing the ADC divisor.
    # 0x7227b1..0x72289a uses the stored float, truncates, then splits it.
    us = int(ms * 1000)
    dt = single((us // 10) * single(1e-5)) if us < 1000 else _round_interval(single(ms / 1000))
    if auxiliary:
        # 0x7236E0. Current and external voltage each have a four- or
        # five-byte word. The transfer time is shared by the two inputs.
        divisor = single((dt - 8 * single(1e-4)) / single(2e-6))
        mode = 24
        if divisor > 65536:
            mode = 25
            divisor = single((dt - 10 * single(1e-4)) / single(2e-6))
        high, low = divmod(int(divisor), 65536)
        return Timing(dt, count, mode, *_clock(dt), low, high)
    # 0x722709 and 0x722740 test strictly below and above 255.
    # At equality the constructor's initialized divisor remains one.
    short = single((dt - 3 * single(1e-4)) / single(2e-6))
    if short <= 255:
        return Timing(dt, count, 3, *_clock(dt), int(short) if short < 255 else 1, 0)
    mode = 4
    divisor = single((dt - mode * single(1e-4)) / single(2e-6))
    if divisor > 65536:
        mode = 5
        divisor = single((dt - mode * single(1e-4)) / single(2e-6))
    high, low = divmod(int(divisor), 65536)
    return Timing(dt, count, mode, *_clock(dt), low, high)


def _minimum_interval(seconds, available):
    """21.02 0x725B10 rounds the minimum spacing to the next leading digit."""
    value = single(seconds / available)
    power = 0
    while value > single(10.0001):
        value = single(value / 10)
        power += 1
    while value < single(0.999999):
        value = single(value * 10)
        power -= 1
    if 1 < value < 10 and value > int(value):
        value = float(int(value) + 1)
    for _ in range(abs(power)):
        value = single(value * 10 if power > 0 else value / 10)
    return value


def compile_plan(cfg, *, code=None, ratio=1.0, auxiliary=False, whole_windows=False):
    """Existing diagnostics keep their exact integer-mV identity. A selected
    decade builds the physical ADC request without selecting either relay path.
    """
    times = {"sample_ms", "hold_ms"} if code is not None else set()
    potentials = {"start_mv", "first_mv", "second_mv"} if code is not None else set()
    if (
        type(cfg) is not dict
        or set(cfg) != {"method", "start_mv", "first_mv", "second_mv", "hold_ms", "sample_ms", "segments"}
        or cfg["method"] not in ("CA", "CC")
        or any(
            type(v)
            not in ((int, float) if k in potentials else (int, Fraction) if k in times else (int,))
            for k, v in cfg.items()
            if k != "method"
        )
    ):
        raise ValueError("CA/CC 需要完整的整数 mV、ms 和段数参数")
    m = cfg["method"]
    start, first, second = cfg["start_mv"], cfg["first_mv"], cfg["second_mv"]
    up = first > start
    if first == start or not min(first, second) <= start <= max(first, second):
        raise ValueError("请核对起始电位和第一段方向")
    if m == "CC" and (second != start or abs(first - start) <= 10):
        raise ValueError("已核对的 CC 要求阶跃大于 10 mV，回程回到起始电位")
    if code is None:
        dac, a, b = (_range(v, RANGE)[0] for v in (start, first, second))
    else:
        levels = step_levels.encode(start, (first, second), ratio)
        dac, (a, b) = levels.first, levels.values
        if dac == a or (m == "CC" and abs(dac - a) <= 100):
            raise ValueError("阶跃幅度在 DAC 编码后过小")
    ms, hold, n = cfg["sample_ms"], cfg["hold_ms"], cfg["segments"]
    us = int(ms * 1000)
    if type(auxiliary) is not bool or auxiliary and (m != "CA" or code is None or us < 5000):
        raise ValueError("CA 同步辅助输入的采样间隔至少为 5 ms")
    if (
        us != ms * 1000
        or not (340 if code is not None else 1000) <= us <= 10_000_000
        or not ms <= hold <= 1_000_000
        or not 1 <= n <= 320
        or (hold % ms and not (code is not None and whole_windows))
    ):
        raise ValueError(
            "CA/CC 实时采样从 340 µs 至 10 s，每段不超过 1000 s，共 1–320 段，请整除采样间隔或选择按原厂取完整采样窗"
        )
    step = 10 if us < 1000 else 100 if us <= 10_000 else 1
    if us % step:
        raise ValueError(f"CA/CC 在该时段的采样步长为 {step} µs，不自动调整")
    per = hold // ms
    count = per * n
    # 0x7221c7..0x722242 adjusts the first two cases to 100, longer
    # trains to 5. Never replace the requested interval behind the editor.
    minimum = 100 if n <= 2 else 5
    if not minimum <= per <= 65500:
        raise ValueError(f"当前 {n} 段方案每段需 {minimum}–65500 点，以避免原机改变采样间隔")
    seconds, requested = single(hold / 1000), single(ms / 1000)
    capacity = 256000 if m == "CA" and not auxiliary else 128000
    if count > capacity or (
        seconds * n / requested > capacity
        and _minimum_interval(seconds * n, capacity) > requested
        or seconds / requested > 65500
        and _minimum_interval(seconds, 65500) > requested
    ):
        raise ValueError(f"原厂缓存会改变采样间隔，每路最多 {capacity} 点，请减小总点数或每段点数")
    t = clock(ms, count, auxiliary=auxiliary)
    # Native stores the adjusted pulse duration as float and calculates
    # the count a second time (0x7224fa..0x722562).
    ticks = int(seconds / t.interval + single(0.001))
    if int(single(ticks * t.interval) / t.interval + 0.001) != per:
        raise ValueError("原厂单精度计时会改变每段点数，请调整脉宽或采样间隔")
    args = [0] * 37
    args[:2] = [dac, 32768]
    args[5:8] = [a, b, RANGE]
    args[9:12] = [t.reload, t.prescale, t.factor or 0]
    args[15:20] = [count & 65535, count >> 16, per, 1, t.mode]
    args[21:23] = [t.low, t.high]
    args[24:26] = [n, int(up)]
    if auxiliary:
        args[34] = 2
    edges = (1000, 9998, 99978, 999771, 9997701)
    adjust = 8 + sum(us >= edge for edge in edges)
    k = (3, 3, 5, 6, 7, 7)[adjust - 8]
    second_filter = adjust - 5
    band = min(6, adjust - RANGE)
    if code is not None:
        args[1:3] = levels.high, levels.low
        args[7:9] = [min(code, 9), int(code == 12)]
        setup = levels.settings(native_adc.step_input(k, dac, adjust, second_filter, code))
        return native_adc.Program(t, setup, _packet(16, *args), _finish())
    return Program(
        m,
        start,
        ms / 1000,
        count,
        t,
        _setup(k, dac, band, second_filter=second_filter),
        _packet(16, *args),
        _finish(),
        width=max(abs(start), abs(first), abs(second)),
        hold_ms=hold,
        segments=n,
        up=up,
        first_mv=first,
        second_mv=second,
    )


def resolve(cfg):
    p = compile_plan(cfg)
    if p.width > 20:
        raise ValueError("当前电阻夹具 CA/CC 使用 ±20 mV 内的电位")
    if p.count > 4000 or p.hold_ms * p.segments >= 3600000:
        raise ValueError("当前阶跃采集缓存限 4000 点，采集时长须短于 1 小时")
    return p
