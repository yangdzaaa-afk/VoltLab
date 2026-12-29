"""FTACV sampling constraints shared by acquisition and analysis."""

from dataclasses import dataclass

PERIODS = (4, 8, 16, 32, 64, 128, 256)
TOTALS = (8192, 16384, 32768, 65536)


def orders(points):
    """Sine quadrature is unobservable at the Nyquist frequency."""
    if type(points) is not int or points not in PERIODS:
        raise ValueError("请核对 FTACV 每周期点数")
    return range(1, min(6, (points - 1) // 2) + 1)


RAW = "原始电流"
SIGNAL = "傅里叶数据"
REOPENED = "原厂重开电位 / V"


@dataclass(frozen=True)
class Sampling:
    points: int
    frequency: float
    total: int
    segments: int

    def __post_init__(self):
        orders(self.points)
        if type(self.frequency) not in (int, float) or not 0.1 <= self.frequency <= 50:
            raise ValueError("请核对 FTACV 频率")
        if (
            type(self.total) is not int
            or self.total not in TOTALS
            or type(self.segments) is not int
            or self.segments not in (1, 2)
        ):
            raise ValueError("请核对 FTACV 总点数和段数")

    def metadata(self, signal=RAW):
        return {
            SIGNAL: signal,
            "每周期点数": self.points,
            "交流频率 / Hz": self.frequency,
            "计划总点数": self.total,
            "扫描段数": self.segments,
        }

    @classmethod
    def from_metadata(cls, info):
        if not info or info.get(SIGNAL) != RAW:
            raise ValueError("需要带完整周期设置的 FTACV 原始电流")
        return cls(
            info.get("每周期点数"),
            info.get("交流频率 / Hz"),
            info.get("计划总点数"),
            info.get("扫描段数"),
        )

    def potential(self, start, end):
        """Potential assigned at acquisition. Index zero holds the initial bias."""
        # The USB worker shares the sampling constraints without loading NumPy.
        import numpy as np

        a, b = map(float, np.asarray([start, end], dtype=np.float32))
        step = float(np.float32((b - a) * self.segments / self.total))
        i = np.arange(self.total)
        values = a + i * step
        if self.segments == 2:
            turn = self.total // 2
            values[turn + 1 :] = b - (i[turn + 1 :] - turn) * step
        return values.astype(np.float32).astype(float)


def reopen_axis(start, increment, n, segments):
    """The native BIN reader advances before the first sample and accumulates."""
    import numpy as np

    inc = np.full(n + 1, increment, dtype=np.float32)
    inc[0] = start
    if segments == 2:
        inc[1 + n // 2 :] *= -1
    return np.cumsum(inc)[1:].astype(float)
