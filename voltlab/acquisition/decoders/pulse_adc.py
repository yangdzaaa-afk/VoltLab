"""Independent pulse, modulation and step-branch receive calculations.

A block is a known, fixed-layout measurement payload. In-run control
transitions (for example sensitivity changes between AC readings) must be
resolved before creating such a block. No serial port or control commands.
"""

from dataclasses import dataclass
from math import sqrt

from voltlab.acquisition.decoders.adc import _check, _integer, range_value, single, word

# Byte components per point keyed by acquisition mode. The auxiliary
# voltage words are retained for IPAD/AC. HMV includes a status byte.
PAIR = {i: (i, i) for i in (3, 4, 5)}
AC = {i: (5, 5, 5, 5, 2, 2) for i in (0, 1)}
WIDTH = {
    "DPV": PAIR,
    "NPV": {i: (i,) for i in PAIR},
    "DNPV": PAIR,
    "SWV": {0: (2, 2), 1: (2, 2), **PAIR},
    "ACV": AC,
    "SHACV": AC,
    "FTACV": {0: (2,), 1: (2,)},
    "HMV": {5: (5, 5, 1)},
    "DPA": {i: (5, 5) for i in (0, 1)},
    "DDPA": {i: (5, 5, 5, 5) for i in (0, 1)},
    "TPA": {i: (5,) for i in (0, 1)},
    "BE": {i: (i,) for i in (3, 4, 5)},
    "STEP": {1: (2,), 3: (3,), 4: (4,)},
    "IPAD": {4: (2, 2, 4)},
}
TIMED = {"DPA", "DDPA", "TPA", "BE", "STEP", "IPAD"}
GROUPS = {
    "SWV": ("差值", "正向", "反向"),
    "DPA": ("差值", "正向", "反向"),
    "DDPA": ("通道 1", "通道 2", "通道 3", "通道 4"),
    "ACV": ("幅值", "同相", "正交"),
    "SHACV": ("幅值", "同相", "正交"),
}


@dataclass(frozen=True, slots=True)
class Packet:
    index: int
    counts: tuple
    volts: tuple
    values: tuple
    sensitivity: float
    code: int | None
    overflow: bool | None
    charge: float | None
    auxiliary: tuple = ()


