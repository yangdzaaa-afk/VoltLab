"""Incremental receive-only numerical model for selected CHI660E 21.02 branches.

The input starts at an already identified payload boundary. It is not a .bin
archive, a complete USB transfer or an instruction to open an instrument.
Do not substitute an assumed voltage range, averaging count or calibration.
"""

import struct
from dataclasses import dataclass
from math import frexp, isfinite, ldexp

# Number of bytes fetched per physical conversion. Mode 14 is a range
# indicator and one 16-bit reading. Method numbers are a separate namespace.
SCAN = {0: 2, 1: 2, 2: 2, 3: 2, 4: 4, 5: 5, 6: 5, 14: 3, 62: 2}
TIME = {0: 2, 1: 2, 2: 2, 4: 4, 5: 5}
PULSE = {0: 2, 1: 2, 3: 3, 4: 4, 5: 5}
WIDTH = {
    "CV": SCAN,
    "LSV": SCAN,
    "i-t": TIME,
    "OCPT": TIME,
    "CA": PULSE,
    "SCV": {1: 2, 3: 3, 4: 4, 5: 5},
    "TAFEL": {4: 4, 5: 5, 14: 3},
}
FORMAT = struct.Struct("<f")


def single(x):
    return FORMAT.unpack(FORMAT.pack(x))[0]


def _check(value, label, low=-1e12, high=1e12):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
        raise ValueError(f"{label}超出离线解码范围")


def _integer(n, label, start, stop):
    if type(n) is not int or not start <= n <= stop:
        raise ValueError(f"{label}应为 {start} 到 {stop} 的整数")


@dataclass(frozen=True)
class Channel:
    method: str
    mode: int
    length: int
    full_scale: float
    adc_zero: float
    adc_gain: float
    overflow_at: float
    interval: float
    sensitivity: float | None = None
    positive: str | None = None
    divider: float = 1.0
    reads: int = 1
    special_range: bool = False
    step: float | None = None
    rate: float | None = None

    def __post_init__(self):
        if type(self.method) is not str or self.method not in WIDTH:
            raise ValueError("尚未核对这一方法的单通道数据格式")
        if type(self.mode) is not int or self.mode not in WIDTH[self.method]:
            raise ValueError("方法与采样模式不匹配")
        streamed = self.method in ("i-t", "OCPT")
        _integer(self.length, "预期点数", 1, 0xFFFFFFFF if streamed else 5_000_000)
        _integer(self.reads, "每点读取次数", 1, 65536)
        if self.reads != 1 and not (self.method in ("CV", "LSV") and self.mode in (2, 4, 5, 6, 14)):
            raise ValueError("这一采样模式只读一次")
        if not streamed and self.length * self.size > 128 * 1024 * 1024:
            raise ValueError("数据量超过单次离线验证上限")
        if self.full_scale not in (2.5, 10.0):
            raise ValueError("ADC 满标度只识别 2.5 或 10 V")
        _check(self.adc_zero, "ADC 零点", -self.full_scale, self.full_scale)
        _check(self.adc_gain, "ADC 增益", 1e-6, 1e6)
        _check(self.overflow_at, "溢出阈值", 1e-9, 10.0)
        _check(self.interval, "间隔", 1e-12, 1e9)
        _check(self.divider, "累积除数", 1.0, 2.0**32)
        if not self.divided and self.divider != 1:
            raise ValueError("当前采样路径没有累积除数")
        if type(self.special_range) is not bool or (self.special_range and self.mode != 14):
            raise ValueError("附加量程换算仅用于自动量程模式")
        if self.method == "OCPT":
            if self.positive is not None or self.sensitivity is not None:
                raise ValueError("开路电位不使用电流符号和灵敏度")
        else:
            if self.positive not in ("cathodic", "anodic"):
                raise ValueError("必须明确原始电流方向")
            if self.mode == 14:
                if self.sensitivity is not None:
                    raise ValueError("自动量程由每次读数给出")
            else:
                _check(self.sensitivity, "电流灵敏度", 1e-15, 10.0)
        if self.method in ("CV", "LSV"):
            _check(self.step, "电位间隔", 1e-9, 100.0)
            _check(self.rate, "扫速", 1e-10, 1e7)
            if abs(self.step / self.rate - self.interval) > 1e-6 * self.interval:
                raise ValueError("时间间隔与电位间隔除以扫速不符")
        elif self.rate is not None or self.step is not None:
            raise ValueError("该模式的接收换算不使用扫描参数")

    def offset(self, count):
        # Preserve the arithmetic of the existing fixed-range VLT traces.
        value = count / single(self.divider) if self.divided else count
        return single((value - 32768.0) * self.full_scale / 32768.0 - single(self.adc_zero))

    def sample(self, raw, index, charge):
        return decode(self, raw, index, charge)

    @property
    def size(self):
        return WIDTH[self.method][self.mode] * self.reads

    @property
    def divided(self):
        return self.mode in (4, 5, 6) or (self.mode == 3 and self.method in ("CA", "SCV"))


