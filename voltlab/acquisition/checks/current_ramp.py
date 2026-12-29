"""Current-ramp schedule and terminal sample on a recorded 660E stream.

The original 21.02 controller builds the thresholds *after* selecting the
input amplifier. The calibration therefore belongs to that selected span.
No serial calls or access to the instrument are provided here.
"""

from dataclasses import dataclass

from ..decoders.adc import single
from ..decoders.potential_adc import Potential
from ..ocpt import Timing, _clock
from ..ocpt_run import _packet
from . import galvanostatic as g


def input_range(low, high):
    if (
        not g._finite(low)
        or not g._finite(high)
        or not -10 <= low < high <= 10
        or single(low) >= single(high)
    ):
        raise ValueError("电位上下限无效")
    peak = max(abs(single(low)), abs(single(high)))
    for threshold, span, amp in ((0.095, 10, 100), (0.22, 2.5, 10), (0.95, 10, 10), (2.2, 2.5, 1)):
        if peak <= threshold:
            return span, amp
    return 10, 1


def thresholds(spec, low, high):
    words = []
    for v in (low, high):
        z = single(
            single(single(-v * spec.amplification) * single(spec.adc_gain)) + single(spec.adc_zero)
        )
        z = single(max(-9.999, min(9.999, z)))
        code = int(single(single(z * 32768 / spec.full_scale + 32768) * spec.divider))
        if not 0 <= code <= 0xFFFFFFFF:
            raise ValueError("标定后电位限值无效")
        words.extend((code % 65536, code >> 16))
    return words


def sample_mode(dt, *, fast=1):
    # +1E48, +1E40, +181C for the 660E at the high-speed link.
    if dt < single(single(0.00199999) / 6):
        if fast == 1 and dt >= single(single(0.0012499) / 6):
            return 2, 1
        return 1, fast
    divider = single((dt - 3 * single(0.0001)) / single(0.000002))
    if divider <= 255:
        return 3, int(divider)
    return 4, min(65535, int(single((dt - 4 * single(0.0001)) / single(0.000002))))


def schedule(start_ma, end_ma, rate, sample_us):
    if any(not g._finite(x) or abs(x) > 400 for x in (start_ma, end_ma)) or abs(start_ma - end_ma) < 1e-6:
        raise ValueError("请核对斜坡起止电流，至少相差 1 nA")
    if not g._finite(rate) or not 1e-7 <= rate <= 100:
        raise ValueError("扫描速率应为 10⁻⁷ 至 100 mA/s")
    if type(sample_us) is not int or not 100 <= sample_us <= 32000000:
        raise ValueError("记录间隔须为 100 µs 至 32 s 的整微秒数")
    a, b = single(start_ma / 1000), single(end_ma / 1000)
    duration = single(abs(a - b) / single(rate / 1000))
    dt = single(sample_us / 1e6)
    if not duration or duration / dt >= 2**32:
        raise ValueError("原厂单精度下电流差为零或请求读数过多")
    n = int(duration / dt + single(0.001))
    if n < 10:
        raise ValueError("原厂斜坡至少需要 10 个读数，请缩短记录间隔")
    while n > 65535:
        dt *= 2
        n = int(duration / dt + single(0.001))
    if dt > 32:
        raise ValueError("自动调整后的记录间隔超过 32 s")
    mode, divider = sample_mode(dt)
    return Timing(dt, n, mode, *_clock(dt), divider, 0)


@dataclass(frozen=True)
class Ramp:
    start_ma: float
    end_ma: float
    rate: float
    sample_us: int
    anodic: bool
    low: float
    high: float
    span: float
    amp: int
    timing: Timing
    code: int
    initial: int
    increment: int
    setup: tuple
    finish: tuple
    method = "CPCR"

    @property
    def count(self):
        return self.timing.count

    def channel(self, coeff):
        if coeff.get("span") != self.span or coeff.get("channel") != 1:
            raise ValueError("请选择所需满标度对应的第一通道标定")
        t = self.timing
        return Potential(
            "CPCR",
            t.mode,
            self.count,
            self.span,
            coeff["zero"],
            coeff["gain"],
            t.interval,
            divider=t.low,
            amplification=self.amp,
        )

    def request(self, coeff):
        t = self.timing
        w = [0] * 37
        w[:2] = [self.initial, 32768]
        w[3:5] = [self.increment % 65536, self.increment >> 16]
        w[7] = self.code
        w[9:12] = [t.reload, t.prescale, t.factor or 0]
        w[15:22] = [self.count, 0, 1, 1, t.mode, 0, t.low]
        w[24:26] = [2, int(self.start_ma < self.end_ma)]
        w[32:36] = thresholds(self.channel(coeff), self.low, self.high)
        return _packet(68, *w)

    def decode(self, raw, coeff):
        spec = self.channel(coeff)
        size = spec.size
        if not isinstance(raw, bytes) or len(raw) % size or len(raw) > size * self.count:
            raise ValueError("CPCR 存在残帧或多余数据")
        out = []
        for i in range(0, len(raw), size):
            data = raw[i : i + size]
            n = i // size + 1
            v = g.voltage(spec, data, n)
            # 0x755AFA tests the remaining count before checking the limits.
            reason = (
                "end" if n == self.count else "high" if v > self.high else "low" if v < self.low else ""
            )
            value = g.Reading(
                n, single(n * spec.interval), v, int.from_bytes(data, "little"), 1, 1, reason
            )
            if reason:
                if i + size != len(raw):
                    raise ValueError("CPCR 越限读数后还有数据，需单独核对")
                return g.Series(tuple(out), value, "complete" if reason == "end" else "limit")
            out.append(value)
        return g.Series(tuple(out), None, "partial")


def ramp(start_ma, end_ma, rate, sample_us, *, low=-1.0, high=1.0, anodic=True):
    if type(anodic) != bool:
        raise ValueError("需指定电流正方向")
    t = schedule(start_ma, end_ma, rate, sample_us)
    span, amp = input_range(low, high)
    a, b = single(start_ma / 1000), single(end_ma / 1000)
    peak = max(abs(a), abs(b))
    code, level = g.range_setting(peak)
    sign = 1 if anodic else -1
    va, vb = single(sign * a / peak * level), single(sign * b / peak * level)
    initial = g.dac(va)
    g.dac(vb)
    delta = single((vb - va) / t.count)
    increment = int(delta / single(0.0001) * 65536 + (2**32 if delta < 0 else 0))
    if increment in (0, 0xFFFFFFFF):
        raise ValueError("扫描增量低于当前量程可分辨范围")
    base = g.prepare_us(sample_us, peak)
    setup = (
        *base,
        (_packet(48), 0),
        (_packet(8, 0, int(amp == 100), int(amp >= 10)), 5),
        (_packet(9, int(span == 10), 1), 5),
        base[0],
        (_packet(40, code), 0),
        (_packet(3, initial), 2),
        base[10],
    )
    tail = g.finish()
    return Ramp(
        start_ma,
        end_ma,
        rate,
        sample_us,
        anodic,
        single(low),
        single(high),
        span,
        amp,
        t,
        code,
        initial,
        increment,
        setup,
        (*tail[:2], (_packet(47), 0), *tail[2:]),
    )
