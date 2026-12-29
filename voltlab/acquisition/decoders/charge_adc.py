"""Charge and SSF point conversion for explicitly resolved offline segments."""

from dataclasses import dataclass

from voltlab.acquisition.decoders.adc import _check, _integer, offset_voltage, single, word
from voltlab.acquisition.decoders.pulse_adc import Packet

CC_WIDTH = {0: 2, 1: 2, 2: 2, 3: 3, 4: 4, 5: 5, 10: 2, 11: 2, 12: 2}
SSF_WIDTH = {"sweep": {1: 2, 2: 2, 4: 4}, "hold": {1: 2, 3: 3, 4: 4}}


def common(s):
    _integer(s.length, "预期点数", 1, 5_000_000)
    if s.full_scale not in (2.5, 10.0):
        raise ValueError("ADC 满标度只识别 2.5 或 10 V")
    _check(s.adc_zero, "ADC 零点", -s.full_scale, s.full_scale)
    _check(s.adc_gain, "ADC 增益", 1e-6, 1e6)
    _check(s.overflow_at, "溢出阈值", 1e-9, 10.0)
    _check(s.interval, "采样间隔", 1.0e-12, 1.0e9)
    _check(s.sensitivity, "灵敏度", 1e-15, 10.0)
    _check(s.divider, "累积除数", 1, 2**32)
    if s.positive not in ("anodic", "cathodic"):
        raise ValueError("需要明确电流符号")


def volts(n, div, span, zero, gain):
    return single(offset_voltage(n, div, span, single(zero)) / single(gain))


@dataclass(frozen=True)
class Charge:
    method: str
    mode: int
    length: int
    full_scale: float
    adc_zero: float
    adc_gain: float
    interval: float
    overflow_at: float
    sensitivity: float
    positive: str
    divider: float = 1
    initial: tuple = ()
    calibration: float | None = None
    tagged: bool = False

    def __post_init__(self):
        if self.method != "CC" or type(self.mode) is not int or self.mode not in CC_WIDTH:
            raise ValueError("未核对的计时电量模式")
        common(self)
        if self.mode not in (3, 4, 5) and self.divider != 1:
            raise ValueError("该计时电量分支没有累积除数")
        if type(self.initial) not in (list, tuple):
            raise ValueError("需要给出初始读数列表")
        object.__setattr__(self, "initial", tuple(self.initial))
        if type(self.tagged) is not bool or (self.tagged and self.mode != 12):
            raise ValueError("仅模式 12 有奇偶标志")
        if self.mode >= 10:
            if len(self.initial) != 2:
                raise ValueError("需要两次初始读数")
            for n in self.initial:
                _integer(n, "初始读数", 0, 65535)
            _check(self.calibration, "电量标定除数", 1.0e-6, 1.0e6)
        elif self.initial or self.calibration is not None:
            raise ValueError("该分支只用电流和时间累积")

    @property
    def widths(self):
        return (CC_WIDTH[self.mode],)

    @property
    def size(self):
        return self.widths[0]

    @property
    def labels(self):
        return ("电量",)

    @property
    def kind(self):
        return "C"

    @property
    def charge(self):
        return True

    @property
    def extras(self):
        return ["本点基线 / V", "信号电压 / V", "奇偶修正触发", "剩余外推点数"]

    def converter(self):
        return Accumulator(self)


class Accumulator:
    """Per-record state. The accumulator precedes the display sign change.

    For tagged data the previous two *displayed* points enter the original
    extrapolation. A correction without that history is deliberately rejected.
    """

    def __init__(self, s):
        self.s = s
        self.g = single(s.calibration or 1.0)
        self.sens = single(s.sensitivity)
        self.base = volts(s.initial[1], 1, s.full_scale, s.adc_zero, s.adc_gain) if s.initial else 0.0
        self.prev = 0.0
        self.offset = 0.0
        self.forecast = 0
        self.history = []

    def __call__(self, raw, index, charge):
        s = self.s
        if len(raw) != s.size:
            raise ValueError("计时电量读数不完整")
        n = word(raw)
        v = volts(n, single(s.divider), s.full_scale, s.adc_zero, s.adc_gain)
        base = self.base
        signal = single(v - base)
        flagged = s.tagged and bool(n & 1)
        if flagged:
            if len(self.history) < 2:
                raise ValueError("奇偶修正缺少两个先前显示点")
            delta = self.sens * single(0.06) / self.g
            charge = single(charge + (-delta if self.prev < 0 else delta))
            self.offset = single(charge + (self.history[-1] - self.history[-2]) / 2)
            self.base = 0.0
            self.forecast = 2
        if s.mode < 10:
            q = single(charge - signal * self.sens * single(s.interval))
        elif self.forecast:
            self.forecast -= 1
            q = single(charge + self.history[-1] - self.history[-2]) if index > 3 else charge
        else:
            q = single(self.offset - signal * self.sens / self.g)
        self.prev = signal
        display = q if s.positive == "cathodic" else -q
        self.history = (self.history + [display])[-2:]
        return Packet(
            index,
            (n,),
            (v,),
            (display,),
            self.sens,
            None,
            abs(signal) > single(s.overflow_at),
            q,
            (base, signal, flagged, self.forecast),
        )