def range_base(code, special=False):
    _integer(code, "量程码", 0, 12)
    return single(10.0**-code if code else 2.0 if special else 1.0)


def range_value(code, special=False):
    value = range_base(code, special)
    return single(value / 10) if special else value


def offset_voltage(count, divisor, span, zero):
    """Use the 64-bit x87 significand until subtracting the offset.

    For a count close to the ADC midpoint, rounding the quotient to binary64
    first can change the final single-precision result by one ULP. Counts,
    divisors and offsets here are already the values stored by the host.
    """
    a, b = count.as_integer_ratio()
    c, d = divisor.as_integer_ratio()
    bits = 64 - frexp(count / divisor)[1]
    denominator = b * c
    rounded, remainder = divmod((a * d) << bits, denominator)
    if 2 * remainder > denominator or (2 * remainder == denominator and rounded % 2):
        rounded += 1
    num, den = span.as_integer_ratio()
    centered = (rounded - (32768 << bits)) * num
    shift = den << (bits + 15)
    z, q = zero.as_integer_ratio()
    # A binary64 detour can round an almost-tie to an exact tie.
    # Reduce the exact power-of-two fraction to binary32 directly.
    value = centered * q - z * shift
    scale = (shift * q).bit_length() - 1
    drop = max(0, abs(value).bit_length() - 24, scale - 149)
    if drop:
        significand, tail = divmod(value, 1 << drop)
        half = 1 << (drop - 1)
        if tail > half or (tail == half and significand % 2):
            significand += 1
        return ldexp(significand, drop - scale)
    return ldexp(value, -scale)


class ExtendedChannel(Channel):
    """21.02 ADC path. Historic Channel recordings retain binary64 offset arithmetic."""

    __slots__ = ()

    def offset(self, count):
        return offset_voltage(
            count, single(self.divider) if self.divided else 1, self.full_scale, single(self.adc_zero)
        )


def word(raw):
    """The original accumulates little-endian bytes with a float store per byte."""
    if not 1 <= len(raw) <= 6:
        raise ValueError("仅支持 1 到 6 字节的读数")
    if len(raw) <= 3:
        return int.from_bytes(raw, "little")
    value = 0.0
    for index, v in enumerate(raw):
        value = single(value + (v << (8 * index)))
    return value


@dataclass(frozen=True, slots=True)
class Point:
    index: int
    adc: float
    volts: float
    value: float
    sensitivity: float | None
    code: int | None
    overflow: bool | None
    charge: float | None


def decode(spec, raw, index, charge=0.0):
    if len(raw) != spec.size:
        raise ValueError("单点字节数不符")
    sens = spec.sensitivity
    code = None
    if spec.mode == 14:
        # Every tuple is consumed. The final value, not the mean, reaches
        # the conversion routine. Reject malformed tags even in earlier tuples.
        width = spec.size // spec.reads
        for k in range(0, len(raw), width):
            code = raw[k]
            sens = range_value(code, spec.special_range)
        count = word(raw[-(width - 1) :])
    elif spec.reads == 1:
        count = word(raw)
    else:
        width = WIDTH[spec.method][spec.mode]
        total = 0.0
        for start in range(0, len(raw), width):
            total = single(total + word(raw[start : start + width]))
        count = single(total / spec.reads)
    adc = single(spec.offset(count) / single(spec.adc_gain))
    if spec.method == "OCPT":
        return Point(index, count, adc, -adc, None, None, None, None)
    over = abs(adc) > single(spec.overflow_at)
    current = single(-adc * single(sens))
    if spec.positive == "anodic":
        current = -current
    if spec.method in ("CV", "LSV"):
        q = single(charge + current * single(spec.step) / single(spec.rate))
    elif spec.method in ("CA", "i-t"):
        q = single(charge + current * single(spec.interval))
    else:
        q = None
    if not isfinite(current) or (q is not None and not isfinite(q)):
        raise ValueError("通道换算超出数值范围")
    return Point(index, count, adc, current, single(sens), code, over, q)


