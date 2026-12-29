"""Reconstruct staircase and pulse record abscissae, not the voltage at a terminal."""

from .adc import single

PULSED = ("NPV", "DPV", "DNPV", "SWV", "ACV", "SHACV")


def intervals(method, start, stop, increment):
    """Number of complete steps per leg. The order of single-precision stores matters."""
    if method not in (*PULSED, "SCV"):
        raise ValueError("方法没有对应的阶梯坐标")
    if (
        any(type(v) not in (float, int) or not -100 <= v <= 100 for v in (start, stop))
        or type(increment) not in (float, int)
        or not 0.001 <= increment <= 0.05
    ):
        raise ValueError("请核对阶梯电位和步长")
    a, b, step = map(single, (start, stop, increment))
    if abs(stop - start) + 1e-10 < increment:
        raise ValueError("电位间隔不能大于扫描跨度")
    if method == "SCV":
        return int(abs(single(b - a)) / step + 0.001)
    return int(abs(single((b - a) / step)) + (0.0001 if method == "SWV" else 0.001))


def staircase(spec, axis):
    if set(axis) != {"start", "stop", "increment", "legs"}:
        raise ValueError("请指定阶梯起止电位、步长和段数")
    a, b, step, legs = (axis[key] for key in ("start", "stop", "increment", "legs"))
    n = intervals(spec.method, a, b, step)
    if (
        type(legs) is not int
        or not 1 <= legs <= (1000 if spec.method == "SCV" else 1)
        or n * legs != spec.length
    ):
        raise ValueError("阶梯段数或每段点数与记录长度不符")
    pos, end = single(a), single(b)
    delta = single(step if b > a else -step)
    if spec.method == "SCV":
        for _ in range(legs):
            for _ in range(n):
                yield pos
                pos = single(pos + delta)
            delta = -delta
        return
    for j in range(1, n + 1):
        value = single(pos + j * delta)
        if j == n:
            value = min(value, end) if delta > 0 else max(value, end)
        yield value


def continuous(spec, start, low, high, up):
    """Ideal linear position for trials finer than the 21.02 0.1 mV coordinate grid."""
    if (
        type(up) is not bool
        or any(type(v) not in (int, float) or not -100 <= v <= 100 for v in (low, high, start))
        or not low < high
        or not low <= start <= high
        or spec.step > high - low + 1e-10
    ):
        raise ValueError("请核对线性扫描电位范围")
    span = high - low
    phase = start - low if up else 2 * span - (start - low)
    for i in range(spec.length):
        distance = (phase + i * spec.step) % (2 * span)
        yield low + min(distance, 2 * span - distance)
