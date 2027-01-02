"""Synchronous external voltage next to a primary electrochemical measurement."""

from dataclasses import dataclass, fields
from functools import cached_property

from .adc import WIDTH, ExtendedChannel, _check, offset_voltage, single, word

VOLTAGE = "同步辅助电压 / V"
_SWEEP = {42: 2, 44: 4, 45: 5, 46: 6, 54: 14}
PAIR_MODES = {"i-t": {22: 2, 24: 4, 25: 5}, "CV": _SWEEP, "LSV": _SWEEP, "CA": {24: 4, 25: 5}}


def is_paired_sweep(wire_mode):
    return wire_mode in _SWEEP


def primary_mode(method, wire_mode):
    return PAIR_MODES.get(method, {}).get(wire_mode, wire_mode)


def conversion_width(method, wire_mode):
    mode = primary_mode(method, wire_mode)
    if method in ("CC", "STEP") and mode in (3, 4, 5):
        return mode
    if mode == 14 and wire_mode == 54:
        return 10
    return WIDTH[method][mode] * (2 if mode != wire_mode else 1)


class _TaggedAccumulation(ExtendedChannel):
    """Mode 54 primary tags precede four-byte accumulations rather than uint16."""

    @property
    def size(self):
        return 5 * self.reads

    @property
    def divided(self):
        return True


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
        reader = _TaggedAccumulation if self.wire_mode == 54 else ExtendedChannel
        return reader(**{f.name: getattr(self, f.name) for f in fields(ExtendedChannel)})

    @property
    def divided(self):
        return self.wire_mode == 54 or super().divided

    @property
    def size(self):
        return conversion_width(self.method, self.wire_mode) * self.reads

    @property
    def widths(self):
        return (self.size // (2 * self.reads),) * (2 * self.reads)

    def sample(self, raw, index, charge):
        if len(raw) != self.size:
            raise ValueError("同步采样缺少电流或辅助电压")
        width = self.primary.size // self.reads
        values = (
            raw[:width]
            if self.reads == 1
            else b"".join(raw[i : i + width] for i in range(0, len(raw), 2 * width))
        )
        return self.primary.sample(values, index, charge)

    def voltage(self, raw):
        if len(raw) != self.size:
            raise ValueError("辅助电压原码不全")
        width = self.primary.size // self.reads
        if self.wire_mode == 54:
            # Range changes make averaging incompatible. The native host
            # retains the final voltage, unscaled by either channel's tag.
            count = word(raw[-4:])
        elif self.reads == 1:
            count = word(raw[width:])
        else:
            total = 0.0
            for j in range(width, len(raw), 2 * width):
                total = single(total + word(raw[j : j + width]))
            count = single(total / self.reads)
        value = offset_voltage(count, single(self.divider), self.full_scale, single(self.aux_zero))
        return single(value / single(self.aux_gain))
