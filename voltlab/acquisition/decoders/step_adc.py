"""Fixed-sensitivity time steps, retaining instantaneous current separately from Q."""

from dataclasses import dataclass

from .adc import Point, offset_voltage, single, word
from .charge_adc import common


@dataclass(frozen=True)
class Steps:
    method: str
    mode: int
    length: int
    full_scale: float
    adc_zero: float
    adc_gain: float
    overflow_at: float
    interval: float
    sensitivity: float
    divider: int
    positive: str = "anodic"

    def __post_init__(self):
        common(self)
        if (
            self.method not in ("CA", "CC", "STEP")
            or type(self.mode) is not int
            or self.mode not in (3, 4, 5)
            or self.positive != "anodic"
        ):
            raise ValueError("未核对的阶跃测量模式")

    @property
    def size(self):
        return self.mode

    @property
    def reads(self):
        return 1

    def sample(self, raw, index, charge):
        if len(raw) != self.size:
            raise ValueError("阶跃原码长度与量程不一致")
        count = word(raw)
        v = offset_voltage(count, single(self.divider), self.full_scale, single(self.adc_zero))
        adc = single(v / single(self.adc_gain))
        sens = single(self.sensitivity)
        current = single(adc * sens)
        # CC integrates before storing a float current. Keep the two operations
        # distinct even when their displayed currents happen to round equally.
        q = single(charge + (adc * sens if self.method == "CC" else current) * single(self.interval))
        return Point(index, count, adc, current, sens, None, abs(adc) > self.overflow_at, q)
