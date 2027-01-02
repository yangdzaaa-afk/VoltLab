"""ACV and SHACV encoders for the 660E, independent of the connected load."""

import math
from dataclasses import dataclass
from hashlib import sha256
from struct import pack

from ..calibration import DAC_SPANS
from ..decoders.adc import single
from ..decoders.scan_axis import intervals
from ..ocpt import Timing, _clock
from ..requests import packet
from . import current_bias, dac
from .common import Program, _finish, _setup, input_setup

QUERY = packet(67)
PROFILE = packet(63)
LENGTH = {"ACV": 500, "SHACV": 1000}


@dataclass(frozen=True)
class Parameters:
    method: str
    start: float
    stop: float
    step: float
    amplitude: float
    frequency: float
    period: float
    code: int
    automatic: bool = False
    bias: str = "off"


@dataclass(frozen=True, kw_only=True)
class Scan(Program):
    parameters: Parameters
    band: int
    n: int
    effective: float
    range_frequency: float
    groups: int
    cycles: int
    ratio: float

    @property
    def compensated(self):
        return current_bias.sine_enabled(self.parameters.bias, self.parameters.frequency)

    @property
    def feedback(self):
        return self.parameters.automatic or self.compensated

    @property
    def quiet_code(self):
        p = self.parameters
        return 5 if p.automatic and p.method == "ACV" else p.code

    @property
    def signed_amplitude(self):
        p = self.parameters
        return single(p.amplitude if p.stop > p.start else -p.amplitude)

    @property
    def identifier(self):
        return int(self.n + 10000 * self.signed_amplitude + single(0.1)) & 65535

    @property
    def initial(self):
        high = int.from_bytes(self.request[6:8], "little")
        return (high - 32768) * 10 * dac.scale(self.ratio) / 32767

    def extrema(self, peak):
        # Slot 4 is coarse for the startup test; slot 24 carries its fine trim.
        unit = 10 * dac.scale(self.ratio) / (32767 * 65536)
        first = self.initial + int.from_bytes(self.request[8:10], "little") * unit
        rise = int.from_bytes(self.request[10:14], "little", signed=True)
        last = first + rise * unit * self.timing.count
        p = self.parameters
        excursion = max(p.amplitude, peak)
        return (
            min(self.initial, first, last, p.start, p.stop) - excursion,
            max(self.initial, first, last, p.start, p.stop) + excursion,
        )


# 21.02 primary filter, secondary cutoff and front-end gain each have
# different breakpoints. Express boundaries in terms of the input float32.
_FILTER = (
    0.10002300888299942,
    1.000230073928833,
    10.002303123474121,
    100.02303314208984,
    1000.230224609375,
)
_GAINS = (
    (),
    (),
    (),
    # 0x7c6b07 tests the adjusted frequency > 9999, not the requested Hz.
    (9999.0009765625,),
    (999.0000610351562, 9999.0009765625),
    (999.0000610351562, 9999.0009765625),
    (9.99000072479248, 999.0000610351562, 9999.0009765625),
    (0.9990000128746033, 9.99000072479248, 999.0000610351562),
    (0.9990000128746033, 0.9990000128746033, 99.9000015258789),
    (0, 0.9990000128746033, 99.9000015258789),
    (0, 0, 99.9000015258789),
    (0, 0, 0),
)


def _initial(p, frequency, high):
    code, automatic = p.code, p.automatic
    f = frequency
    secondary = 6 - sum(f >= edge for edge in _FILTER)
    slow = secondary if secondary != 4 else 3
    pole = 6 if f <= single(0.1) else 5 if f <= 1 else 3 if f <= 100 else 2 if f <= 1000 else 1
    width = 0 if automatic or secondary == 1 else max(0, min(6, secondary + 5 - min(code, 9)))
    setup = input_setup(code, _setup(slow, 32768, width, pole, second_filter=secondary))
    if (code == 8 and f >= 999.9998168945312) or (code == 7 and f >= 9999.9970703125):
        setup[2] = (packet(0, code - 1), 18)
        setup[3] = (packet(8, 0, 0, 1), 5)
    if automatic:
        setup[6] = (packet(145, 1), 0)
        if p.method == "ACV":
            # 21.02: ACV overrides the initial relay, SHACV keeps it.
            setup[2] = (packet(0, 5), 18)
            setup[3] = (packet(8, 0, 1, 1) if code == 12 else setup[3][0], 5)
            setup[5] = (packet(43, 0), 0)
    setup[10] = (packet(4, high), 2)
    if not automatic and secondary == 6 and code >= 5:
        setup[14] = (setup[14][0], 100)
    return setup


def _relay(code, frequency):
    shift = sum(frequency >= edge for edge in _GAINS[code - 1]) if code else 0
    relay = code - shift
    gain = relay + (0, 64, 96, 112)[shift]
    index = 9 - sum(frequency > x for x in (1, 10, 100, 1000))
    return gain, max(0, min(6, index - relay))


def band_for(amp):
    # 0x763e50. In the uncovered interval the selector retains a
    # previous setting. Do not inherit state from a prior experiment.
    amp = single(amp)
    if amp < 0.0089:
        return 5
    if amp < 0.044:
        return 4
    if amp < 0.045:
        raise ValueError("该交流振幅落在原厂未选择独立 DAC 档位的区间")
    return 3 if amp < 0.089 else 2


