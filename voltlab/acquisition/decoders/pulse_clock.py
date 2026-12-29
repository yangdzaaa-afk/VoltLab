"""Resolved period and averaging counts for the 21.02 fixed-range pulse paths."""

from .adc import single

TICK = single(2e-6)
# Zero-based sampled phases. At 50 Hz the accumulator uses one third
# of each measured pulse. Unmeasured phases run for their entire duration.
MEASURED = {"DPA": (1, 2), "DDPA": (1, 2, 4, 5), "TPA": (2,)}


def period(times):
    return single(sum(single(t) for t in times))


def divisors(k, times):
    if k not in MEASURED or len(times) != (6 if k == "DDPA" else 3):
        raise ValueError("脉冲时段数与方法不符")
    for i, t in enumerate(times):
        low = 0.01 if i in MEASURED[k] else 0
        if type(t) not in (float, int) or not low <= t <= 32:
            raise ValueError("请检查各段脉冲时长")
    return tuple(int(single(single(times[i]) / 3 / TICK)) for i in MEASURED[k])


def third_count(start, end, step):
    if (
        any(type(v) not in (float, int) or not -10.000000001 <= v <= 10.000000001 for v in (start, end))
        or type(step) not in (float, int)
        or not 0 < step <= 0.02
        or not 0.01 - 1e-10 <= abs(start - end) <= 13.1 + 1e-10
    ):
        raise ValueError("请核对第三脉冲起点、终点及每周期增量")
    if step > abs(end - start) + 1e-10:
        raise ValueError("第三脉冲增量不能大于扫描跨度")
    if step * 100001 <= abs(end - start):
        raise ValueError("第三脉冲扫描超过 100,000 周期，请增大步长")
    return int(round(abs(end - start) / step, 8))


def native_end(start, stop, inc, dt):
    """Stop comparison at 0x742850. This deliberately retains any original overrun."""
    dt = single(dt)
    span = abs(single((single(stop) - single(start)) / single(inc)))
    return single(span * dt) + dt / 2


def native_axis(initial, delta, n):
    x, step = single(initial), single(delta)
    for _ in range(n):
        x = single(x + step)
        yield x


def coordinates(spec, axis):
    if set(axis) not in ({"durations"}, {"durations", "third"}) or type(axis["durations"]) is not list:
        raise ValueError("缺少脉冲时序")
    times = axis["durations"]
    if divisors(spec.method, times) != spec.divisors or period(times) != spec.interval:
        raise ValueError("脉冲时序与采样周期或各次累积除数不一致")
    if "third" not in axis:
        return native_axis(0, spec.interval, spec.length)
    r = axis["third"]
    if spec.method != "TPA" or type(r) is not list or len(r) != 3 or third_count(*r) != spec.length:
        raise ValueError("第三脉冲电位步进与记录不符")
    a, b, step = r
    sign = 1 if b > a else -1
    return (a + sign * min(abs(b - a), step * j) for j in range(1, spec.length + 1))
