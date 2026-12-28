"""Two high-frequency decades on a 660E with its external leads detached.

The range selector in this IMP branch is one-based. The synthesizer, timer,
voltage amplifier and filter change at a decade boundary. Do not substitute
the IMPE clock or the fixed-frequency pilot for this fixed-range branch.
"""

from dataclasses import dataclass
from functools import lru_cache

from ..decoders.adc import single
from ..ocpt_run import _packet
from . import dac, spectral
from .common import SENSITIVITY, _finish, _setup

# (lower limit Hz, upper limit Hz, points per decade)
BANDS = (
    (2000, 5000, 10),
    (1200, 8000, 5),
    (1200, 8000, 10),
    (8000, 13000, 10),
    (12000, 80000, 10),
    (1200, 80000, 5),
    (1200, 80000, 10),
)
CLOCK = 50_000_000
MODULUS = 1 << 28
FILTERS = ((_packet(116, 6), 5), (_packet(118, 0), 100))
LOW = ((_packet(9, 1, 1), 5), *FILTERS)
HIGH = (*FILTERS, (_packet(9, 0, 0), 5))


def timer(f):
    """7323C0. Minimize relative bin mismatch, with the earlier timer on ties."""

    def mismatch(t):
        cycles = single(single(t / CLOCK) * spectral.N * f)
        n = int(cycles)
        return min(abs(single(cycles / k) - 1.0) for k in (n, n + 1))

    return min(range(100, 255), key=mismatch)


@dataclass(frozen=True)
class Tone:
    frequency: float
    word: int
    ticks: int
    high: bool

    def setting(self):
        return (
            self.frequency,
            single(self.ticks / CLOCK),
            spectral.DIVISOR,
            SENSITIVITY,
            10.0 if self.high else 100.0,
        )

    def request(self):
        hi, lo = divmod(self.word, 16384)
        return _packet(
            99,
            0,
            0,
            1,
            lo,
            hi,
            28 if self.high else 289,
            int(self.high),
            spectral.N,
            65486 if self.high else 65516,
            0,
            1,
            2,
            1,
            spectral.DIVISOR,
            self.ticks,
            65536 - self.ticks * 2,
            0,
        )


@lru_cache(maxsize=len(BANDS))
def tones(low, high, density):
    if (low, high, density) not in BANDS:
        raise ValueError("请核对已验证的阻抗频段和密度")
    result = []
    for scale in (10_000, 1000):
        for j in reversed(range(density)):
            # 21.02 selects the nearest frequency on its initial 2048-bin
            # grid; the 28-bit synthesizer then quantizes this a second time.
            nominal = single(scale * single(10 ** (j / density)))
            candidate = int(nominal * spectral.N / (10 * scale) + 0.5)
            if candidate == 1003:
                candidate += 1
            f0 = single(candidate * (10 * scale) / spectral.N)
            if not 0.99 * low <= f0 <= 1.01 * high:
                continue
            word = int(f0 * MODULUS / CLOCK + 0.001)
            f = single(word * CLOCK / MODULUS)
            result.append(Tone(f, word, timer(f), scale == 10_000))
    return tuple(result)


@dataclass(frozen=True)
class Sweep:
    low: int
    high: int
    density: int
    method = "IMP"
    interval = 1.0
    mv = 0
    sensitivity = SENSITIVITY
    range_code = 4
    pulse = False
    mode = "fft24"

    @property
    def tones(self):
        return tones(self.low, self.high, self.density)

    @property
    def count(self):
        return len(self.tones)

    def from_adc(self, rows):
        if [(r["channel"], r["span"]) for r in rows] != [(1, 10.0), (1, 2.5), (2, 10.0), (2, 2.5)]:
            raise ValueError("阻抗测试需核对两档满量程和两路 ADC 标定")
        return self.channel(rows[0], rows[2], rows[1], rows[3])

    def channel(self, current, voltage, narrow_i, narrow_v):
        return Input(
            self.method,
            self.count,
            self.low,
            self.high,
            self.density,
            current["zero"],
            current["gain"],
            voltage["zero"],
            voltage["gain"],
            narrow_i["zero"],
            narrow_i["gain"],
            narrow_v["zero"],
            narrow_v["gain"],
        )

    def positions(self):
        return (t.frequency for t in self.tones)

    def setup(self, ratio):
        base = list(_setup(1, 32768, 0))
        base[2] = (_packet(0, 3), 18)
        high = self.tones[0].high
        bw = 1 if high else 2
        fc = (_packet(6, 1, bw, 1), 100)
        return (
            *base[:17],
            *base[9:11],
            (_packet(120, 3), 5),
            (_packet(117, bw), 115),
            fc,
            fc,
            (spectral.ZERO, 2),
            *(HIGH if high else LOW),
        )

    def steps(self, index, x, ratio):
        tone = self.tones[index]
        if index and self.tones[index - 1].high != tone.high:
            yield from LOW
        yield _packet(120, 67 if tone.high else 4), 5
        yield _packet(117, 1), 115
        yield from FILTERS
        yield _packet(5, 32768, 1), 2
        yield _packet(123, 0, 1, int(not tone.high)), 5
        yield tone.request(), 0

    def finish(self):
        end = _finish()
        return (
            (spectral.ZERO, 2),
            (_packet(1), 17),
            *end[:-1],
            (_packet(98, 0, 0, 1, 5368, 0, 0, 0), 0),
            end[-1],
        )

    def verification(self, ratio):
        dac.scale(ratio)
        return dict(
            ratio=ratio,
            dc=[[32768, 32768] for _ in self.tones],
            clocks=[[t.word, t.ticks] for t in self.tones],
        )


def resolve(settings):
    if (
        set(settings) != {"method", "low", "high", "density"}
        or settings["method"] != "IMP"
        or any(type(settings[k]) is not int for k in ("low", "high", "density"))
    ):
        raise ValueError("请核对内置电阻扫频参数")
    p = Sweep(settings["low"], settings["high"], settings["density"])
    if not 3 <= p.count <= 19:
        raise ValueError("阻抗扫描点数不符")
    return p


@dataclass(frozen=True)
class Input(spectral.WindowInput):
    method: str
    length: int
    low: int
    high: int
    density: int
    adc_zero: float
    adc_gain: float
    second_zero: float
    second_gain: float
    narrow_i_zero: float
    narrow_i_gain: float
    narrow_v_zero: float
    narrow_v_gain: float
    size = spectral.WINDOW_SIZE
    has_pilot = False

    def __post_init__(self):
        p = resolve(dict(method=self.method, low=self.low, high=self.high, density=self.density))
        if type(self.length) is not int or self.length != p.count:
            raise ValueError("扫频点数不符")
        self.check_calibration()

    def coefficients(self):
        return (
            *super().coefficients(),
            dict(zero=self.narrow_i_zero, gain=self.narrow_i_gain),
            dict(zero=self.narrow_v_zero, gain=self.narrow_v_gain),
        )

    def calibration(self, index):
        if tones(self.low, self.high, self.density)[index - 1].high:
            return (2.5, self.narrow_i_zero, self.narrow_i_gain, self.narrow_v_zero, self.narrow_v_gain)
        return super().calibration(index)

    def window(self, index=1):
        from ..decoders.fft_adc import Window

        table = tones(self.low, self.high, self.density)
        span, z1, g1, z2, g2 = self.calibration(index)
        return Window(
            self.method,
            self.mode,
            self.length,
            spectral.N,
            span,
            z1,
            g1,
            span,
            z2,
            g2,
            tuple(t.setting() for t in table),
        )
