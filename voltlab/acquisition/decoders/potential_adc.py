"""Resolved, receive-only CP, PSA, CPCR, ISTEP and ECN conversions.

A CP block is either a potential series or a current series.  The 0x63
indicator is not a sample. ECN single-sample display is separate from
the native accumulation prior to the system current-direction setting.
"""

from dataclasses import dataclass, fields, replace
from functools import cached_property

from voltlab.acquisition.decoders.adc import _check, _integer, offset_voltage, range_base, single, word
from voltlab.acquisition.decoders.pulse_adc import Packet

MODES = {
    "CP": (1, 2, 3, 4),
    "PSA": (1, 2, 3, 4),
    "CPCR": (1, 2, 3, 4),
    "ISTEP": (1, 2, 3, 4),
    "ECN": (5,),
}
CHANNELS = {"CP": ("E", "I"), "ECN": ("I", "U", "IU")}


@dataclass(frozen=True)
class Potential:
    method: str
    mode: int
    length: int
    full_scale: float
    adc_zero: float
    adc_gain: float
    interval: float
    channel: str = "E"
    divider: float = 1
    amplification: int = 1
    positive: str | None = None
    overflow_at: float | None = None
    sensitivity: float | None = None
    codes: tuple = ()
    special_range: bool = False
    second_scale: float | None = None
    second_zero: float | None = None
    second_gain: float | None = None

    def __post_init__(self):
        k = self.method
        if (
            type(k) is not str
            or k not in MODES
            or type(self.mode) is not int
            or self.mode not in MODES[k]
        ):
            raise ValueError("未核对的计时采样模式")
        _integer(self.length, "预期点数", 1, 10_000_000 if k == "ECN" else 5_000_000)
        if self.channel not in CHANNELS.get(k, ("E",)):
            raise ValueError("请明确该数据块的信号类型")
        if self.full_scale not in (2.5, 10.0):
            raise ValueError("ADC 满标度只识别 2.5 或 10 V")
        _check(self.adc_zero, "ADC 零点", -self.full_scale, self.full_scale)
        _check(self.adc_gain, "ADC 增益", 1.0e-6, 1.0e6)
        _check(self.interval, "采样间隔", 1.0e-12, 1.0e9)
        _check(self.divider, "累积除数", 1.0, 2.0**32)
        if k == "ISTEP":
            _integer(self.divider, "采样计数", 1, 2**32 - 1)
        if self.mode < 3 and self.divider != 1:
            raise ValueError("此分支不支持额外的累积除数")
        gains = (
            (1,)
            if k == "ISTEP" or self.channel == "I"
            else (1, 10, 100, 1000)
            if k == "ECN"
            else (1, 10, 100)
        )
        if type(self.amplification) is not int or self.amplification not in gains:
            raise ValueError("电位通道放大倍数无效")
        if self.channel == "IU":
            if self.second_scale not in (2.5, 10.0):
                raise ValueError("请设置第二个输入的满标度")
            _check(self.second_zero, "第二个输入的零点", -self.second_scale, self.second_scale)
            _check(self.second_gain, "第二个输入的增益", 1.0e-6, 1.0e6)
        elif any(v is not None for v in (self.second_scale, self.second_zero, self.second_gain)):
            raise ValueError("单通道没有第二个输入")
        if self.current:
            if self.positive not in ("cathodic", "anodic"):
                raise ValueError("电流方向不明确")
        elif self.positive is not None:
            raise ValueError("电位或电压不使用电流方向")
        if type(self.codes) not in (tuple, list) or type(self.special_range) is not bool:
            raise ValueError("量程设置无效")
        object.__setattr__(self, "codes", tuple(self.codes))
        if k == "CP" and self.current:
            if len(self.codes) != 2:
                raise ValueError("须给出状态 2 与 3 的量程码")
            for code in self.codes:
                _integer(code, "量程码", 0, 12)
        elif self.codes or self.special_range:
            raise ValueError("此分支不使用量程码")
        if k == "ECN":
            _check(self.overflow_at, "溢出阈值", 1.0e-9, 10.0)
        elif self.overflow_at is not None:
            raise ValueError("该分支没有检查电压溢出")
        if k == "ECN" and self.current:
            _check(self.sensitivity, "电流灵敏度", 1.0e-15, 10.0)
        elif self.sensitivity is not None:
            raise ValueError("此分支不用固定电流灵敏度")

    @property
    def widths(self):
        if self.method == "ECN":
            return (5,) * len(self.channel)
        extra = (1, 1) if self.mode == 1 else (1,)
        return (extra if self.method in ("CP", "PSA") else ()) + (max(2, self.mode),)

    @property
    def size(self):
        return sum(self.widths)

    @property
    def labels(self):
        return tuple({"E": "电位", "I": "电流", "U": "电压"}[c] for c in self.channel)

    @property
    def kinds(self):
        return tuple({"E": "V", "I": "t", "U": "U"}[c] for c in self.channel)

    @property
    def current(self):
        return "I" in self.channel

    @property
    def charge(self):
        return self.method == "ECN" and self.current

    @property
    def extras(self):
        if self.method in ("CP", "PSA"):
            return ["状态字节", "附带字节"] if self.mode == 1 else ["状态字节"]
        if self.method == "ECN" and self.current:
            return ["方向设置前电流 / A"] + (
                ["电流通道溢出", "电压通道溢出"] if self.channel == "IU" else []
            )
        return []

    def validate_prefix(self, tag):
        if self.method in ("CP", "PSA") and tag == 0x63:
            raise ValueError("收到 0x63 标记，此字节不作为数据点")
        if self.method == "CP" and tag not in ((2, 3) if self.current else (0, 1)):
            raise ValueError("CP 状态与预期通道不一致，需分段核实")

    def sample(self, raw, index, charge):
        if len(raw) != self.size:
            raise ValueError("采样点不完整")
        self.validate_prefix(raw[0])
        div = self.divider if self.method == "ISTEP" else single(self.divider)

        def calibrate(count, span, zero, gain):
            dv = offset_voltage(count, div, span, single(zero))
            return single(dv / single(gain))

        body = raw[-max(2, self.mode) * len(self.channel) :]
        n = word(body[: max(2, self.mode)])
        v = calibrate(n, self.full_scale, self.adc_zero, self.adc_gain)
        ns = (n,)
        vs = (v,)
        extra = tuple(raw[: -len(body)])
        code = sens = q = over = None
        if self.method == "ECN":
            over = abs(v) > single(self.overflow_at)
        if self.current:
            if self.method == "CP":
                code = self.codes[raw[0] - 2]
                sens = range_base(code, self.special_range)
            else:
                sens = single(self.sensitivity)
            i = single((-v if self.method == "CP" or self.channel == "IU" else v) * sens)
            values = (i if self.positive == "cathodic" else -i,)
            if self.charge:
                extra = (i,)
                q = single(charge + i * single(self.interval))
            if self.channel == "IU":
                n2 = word(body[5:])
                v2 = calibrate(n2, self.second_scale, self.second_zero, self.second_gain)
                over2 = abs(v2) > single(self.overflow_at)
                ns += (n2,)
                vs += (v2,)
                extra += (over, over2)
                over = over or over2
                values += (single(-v2 / self.amplification),)
        else:
            values = (single(-v / self.amplification),)
        return Packet(index, ns, vs, values, sens, code, over, q, extra)