def encode(p, ratio=1.0):
    if (
        p.method not in LENGTH
        or type(p.automatic) is not bool
        or type(p.code) is not int
        or not 1 <= p.code <= 12
        or not 0.1 <= p.frequency <= (10000 if p.method == "ACV" else 5000)
        or not 0.001 <= p.amplitude <= 0.5
        or not 0.1 <= p.period <= 50
    ):
        raise ValueError("请核对交流频率、振幅、周期和灵敏度")
    count = intervals(p.method, p.start, p.stop, p.step)
    # 21.02 (0x703d45) stores the subtraction as binary32 first.
    if abs(single(single(p.stop) - single(p.start))) < 0.01:
        raise ValueError("交流扫描按原厂单精度计算的电位跨度小于 10 mV")
    if count < 2 or max(abs(p.start), abs(p.stop)) + p.amplitude > 10:
        raise ValueError("交流扫描需两个完整台阶，叠加振幅后电位不超过 ±10 V")
    if (p.period - 0.1) * p.frequency < 1 - 1e-10:
        raise ValueError("交流周期至少需要 100 ms 加一个完整的交流周期，不自动延长")
    f = single(p.frequency)
    band = band_for(p.amplitude)
    n = LENGTH[p.method] * (10 if f <= 10 else 1)
    dt = single(1 / f / n)
    r, scale, factor = _clock(dt)
    high, fine = dac.bias(p.start, ratio)
    setup = _initial(p, f, high)
    # The frequency used for the gain/averaging decision can change after
    # integer timer conversion. Keep both requested and actual frequency.
    hz = single(1e8 / int(dt * 1e8 + single(0.01)) / n)
    if single(abs(single(hz - f)) / f) > 0.01:
        f = float(int(hz + single(0.01)))
    gain, anti = _relay(3 if p.automatic else p.code, f)
    setup = (
        *setup[:17],
        (packet(74, band), 3),
        (QUERY, 0),
        *setup[17:],
        *(() if p.automatic else ((PROFILE, 0),)),
        (packet(120, gain), 5),
        (packet(117, anti), 115),
    )
    slow = f <= 5.001
    groups = n // (2 if slow else 5)
    cycles = min(65535 // groups, max(1, int((single(p.period) - single(0.05)) * f)))
    skip = int(cycles > 20)
    average = cycles - skip
    up = p.stop > p.start
    w = [0] * 37
    w[:5] = [32768, high, fine, *dac.increment(p.step if up else -p.step, ratio)]
    w[7:12] = [gain & 15, int(bool(gain & 16)), r, scale, factor or 0]
    w[13] = int(current_bias.sine_enabled(p.bias, p.frequency))
    w[15] = count
    w[17:19] = [n, average * groups]
    w[19:22] = [int(p.automatic), skip, 1]
    w[23:26] = [1, cycles, int(up)]
    quarter = 1250 if n > 1000 else 125
    w[29:36] = [quarter, 2 * quarter, 3 * quarter, 4 * quarter, 258 if slow else 517, 1, groups]
    timing = Timing(single(p.period), count, int(p.automatic), r, scale, factor, average, 0)
    actual = 1e8 / ((65536 - r) * (12 if scale else 1) * n)
    scan = Scan(
        timing,
        setup,
        packet(24, *w),
        ((packet(11, 32768), 2), *_finish()),
        reads=6,
        parameters=p,
        n=n,
        band=band,
        effective=actual,
        range_frequency=f,
        groups=groups,
        cycles=cycles,
        ratio=ratio,
    )
    if max(map(abs, scan.extrema(0))) > 10:
        raise ValueError("交流输出编码超出电位范围")
    return scan


@dataclass(frozen=True)
class Wave:
    tables: tuple
    digest: str
    peak: float
    factor: float


def waveform(scan, factor):
    """Use the calibration pair of the actual AC band, not the DC ratio."""
    if type(factor) not in (float, int) or not 0.9 <= factor <= 1.1 or single(factor) != factor:
        raise ValueError("缺少所选交流输出档的有效校准系数")
    unit = single(single(DAC_SPANS[scan.band - 2]) * factor) / 32768
    amp = scan.signed_amplitude
    pi = single(math.pi)
    n = scan.n
    values = tuple(
        int(single(single(math.sin(single(j / n * 2 * pi))) * amp) / unit + 32768.001)
        for j in range(n + 100)
    )
    peak = max(32768 - min(values), max(values) - 32768) * unit
    if (
        min(values) < 0
        or max(values) > 65535
        or min(values) != int(32768.001 - abs(amp) / unit)
        or max(values) != int(32768.001 + abs(amp) / unit)
        or abs(peak - abs(amp)) > unit * 1.01
    ):
        raise ValueError("交流波形超出本档输出能力")
    key = scan.identifier
    tables = (
        (packet(23, n + 100, 0, key), pack(f"<{n + 100}H", *values)),
        (packet(23, 4, 32766, key), pack("<4H", *([32768] * 4))),
    )
    return Wave(
        tables, sha256(b"".join(request + data for request, data in tables)).hexdigest(), peak, factor
    )


def bound_wave(scan, record, envelope):
    from ..calibration import checked_record

    selected = checked_record(record)["dac"][scan.band - 2]
    if not selected["valid"] or selected["band"] != scan.band:
        raise ValueError("本机交流输出校准无效，未按理想系数替换")
    wave = waveform(scan, selected["factor"])
    lo, hi = scan.extrema(wave.peak)
    if not max(-10, envelope["minPotentialV"]) <= lo < hi <= min(10, envelope["maxPotentialV"]):
        raise ValueError("交流波峰或波谷超出已确认的电位范围")
    return wave