class Receiver:
    """Buffer split conversions and bound a single known payload by its count.

    A completed payload is not an instrument-stop acknowledgement. An invalid
    tag, excess bytes or an interrupted record poisons this run only. No
    guessing of offsets or resynchronization on invalid bytes.
    """

    def __init__(self, channel):
        self.spec = channel
        self.sample = channel.converter() if hasattr(channel, "converter") else channel.sample
        self.pending = bytearray()
        self.count = 0
        self.charge = 0.0
        self.state = "waiting"
        self.detail = ""
        self.overflows = 0
        self.offset = 0

    def feed(self, chunk):
        if self.state not in ("waiting", "receiving"):
            raise RuntimeError("接收已结束，不能追加字节")
        if not isinstance(chunk, (bytes, bytearray, memoryview)):
            raise TypeError("需要字节数据")
        self.pending.extend(chunk)
        step = self.spec.size
        out = []
        offset = 0
        while self.count < self.spec.length and len(self.pending) - offset >= step:
            try:
                p = self.sample(self.pending[offset : offset + step], self.count + 1, self.charge)
            except (ValueError, OverflowError) as exc:
                self.state = "invalid"
                self.detail = f"第 {self.count + 1} 点 · {exc}"
                break
            self.count += 1
            self.charge = p.charge
            self.overflows += bool(p.overflow)
            offset += step
            out.append(p)
        if (
            self.count < self.spec.length
            and offset < len(self.pending)
            and self.state != "invalid"
            and hasattr(self.spec, "validate_prefix")
        ):
            try:
                self.spec.validate_prefix(self.pending[offset])
            except ValueError as exc:
                self.state = "invalid"
                self.detail = f"第 {self.count + 1} 点 · {exc}"
        del self.pending[:offset]
        self.offset += offset
        if self.state == "invalid":
            return out
        if self.count == self.spec.length:
            if self.pending:
                self.state = "excess"
                self.detail = "预期数据之后还有字节，请核查记录边界"
            else:
                self.state = "payload"
                self.detail = "收齐预期字节，未确认仪器结束"
        elif self.pending or self.count:
            self.state = "receiving"
        return out

    def close(self, reason="输入结束"):
        if self.state in ("waiting", "receiving"):
            self.state = "partial"
            self.detail = f"{reason} · {self.count}/{self.spec.length} 点，余 {len(self.pending)} 字节"
        return self.state


def sweep_grid(step, mode):
    step = single(step)
    delta = int(step / 0.0001 + 0.5) * 0.0001
    if delta <= 0:
        raise ValueError("电位间隔小于该分支的可辨范围")
    first = 0.0
    if step > 0.001001:
        first = delta if mode in (0, 1, 54, 62) else int(step * 1000 / 2) / 1000
    return first, delta


def sweep(spec, start, low, high, up):
    """Raw sweep-coordinate column, from resolved acquisition fields, before any RHE or iR."""
    if spec.method not in ("CV", "LSV") or type(up) is not bool:
        raise ValueError("连续扫描坐标设置无效")
    for val in (start, low, high):
        _check(val, "电位", -100.0, 100.0)
    pos, lo, hi, step = map(single, (start, low, high, spec.step))
    if not lo <= pos <= hi or not lo < hi or not step <= hi - lo + 1.0e-6:
        raise ValueError("扫描起点、上下限和步长不匹配")
    first, delta = sweep_grid(step, getattr(spec, "wire_mode", spec.mode))
    pos += first if up else -first
    return SweepAxis(spec.length, pos, lo, hi, up, delta)


class SweepAxis:
    """21.02 advances X after each complete window, before polling for a manual turn."""

    def __init__(self, length, pos, lo, hi, up, delta):
        self.length, self.pos, self.lo, self.hi = length, pos, lo, hi
        self.up, self.delta, self.tol = up, delta, single(1.0e-6)
        self.count, self.segment = 0, 1

    def __iter__(self):
        return self

    def reverse(self):
        self.up = not self.up
        self.segment += 1

    def __next__(self):
        if self.count >= self.length:
            raise StopIteration
        value = single(self.pos)
        self.count += 1
        self.pos += self.delta if self.up else -self.delta
        if self.up and self.pos > self.hi + self.tol:
            self.pos = 2 * self.hi - self.pos
            self.reverse()
        elif not self.up and self.pos < self.lo - self.tol:
            self.pos = 2 * self.lo - self.pos
            self.reverse()
        return value


def timed(spec):
    if spec.method not in ("CA", "OCPT", "i-t", "ECN"):
        raise ValueError("不属于计时数据")
    dt = single(spec.interval)
    pos = 0.0
    for j in range(spec.length):
        pos = single(dt * (j + 1) if spec.method == "CA" else pos + dt)
        yield pos