# CHI660E 21.02, CP 713 radio 204/205. The latter adds five to the
# external-voltage wire mode at 0x7524DF. Conversion widths are identical.
CP_CONTROL_MODES = (16, 18, 19)
CP_AUX_MODES = (11, 13, 14, *CP_CONTROL_MODES)
CONTROL_CURRENT = "控制电流监视 / A"


def cp_primary_mode(mode):
    if mode in CP_CONTROL_MODES:
        return mode - 15
    return mode - 10 if mode in CP_AUX_MODES else mode


@dataclass(frozen=True, kw_only=True)
class PairedPotential(Potential):
    """CP packs one tag, electrode potential and a separately calibrated monitor."""

    wire_mode: int
    aux_zero: float
    aux_gain: float

    def __post_init__(self):
        super().__post_init__()
        if (
            self.method != "CP"
            or self.channel != "E"
            or self.wire_mode not in CP_AUX_MODES
            or cp_primary_mode(self.wire_mode) != self.mode
            or self.full_scale != 10.0
            or self.amplification != 1
        ):
            raise ValueError("CP 双路标定或模式不匹配")
        _check(self.aux_zero, "辅助 ADC 零点", -10.0, 10.0)
        _check(self.aux_gain, "辅助 ADC 增益", 1e-6, 1e6)

    @cached_property
    def primary(self):
        return Potential(**{f.name: getattr(self, f.name) for f in fields(Potential)})

    @property
    def widths(self):
        return (*self.primary.widths, max(2, self.mode))

    def sample(self, raw, index, charge):
        if len(raw) != self.size:
            raise ValueError("缺少 CP 电极电位或辅助读数")
        pt = self.primary.sample(raw[: self.primary.size], index, charge)
        n = word(raw[self.primary.size :])
        if int.from_bytes(raw[self.primary.size :], "little") > 65535 * self.divider:
            raise ValueError("CP 辅助原码超出 ADC 累加范围")
        v = single(
            offset_voltage(n, single(self.divider), self.full_scale, single(self.aux_zero))
            / single(self.aux_gain)
        )
        # 0x753294..0x7532d2 inverts both auxiliary inputs. 0x75340d
        # reports the mode-205 value in A without another range multiplier.
        # The value at 0x753839 is not the programmed current.
        return replace(pt, counts=pt.counts + (n,), volts=pt.volts + (v,), values=pt.values + (-v,))
