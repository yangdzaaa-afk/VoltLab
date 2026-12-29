"""Recognise a one-word turn repeat in a *completed* internal FTACV sweep.

The 21.02 reader consumes exactly 8192 measurements. Some 22.02 two-leg
runs also send a word before the eleven-byte stop marker. Keep the native
record untouched. Require independent timing and waveform evidence before
offering an aligned copy for analysis. No serial I/O or numerical dependencies.
"""

from math import atan2, cos, hypot, sin, tau
from statistics import median

from .ft_resistor import TOTAL, Program

MID = TOTAL // 2
MARKER = b"\x55" + b"\xe0" * 10


def _offset(words, n):
    """Median first harmonic delay of each leg in samples, using unsigned ADC codes."""
    c = [cos(tau * i / n) for i in range(n)]
    s = [sin(tau * i / n) for i in range(n)]
    delay, amplitude = [], []
    k = MID // n
    # Fit a separate straight DC ramp to the complete-period means of
    # each leg. Otherwise even a perfect 256-point sine changes apparent
    # phase when the sign of a linear ramp flips at the vertex.
    weights = [j - (k - 1) / 2 for j in range(k)]
    divisor = sum(j * j for j in weights) * n**2
    for j in range(0, TOTAL, n):
        if j % MID == 0:
            slope = (
                sum(weight * sum(words[j + i * n : j + (i + 1) * n]) for i, weight in enumerate(weights))
                / divisor
            )
        cycle = [value - i * slope for i, value in enumerate(words[j : j + n])]
        # The FTACV resistor ADC increases on the positive half of the sine.
        x = sum(a * b for a, b in zip(cycle, c, strict=True))
        y = sum(a * b for a, b in zip(cycle, s, strict=True))
        delay.append(-atan2(x, y) * n / tau)
        amplitude.append(2 * hypot(x, y) / n)
    return median(delay[k:]) - median(delay[:k]), median(amplitude)


def inspect(plan, spec, version, stop, words):
    """Return explicit, reproducible diagnostics or fail closed on an unexpected trailer."""
    if (
        not isinstance(plan, Program)
        or version != "22.02"
        or plan.segments != 2
        or plan.count != TOTAL
        or spec.method != "FTACV"
        or spec.size != 2
        or len(words) != TOTAL
        or any(type(w) is not int or not 0 <= w <= 65535 for w in words)
    ):
        raise ValueError("不是已核对的双段 FTACV 内阻记录")
    if (
        not isinstance(stop, dict)
        or stop.get("sent") != 2
        or stop.get("trailing_bytes") != 13
        or stop.get("excess_bytes") != 2
        or stop.get("marker_bytes") != len(MARKER)
        or not isinstance(stop.get("tail_hex"), str)
        or len(stop["tail_hex"]) != 26
        or stop["tail_hex"][4:] != MARKER.hex()
        or type(stop.get("quiet_ms")) not in (int, float)
        or not 400 <= stop["quiet_ms"] <= 3500
        or not isinstance(stop.get("replies"), list)
        or len(stop["replies"]) != 2
        or stop["replies"][1] != "aa"
        or stop["replies"][0] not in ("55", "e0e0e0e0e055")
    ):
        raise ValueError("FTACV 退出回显或结束标记不符")
    tail = bytes.fromhex(stop["tail_hex"][:4])
    if len(tail) != 2 or tail.hex() != stop["tail_hex"][:4]:
        raise ValueError("FTACV 末端原码无效")
    v = int.from_bytes(tail, "little")
    sample = spec.sample(tail, TOTAL + 1, 0)
    if sample.overflow or abs(sample.values[0]) >= 1e-4:
        raise ValueError("FTACV 末端原码超出内阻测试范围")
    if words[MID - 1] != words[MID]:
        raise ValueError("FTACV 换向读数没有重复")
    n = plan.native.points
    lag, amplitude = _offset(words, n)
    # Small internal-resistor checks only. A 5 mV sine on 1 kΩ produces
    # roughly 5 µA. Do not apply a sample shift to a flat or unrelated signal.
    peak = amplitude * spec.full_scale / 32768 / spec.adc_gain * spec.sensitivity * 1e6
    if not 4.5 <= peak <= 5.5 or not 0.85 <= lag <= 1.15:
        raise ValueError("FTACV 基波幅值或两段相位差不符合单点错位")
    # The join and the extra word should continue the local rising sine.
    # Allow ADC rounding at the two ends of each difference.
    step = median(words[i - 1] - words[i - 2] for i in range(n, TOTAL + 1, n))
    diffs = (words[MID - 1] - words[MID - 2], words[MID + 1] - words[MID], v - words[-1])
    if step <= 0 or any(a <= 0 or abs(a - step) > 2 for a in diffs):
        raise ValueError("FTACV 换向或末端读数不能接续当前波形")
    aligned = [*words[:MID], *words[MID + 1 :], v]
    residual, _ = _offset(aligned, n)
    # The median is reevaluated after moving cycle boundaries. A DC step
    # can cross a boundary, so its change is not exactly one sample.
    if abs(residual) > 0.15:
        raise ValueError("FTACV 按单点对齐后两段相位仍不一致")
    return dict(
        rule="22.02/FTACV-turn-1",
        repeat_at=MID + 1,
        repeated=words[MID],
        tail=v,
        native_lag=round(lag, 6),
        aligned_lag=round(residual, 6),
        peak_uA=round(peak, 6),
    )


def recheck(plan, spec, version, stop, words):
    """Verify the worker result using the independently received ADC stream."""
    if not isinstance(stop, dict) or type(stop.get("excess_bytes")) is not int:
        raise ValueError("实验电脑未提供 FTACV 尾部计数")
    if not stop["excess_bytes"] and "ft_turn" not in stop:
        if stop.get("trailing_bytes") != stop.get("marker_bytes", 0):
            raise ValueError("FTACV 尾部计数与结束标记不符")
        return
    observed = inspect(plan, spec, version, stop, words)
    if observed != stop.get("ft_turn"):
        raise ValueError("两端的 FTACV 换向核对结果不一致")