@dataclass(frozen=True)
class SweepStep:
    method: str
    mode: int
    length: int
    full_scale: float
    adc_zero: float
    adc_gain: float
    interval: float
    overflow_at: float
    sensitivity: float
    positive: str
    phase: str
    divider: int = 1
    reads: int = 1
    second_scale: float | None = None
    second_zero: float | None = None
    second_gain: float | None = None

    def __post_init__(self):
        if (
            self.method != "SSF"
            or type(self.phase) is not str
            or self.phase not in SSF_WIDTH
            or type(self.mode) is not int
            or self.mode not in SSF_WIDTH[self.phase]
        ):
            raise ValueError("未核对的扫描阶跃模式")
        common(self)
        _integer(self.divider, "采样计数", 1, 2**32 - 1)
        _integer(self.reads, "读取次数", 1, 65536)
        if self.mode < 3 and self.divider != 1:
            raise ValueError("该分支无累积除数")
        if self.reads > 1 and (self.phase != "sweep" or self.mode not in (2, 4)):
            raise ValueError("仅扫描的指定模式可多次读取")
        if self.dual:
            if self.phase == "sweep" and self.divider % 10:
                raise ValueError("双路扫描的累积计数应为 10 的整数倍")
            if self.mode != 4 or self.second_scale not in (2.5, 10.0):
                raise ValueError("双路扫描阶跃需要模式 4 与第二路满标度")
            _check(self.second_zero, "第二个输入的零点", -self.second_scale, self.second_scale)
            _check(self.second_gain, "第二个输入的增益", 1.0e-6, 1.0e6)
        elif self.second_gain is not None or self.second_zero is not None:
            raise ValueError("未声明第二个输入")
        if self.length * self.size > 128 * 1024 * 1024:
            raise ValueError("接收数据块太大")

    @property
    def dual(self):
        return self.second_scale is not None

    @property
    def widths(self):
        return (SSF_WIDTH[self.phase][self.mode],) * (self.reads * (1 + self.dual))

    @property
    def size(self):
        return SSF_WIDTH[self.phase][self.mode] * self.reads * (1 + self.dual)

    @property
    def labels(self):
        return ("扫描" if self.phase == "sweep" else "阶跃",)

    @property
    def kind(self):
        return "E" if self.phase == "sweep" else "t"

    @property
    def charge(self):
        return self.phase == "hold"

    @property
    def extras(self):
        return ["第二通道反向电压 / V"] if self.dual else []

    def sample(self, raw, index, charge):
        if len(raw) != self.size:
            raise ValueError("扫描阶跃读数不完整")
        w = SSF_WIDTH[self.phase][self.mode]

        def mean(start):
            total = 0.0
            for j in range(start, self.size, w * (1 + self.dual)):
                total = single(total + word(raw[j : j + w]))
            return single(total / self.reads)

        n = mean(0)
        v = volts(n, single(self.divider), self.full_scale, self.adc_zero, self.adc_gain)
        i = single(v * single(self.sensitivity))
        if self.positive == "cathodic":
            i = -i
        q = single(charge + i * single(self.interval)) if self.charge else None
        ns = (n,)
        vs = (v,)
        extra = ()
        if self.dual:
            n2 = mean(w)
            v2 = volts(n2, single(self.divider), self.second_scale, self.second_zero, self.second_gain)
            ns += (n2,)
            vs += (v2,)
            extra = (-v2,)
        return Packet(
            index,
            ns,
            vs,
            (i,),
            single(self.sensitivity),
            None,
            abs(v) > single(self.overflow_at),
            q,
            extra,
        )
