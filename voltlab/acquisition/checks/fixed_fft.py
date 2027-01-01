"""21.02 single-frequency receivers shared by IMPE and IMPT.

The generator, ADC pair, analogue selectors and anti-alias filter have
different crossover rules. The fixed-frequency paths do not use the IMP
logarithmic sweep grid.
"""

from dataclasses import dataclass
from functools import lru_cache

from ..decoders.adc import single
from ..ocpt_run import _packet
from . import fft_clock, imp_range


@dataclass(frozen=True)
class Receiver:
    requested: float
    frequency: float
    word: int
    ticks: int
    interleaved: bool
    narrow: bool
    fast: bool

    @property
    def n(self):
        return 1024 if self.interleaved else 2048

    @property
    def span(self):
        return 2.5 if self.narrow else 10.0

    @property
    def divider(self):
        return 1 if self.interleaved else 63

    @property
    def size(self):
        return 8 + self.n * 6

    @property
    def period(self):
        return single(self.ticks / fft_clock.CLOCK)

    @property
    def synthesized(self):
        return self.word * fft_clock.CLOCK / fft_clock.MODULUS

    def details(self):
        return dict(synthesizedFrequencyHz=self.synthesized, sampleClockTicks=self.ticks)

    def selector(self, code, *, setup=False):
        return imp_range.fixed_band(self.requested if setup else self.frequency, code)

    def filters(self, code, *, record):
        if self.fast:
            return () if record else ((_packet(116, 6), 5), (_packet(118, 0), 100))
        setting = imp_range.fixed_word(self.frequency, code) & 15
        if self.interleaved:
            return ((_packet(6, 6, max(0, 6 - setting), 2 if record else 1), 100),)
        return ((_packet(6, 6, max(0, (2 if self.narrow else 4) - setting), 0), 100),)

    def request(self, ac, record):
        hi, lo = divmod(self.word, 1 << 14)
        drive = (0, 0, 1, lo, hi, ac.word, ac.coarse, self.n)
        if self.interleaved:
            return _packet(100, *drive, int(record), 1, 45536, 0, 0, 0, 64, 6, 2)
        return _packet(
            99,
            *drive,
            65336 if self.fast else 65486 if self.narrow else 65516,
            0,
            1,
            2,
            int(record),
            self.divider if record else 2,
            self.ticks,
            65536 - 2 * self.ticks,
            0,
        )


@lru_cache(maxsize=128, typed=True)
def receiver(method, frequency):
    if method not in ("IMPE", "IMPT"):
        raise ValueError("请选择定频阻抗方法")
    limit = 100_000 if method == "IMPE" else 1_000_000
    if type(frequency) not in (float, int) or not 100.01 < frequency <= limit:
        raise ValueError(f"{method} 的 FFT 接收频率应高于 100.01 Hz 且不超过 {limit} Hz")
    hz = single(frequency)
    if hz <= 100.01:
        raise ValueError("该频率使用相位积分，不能按定频 FFT 读取")
    if hz <= 1000.01:
        # 75FA4E..75FC4A. The midpoint goes to the lower bin. Preserve
        # the requested label unless the DDS frequency differs by >0.5%.
        ideal = hz * 1024 / 5000
        k = int(ideal) + int(ideal - int(ideal) > 0.5)
        word = int(k * 5000 / 1024 * fft_clock.MODULUS / fft_clock.CLOCK + 0.001)
        actual = single(word * fft_clock.CLOCK / fft_clock.MODULUS)
        selected = actual if abs(single(hz - actual)) / hz > 0.005 else hz
        return Receiver(hz, selected, word, 10000, True, False, False)
    narrow = hz > 10000.01
    fast = hz > 100000.01
    word, actual, ticks = fft_clock.tune(hz, minimum=90 if narrow else 100)
    selected = actual if abs(single(hz - actual)) / hz > 0.005 else hz
    result = Receiver(hz, selected, word, ticks, False, narrow, fast)
    if fast:
        # A DC bin has no neighbours, and a real Nyquist bin has no
        # imaginary component. Neither can supply the requested phase.
        from ..decoders.fft_adc import target

        center, _, _ = target(method, result.n, selected, result.period)
        if center == result.n // 2:
            raise ValueError("该频率落在奈奎斯特频点，不能分辨相位。请另选频率")
    return result
