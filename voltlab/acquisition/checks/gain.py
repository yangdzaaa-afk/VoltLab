"""Interpret stored profile-0 CHI hardware-test ADC pairs. No instrument access."""

from dataclasses import dataclass

from ..decoders.adc import single
from ..spot import reading


@dataclass(frozen=True)
class Check:
    kind: str
    index: int
    expected: float
    limit_pct: float


# Order from 0x832D64. The native dialog reports sensitivity indices in reverse.
CHECKS = (
    Check("sensitivity", 6, 8, 10),
    Check("sensitivity", 5, 8, 4),
    Check("sensitivity", 4, 8, 2),
    Check("sensitivity", 3, 2, 2),
    Check("sensitivity", 2, single(0.3), 4),
    Check("sensitivity", 1, 3, 10),
    Check("stage", 1, 5, 3),
    Check("stage", 2, 2, 3),
    Check("stage", 3, 5, 3),
)


def pair(values, coeff, check):
    if (
        type(values) not in (list, tuple)
        or len(values) != 2
        or any(type(x) is not int or not 0 <= x <= 65535 * 50000 for x in values)
    ):
        raise ValueError("灵敏度检查需要两个完整读数")
    if (
        type(coeff) is not dict
        or set(coeff) != {"channel", "span", "zero", "gain"}
        or any(type(x) not in (int, float) for x in coeff.values())
    ):
        raise ValueError("输入通道标定格式无效")
    a, b = [-reading(n.to_bytes(4, "little"), coeff)["potential_V"] for n in values]
    delta = b - a
    if check.kind == "stage":
        delta = single(delta)
    factor = abs(single(delta / check.expected))
    error = single((factor - 1) * 100)
    # The native saturation check selects an alternate pair for range six.
    # Never certify a clipped terminal pair even if the difference looks right.
    clipped = max(abs(a), abs(b)) > 9.45
    within = abs(error) <= check.limit_pct
    return dict(
        kind=check.kind,
        index=check.index,
        raw=list(values),
        volts=[a, b],
        factor=factor,
        error_pct=error,
        limit_pct=check.limit_pct,
        clipped=clipped,
        within=within,
        passed=within and not clipped,
    )


def summarize(numbers, coeff):
    """Consume the exact number of pairs, retaining superseded readings."""
    if type(numbers) is not list or len(numbers) not in (18, 20, 22):
        raise ValueError("灵敏度和增益测试的读数个数不符")
    at = 0
    rows = []
    skipped = []
    for index, check in enumerate(CHECKS):
        for attempt in range(3):
            row = pair(numbers[at : at + 2], coeff, check)
            at += 2
            if index or not row["clipped"] or attempt == 2:
                rows.append(row)
                break
            skipped.append(row)
    if at != len(numbers):
        raise ValueError("实收读数与灵敏度换点次数不符")
    return dict(readings=rows, skipped=skipped, passed=all(r["passed"] for r in rows))


def low_codes(factor):
    """Only the native first two test levels, -8.1 and -0.1 mV at band 3."""
    if type(factor) not in (float, int) or not 0.9 <= factor <= 1.1 or single(factor) != factor:
        raise ValueError("交流 100 mV 档标定系数无效")
    step = single(single(factor * single(0.1)) / 32768)
    codes = tuple(int(single(v) / step + 32768 + single(0.00001)) for v in (-0.0081, -0.0001))
    if not 29818 <= codes[0] < codes[1] < 32768:
        raise ValueError("灵敏度检查的两点超出允许范围")
    return codes
