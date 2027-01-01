"""Synchronous external voltage next to a primary electrochemical measurement."""

from dataclasses import dataclass, fields
from functools import cached_property

from .adc import WIDTH, ExtendedChannel, _check, offset_voltage, single, word

VOLTAGE = "同步辅助电压 / V"
PAIR_MODES = {"i-t": {22: 2, 24: 4, 25: 5}}


def primary_mode(method, wire_mode):
    return PAIR_MODES.get(method, {}).get(wire_mode, wire_mode)


def conversion_width(method, wire_mode):
    mode = primary_mode(method, wire_mode)
    return WIDTH[method][mode] * (2 if mode != wire_mode else 1)


@dataclass(frozen=True, kw_only=True)
class AuxiliaryChannel(ExtendedChannel):
    """One conversion carries adjacent primary and auxiliary words, never a WE2 current."""

    wire_mode: int
    aux_zero: float
    aux_gain: float

    def __post_init__(self):
        super().__post_init__()
        if PAIR_MODES.get(self.method, {}).get(self.wire_mode) != self.mode:
            raise ValueError("同步辅助电压的采样模式不匹配")
        _check(self.aux_zero, "辅助 ADC 零点", -self.full_scale, self.full_scale)
        _check(self.aux_gain, "辅助 ADC 增益", 1e-6, 1e6)

    @cached_property
    def primary(self):
        return ExtendedChannel(**{f.name: getattr(self, f.name) for f in fields(ExtendedChannel)})

    @property
    def size(self):
        return 2 * super().size

    @property
    def widths(self):
        return (WIDTH[self.method][self.mode],) * (2 * self.reads)

    def sample(self, raw, index, charge):
        if len(raw) != self.size:
            raise ValueError("同步采样缺少电流或辅助电压")
        return self.primary.sample(raw[: self.primary.size], index, charge)

    def voltage(self, raw):
        if len(raw) != self.size:
            raise ValueError("辅助电压原码不全")
        count = word(raw[self.primary.size :])
        value = offset_voltage(count, single(self.divider), self.full_scale, single(self.aux_zero))
        return single(value / single(self.aux_gain))