@dataclass(frozen=True)
class Pulse:
    method: str
    mode: int
    length: int
    full_scale: float
    adc_zero: float
    adc_gain: float
    overflow_at: float
    interval: float
    positive: str
    sensitivity: float | None = None
    divider: float = 1
    pulse: float | None = None
    divisors: tuple = ()
    cycles: int | None = None
    special_range: bool = False
    fixed_code: int | None = None

    def __post_init__(self):
        key = self.method
        if (
            type(key) is not str
            or key not in WIDTH
            or type(self.mode) is not int
            or self.mode not in WIDTH[key]
        ):
            raise ValueError("未核对的脉冲或阶跃采样模式")
        if key == "BE":
            from ..checks.be_history import MAX_WORDS

            _integer(self.length, "预期点数", 1, MAX_WORDS)
        else:
            _integer(self.length, "预期点数", 1, 5_000_000)
        if self.full_scale not in (2.5, 10.0):
            raise ValueError("ADC 满标度只识别 2.5 或 10 V")
        _check(self.adc_zero, "ADC 零点", -self.full_scale, self.full_scale)
        _check(self.adc_gain, "ADC 增益", 1.0e-6, 1.0e6)
        _check(self.overflow_at, "溢出阈值", 1.0e-9, 10.0)
        _check(self.interval, "采样间隔", 1.0e-12, 1.0e9)
        _check(self.divider, "累积除数", 1.0, 2.0**32)
        if self.positive not in ("cathodic", "anodic"):
            raise ValueError("必须明确原始电流方向")
        if key == "FTACV" and self.positive != "cathodic":
            raise ValueError("已核对的 FTACV 读取分支固定采用负号")
        if type(self.special_range) is not bool:
            raise ValueError("附加量程开关应为布尔值")
        if key == "BE":
            if self.fixed_code is not None:
                _integer(self.fixed_code, "固定量程码", 0, 12)
            if self.sensitivity is not None:
                raise ValueError("BE 以量程码换算")
        else:
            _check(self.sensitivity, "电流灵敏度", 1e-15, 10.0)
            if self.special_range or self.fixed_code is not None:
                raise ValueError("当前分支不使用 BE 量程码")
        if key in ("SWV", "STEP") and self.mode < 3 and self.divider != 1:
            raise ValueError("这一模式没有累积除数")
        if key in ("IPAD", "STEP"):
            _integer(self.divider, "采样计数", 1, 2**32 - 1)
        if type(self.divisors) not in (tuple, list):
            raise ValueError("需要各分量累积除数")
        object.__setattr__(self, "divisors", tuple(self.divisors))
        if key in ("DPA", "TPA", "DDPA"):
            if len(self.divisors) != len(self.widths) or self.divider != 1:
                raise ValueError("请分别给出各次采样的累积除数")
            for d in self.divisors:
                _check(d, "分量累积除数", 1, 2**32)
        elif self.divisors:
            raise ValueError("仅计时脉冲使用不同的累积除数")
        if key == "DPV":
            _check(self.pulse, "脉冲幅度", -100, 100)
        elif self.pulse is not None:
            raise ValueError("只有 DPV 在此使用脉冲方向")
        if key in ("ACV", "SHACV"):
            _integer(self.cycles, "相位分组前的计数", 4, 2**31)
        elif self.cycles is not None:
            raise ValueError("本方法没有相位分组")

    @property
    def widths(self):
        spec = WIDTH[self.method][self.mode]
        if self.method == "BE" and self.fixed_code is None:
            return (1,) + spec
        return spec

    @property
    def size(self):
        return sum(self.widths)

    @property
    def labels(self):
        return GROUPS.get(self.method, ("",))

    @property
    def kind(self):
        return "t" if self.method in TIMED else "E"

    @property
    def charge(self):
        return self.method in ("IPAD", "STEP", "BE")

    def offset(self, count, divisor, zero):
        return single((count / divisor - 32768) * self.full_scale / 32768 - zero)

    def sample(self, raw, index, charge):
        if len(raw) != self.size:
            raise ValueError("采样点缺少分量")
        k = self.method
        counts = []
        offset = 0
        for j, w in enumerate(self.widths):
            data = raw[offset : offset + w]
            # 431870 combines five bytes and rounds once. 7C9D00
            # stores float32 on each addition instead.
            counts.append(
                single(int.from_bytes(data, "little"))
                if k in ("ACV", "SHACV") and j in (1, 2, 3)
                else word(data)
            )
            offset += w
        code = self.fixed_code
        if k == "BE" and code is None:
            code = counts.pop(0)
        sens = range_value(code, self.special_range) if code is not None else single(self.sensitivity)
        direction = -1 if self.positive == "cathodic" else 1
        factor = direction * sens
        zero = single(self.adc_zero)
        gain = single(self.adc_gain)
        div = single(self.divider) if k not in ("STEP", "IPAD") else self.divider
        high = single(self.overflow_at)
        aux = ()
        span = self.full_scale

        def scale(count):
            return single((count - 32768) * span / 32768)

        def voltage(count, d):
            v = self.offset(count, d, 0 if k == "DPV" else zero)
            return single(v / gain)

        if k in ("ACV", "SHACV"):
            aux = tuple(map(scale, counts[4:]))
            v = tuple(
                single((c / div / (self.cycles >> 2) - 32768) * span / 32768 / 4) for c in counts[:4]
            )
            u = single(single(v[0] + v[1] - v[2] - v[3]) * factor)
            w = single(single(v[0] - v[1] - v[2] + v[3]) * factor)
            values = (single(sqrt(single(u * u + w * w))), u, w)
            over = None
        elif k == "HMV":
            v = tuple(scale(c / div) for c in counts[:2])
            values = (single((single(factor * v[0]) - single(factor * v[1])) / 2),)
            over = counts[2] != 0
            aux = (counts[2],)
        else:
            if k == "IPAD":
                aux = tuple(map(scale, counts[:2]))
                v = (voltage(counts[2], div),)
            else:
                v = tuple(
                    voltage(c, single(self.divisors[i]) if self.divisors else div)
                    for i, c in enumerate(counts)
                )
            over = any(abs(r) > high for r in v)
            if k == "IPAD":
                over = over or aux[0] > high or aux[1] < -high
            if k == "BE":
                over = None
            if k == "DPV":
                values = (single((v[0] - v[1]) * factor * (-1 if single(self.pulse) < 0 else 1)),)
            elif k == "DNPV":
                values = (single((v[1] - v[0]) * factor),)
            else:
                values = tuple(single(r * factor) for r in v)
                if k in ("SWV", "DPA"):
                    values = (single(values[0] - values[1]),) + values
        q = single(charge + values[0] * single(self.interval)) if self.charge else None
        return Packet(index, tuple(counts), v, values, sens, code, over, q, aux)
