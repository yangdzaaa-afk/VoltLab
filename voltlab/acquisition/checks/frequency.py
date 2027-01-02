"""Frequency-domain impedance requests and calibrated windows on a 660E.

The range selector in this IMP branch is one-based. The synthesizer, timer,
voltage amplifier and filter change at a decade boundary. Do not substitute
the IMPE clock or the fixed-frequency pilot for the sweep receiver.
"""

from dataclasses import dataclass, field, replace
from functools import lru_cache
from typing import NamedTuple

from voltlab.data.impedance_bands import density_ok, expand, require_single, sensitivity_codes

from ..decoders.adc import single
from ..ocpt_run import _packet
from . import dac, fft_clock, imp_range, lockin, spectral
from .common import _finish, _setup
from .fft_clock import CLOCK, MODULUS
from .fft_clock import timer as timer

# (lower limit Hz, upper limit Hz, points per decade)
BANDS = (
    (2000, 5000, 10),
    (1200, 8000, 5),
    (1200, 8000, 10),
    (8000, 13000, 10),
    (12000, 80000, 10),
    (1200, 80000, 5),
    (1200, 80000, 10),
    (100, 1000, 5),
    (100, 1000, 10),
    (100, 400, 5),
    (100, 800, 10),
    (100, 5000, 5),
    (100, 8000, 10),
    (100, 80000, 5),
    (100, 80000, 10),
    *lockin.BANDS,
)
# Legacy external diagnostic profiles. Sample acquisition uses the native grid.
EXTERNAL_LOW_BANDS = ((0.1, 100, 5), (1, 1000, 5), (1, 80000, 5))
FILTERS = ((_packet(116, 6), 5), (_packet(118, 0), 100))
LOW = ((_packet(9, 1, 1), 5), *FILTERS)
HIGH = (*FILTERS, (_packet(9, 0, 0), 5))
MID_FILTERS = ((_packet(116, 6), 5), (_packet(118, 1), 100))
MID = ((_packet(9, 1, 1), 5), *MID_FILTERS)
# Nominal FFT bins selected by 21.02, including both ends of the decade.
MID_BINS = {10: (205, 163, 129, 103, 82, 65, 51, 41, 32, 26, 20), 5: (205, 129, 82, 51, 32, 20)}
MID_N = 1024
MID_DIVISOR = 5


class Averaging(NamedTuple):
    high: float | tuple = 1.0
    low: int | tuple = 1
    sub_hz: int = 1
    ten_mhz: int = 1
    one_mhz: int = 1
    hundred_uhz: int = 1
    ten_uhz: int = 1

    @classmethod
    def from_fields(cls, values):
        # The JSON transport represents the immutable tuple as an array.
        if not isinstance(values, (list, tuple)) or len(values) not in (3, len(cls._fields)):
            raise ValueError("阻抗平均设置字段不完整")
        result = cls(*(tuple(v) if isinstance(v, list) else v for v in values))
        result.validate()
        return result

    def validate(self):
        if not all(type(v) in (int, float) and 0.1 <= v <= 4 for v in expand(self.high, 3)):
            raise ValueError("高频平均因子应为 0.1 至 4")
        if (
            not isinstance(self.low, tuple)
            and type(self.low) is not int
            or not all(type(v) in (int, float) and 1 <= v <= 256 for v in expand(self.low, 3))
        ):
            raise ValueError("中频平均设置应为 1 至 256，单值请填整数")
        for band, (n, limit) in enumerate(zip(self[2:], (25, 25, 25, 25, 4), strict=True), 1):
            if type(n) is not int or not 1 <= n <= limit:
                raise ValueError(f"低频第 {band} 档积分周期数应为 1 至 {limit} 的整数")

    def recorded(self, low):
        # Preserve the original three-value VLT shape for an unchanged plan.
        return self[:3] if low >= 0.1 and self[3:] == (1, 1, 1, 1) else self

    def split_at(self, band):
        # Round once per receiver after conversion to binary32. Unlike the
        # 21.02 manual path, do not read the first decade for all three.
        return min(63, int(64 * single(expand(self.high, 3)[band]) + 0.5))

    @property
    def split(self):
        return self.split_at(0)

    @property
    def interleaved(self):
        # 79949B: one nominal 5 kHz FFT window takes 1024/5000 seconds.
        return min(255, int(single(expand(self.low, 3)[0]) / (MID_N * single(1 / 5000)) + 0.5))


@dataclass(frozen=True)
class Tone:
    frequency: float
    word: int
    ticks: int
    high: bool
    interleaved: bool = False
    fast: bool = field(default=False, kw_only=True)
    accumulations: int | None = field(default=None, kw_only=True)
    integrated = False

    @property
    def timeout(self):
        # Include serial transfer and the same margin as a one-second read.
        if not self.interleaved:
            return 2.6
        return 2.6 + max(0, self.divider - MID_DIVISOR) * MID_N / 5000

    @property
    def size(self):
        return self.n * 6

    @property
    def n(self):
        return MID_N if self.interleaved else spectral.N

    @property
    def divider(self):
        return self.accumulations or (MID_DIVISOR if self.interleaved else spectral.DIVISOR)

    @property
    def prescale(self):
        return 10 if self.interleaved and self.frequency < 100 else 1

    @property
    def synthesized(self):
        return self.word * CLOCK / (MODULUS * self.prescale)

    def excitation(self, amplitude_mv):
        ac = spectral.excitation(amplitude_mv, sweep=True, high=self.high)
        # The last interleaved bin can fall below 100 Hz. Its gain follows
        # the low-frequency selector even though its data are still FFT.
        if self.frequency < 100:
            return replace(ac, gain=lockin.excitation(amplitude_mv).gain)
        return ac

    def compensated_peak(self, amplitude_mv):
        # 793805 adjusts the transfer range, not the AC word of slot 99.
        factors = (1, 1.04, 1.11, 1.19, 1.25, 1.39, 1.52, 1.61, 1.79, 1.92)
        stage = sum(self.frequency > j * 100_000 for j in range(1, len(factors)))
        return single(lockin.excitation(amplitude_mv).peak * single(factors[stage]))

    def carrier_band(self, amplitude_mv):
        from .fourier import carrier

        peak = self.compensated_peak(amplitude_mv)
        # This range is set after the preceding frequency. Do not guess a
        # previous state in the unassigned gap of the native selector.
        return 1 if peak > 0.58 else carrier(peak, 1.0)[0]

    def stop_drive(self, amplitude_mv):
        ac = self.excitation(amplitude_mv)
        hi, lo = divmod(self.word, 16384)
        return _packet(98, 0, 0, self.prescale, lo, hi, 0, ac.coarse)

    def setting(self, code=4, amplitude_mv=5):
        return (
            self.frequency,
            single(self.ticks / CLOCK),
            self.divider,
            imp_range.manual_sensitivity(code),
            self.excitation(amplitude_mv).gain,
        )

    def request(self, amplitude_mv=5, *, pilot=False):
        ac = self.excitation(amplitude_mv)
        hi, lo = divmod(self.word, 16384)
        if self.interleaved:
            return _packet(
                100,
                0,
                0,
                self.prescale,
                lo,
                hi,
                ac.word,
                ac.coarse,
                self.n,
                0 if pilot else 1,
                1 if pilot else self.divider,
                65536 - 2 * self.ticks,
                0,
                0,
                0,
                64,
                6,
                2,
            )
        return _packet(
            99,
            0,
            0,
            1,
            lo,
            hi,
            ac.word,
            ac.coarse,
            spectral.N,
            65336 if self.fast else 65486 if self.high else 65516,
            0,
            1,
            2,
            0 if pilot else 1,
            2 if pilot else self.divider,
            self.ticks,
            65536 - self.ticks * 2,
            0,
        )


def band_preview(fields):
    """Reuse the native sweep layout for a segmented design and offline trial."""
    require_single(fields["impedance"])
    auto = fields["auto"] == "on"
    code = sensitivity_codes(fields["sens"])
    if auto and isinstance(code, tuple):
        raise ValueError("自动量程与分段灵敏度不能同时指定")
    return program_tones(
        float(fields["low"]),
        float(fields["high"]),
        fields["ppd"],
        4 if auto else code,
        int(fields.get("lineHz", 50)),
        adaptive=auto and float(fields["low"]) < 100,
    )


def receiver_band(tone):
    if tone.integrated:
        return tone.decade + 3
    return 3 if tone.interleaved else 0 if tone.fast else 1 if tone.high else 2


def selected_code(codes, tone):
    """Use the original receiver, even when the tuned frequency crosses a boundary."""
    return codes[receiver_band(tone)] if isinstance(codes, tuple) else codes


def check_codes(codes):
    if isinstance(codes, tuple):
        if len(codes) != 11:
            raise ValueError("IMP 分段量程需覆盖 11 个频段")
        for code in codes:
            imp_range.manual_sensitivity(code)
    else:
        imp_range.manual_sensitivity(codes)


def mid_tone(bin_):
    freq = bin_ * 5000 / MID_N
    word = int(freq * (10 if freq < 100 else 1) * MODULUS / CLOCK)
    return Tone(freq, word, 10000, False, True)


def supports_grid(low, high, density):
    """Physical sweep grid. Fixture approval belongs to resolve(), not the codec."""
    return (
        type(low) in (int, float)
        and type(high) in (int, float)
        and 0.00001 <= low < high <= 1_000_000
        and low <= 100_000
        and high >= 0.0001
        and density_ok(density)
    )


@lru_cache(maxsize=128, typed=True)
def tones(low, high, density):
    return program_tones(low, high, density, 4)


@lru_cache(maxsize=128, typed=True)
def program_tones(low, high, density, code, line_hz=50, *, adaptive=False, averaging=Averaging()):
    averaging.validate()
    if not supports_grid(low, high, density):
        raise ValueError(
            "IMP 单频扫频低频限 10 µHz 至 100 kHz，高频限 0.1 mHz 至 1 MHz，每十倍频程 1 至 100 点"
        )
    bands = expand(density, 11)
    if low < 0.0001 and bands[-1] == 99:
        # 708217 dispatches 1398 == 99 to a different sweep routine.
        raise ValueError("最低频段每十倍 99 点使用另一原厂扫描模式，当前不支持")
    low, high = single(low), single(high)
    result = []
    # 7952B0, 796C1D. Each 2048-bin receiver first searches its own
    # logarithmic grid. The 28-bit synthesizer then quantizes a second time.
    for band, scale in enumerate((100_000, 10_000, 1000)):
        if not bands[band]:
            continue
        count = averaging.split_at(band)
        if high > scale + 0.0001 and low < 10 * scale - 0.0001:
            for target in fft_clock.split_targets(scale, low, high, bands[band]):
                word, f, ticks = fft_clock.tune(target, fast=scale == 100_000)
                result.append(
                    Tone(
                        f,
                        word,
                        ticks,
                        scale >= 10_000,
                        fast=scale == 100_000,
                        accumulations=count if count != spectral.DIVISOR else None,
                    )
                )
    if bands[3] and high > 100.0001 and low < 999.9999:
        for nominal in fft_clock.decade(100, high, bands[3]):
            ideal = nominal * MID_N / 5000
            tone = mid_tone(int(ideal) + int(ideal - int(ideal) > 0.5))
            # 799C5C continues to bin 20. Keep the 100 Hz endpoint,
            # but do not cross an interior user floor in this receiver.
            if low > 100 and tone.synthesized < low:
                break
            result.append(
                replace(tone, accumulations=averaging.interleaved)
                if averaging.interleaved != MID_DIVISOR
                else tone
            )
    if low < 100:
        result.extend(
            lockin.tones(
                low,
                high,
                bands[4:],
                preceding=bool(result),
                code=code[4:] if isinstance(code, tuple) else code,
                previous_code=selected_code(code, result[-1]) if result else None,
                line_hz=line_hz,
                adaptive=adaptive,
                average=tuple(int(single(v) + 0.9) for v in expand(averaging.low, 3)[1:]),
                sub_hz=averaging.sub_hz,
                lower_cycles=averaging[3:],
            )
        )
    if len(result) < 3:
        if 100 <= low < high <= 1000:
            raise ValueError("下限以上不足三个交织频点，请增大频率范围或每十倍频点数")
        raise ValueError("所选区间不足三个原厂频点，请增大频率范围或每十倍频点数")
    return tuple(result)


@dataclass(frozen=True)
class Sweep:
    low: float
    high: float
    density: int | tuple
    method = "IMP"
    interval = 1.0
    mv: float = 0
    amplitude_mv: float = 5
    automatic: bool = False
    range_code: int | tuple = field(default=4, kw_only=True)
    line_hz: int = field(default=50, kw_only=True)

    averaging: Averaging = field(default=Averaging(), kw_only=True)

    def __post_init__(self):
        if isinstance(self.density, list):
            object.__setattr__(self, "density", tuple(self.density))
        object.__setattr__(self, "averaging", Averaging.from_fields(self.averaging))
        if isinstance(self.range_code, list):
            object.__setattr__(self, "range_code", tuple(self.range_code))
        check_codes(self.range_code)
        if type(self.line_hz) is not int or self.line_hz not in (50, 60):
            raise ValueError("工频仅支持 50 或 60 Hz")
        if self.automatic and self.range_code != 4:
            raise ValueError("扫频自动选档与手动灵敏度不能同时指定")

    @property
    def banded(self):
        return isinstance(self.range_code, tuple)

    def code_for(self, tone):
        return selected_code(self.range_code, tone)

    @property
    def sensitivity(self):
        if self.banded:
            raise ValueError("请按实际接收频段查询灵敏度")
        return imp_range.manual_sensitivity(self.range_code)

    pulse = False
    mode = "fft24"

    @property
    def adaptive(self):
        return self.automatic and self.low < 100

    @property
    def tones(self):
        return program_tones(
            self.low,
            self.high,
            self.density,
            self.range_code,
            self.line_hz,
            adaptive=self.adaptive,
            averaging=self.averaging,
        )

    def clock(self, index, prior):
        tone = self.tones[index]
        return lockin.tracked(tone, index, prior, self.line_hz) if self.adaptive else tone

    @property
    def count(self):
        return len(self.tones)

    def from_adc(self, rows, *, external=False):
        if [(r["channel"], r["span"]) for r in rows] != [(1, 10.0), (1, 2.5), (2, 10.0), (2, 2.5)]:
            raise ValueError("阻抗测试需核对两档满量程和两路 ADC 标定")
        return self.channel(rows[0], rows[2], rows[1], rows[3], external=external)

    def channel(self, current, voltage, narrow_i, narrow_v, *, external=False):
        receiver = TrackingInput if self.adaptive else Input
        return receiver(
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
            external=external,
            code=self.code_for(self.tones[0]) if self.banded else self.range_code,
            manual_codes=self.range_code if self.banded else (),
            line_hz=self.line_hz,
            averaging=self.averaging,
            amplitude_mv=self.amplitude_mv,
        )

    def check_fixture(self, external):
        # Legacy diagnostics have a separate reviewed USB path. A
        # decodable sample grid does not authorize running it there.
        if self.banded:
            raise ValueError("分段灵敏度需使用普通样品采集")
        if self.averaging != Averaging():
            raise ValueError("台架自检不执行自定义阻抗平均设置")
        cfg = dict(method=self.method, low=self.low, high=self.high, density=self.density)
        resolve(cfg, external=external)
        if external and self.low < 100 and (self.low, self.high, self.density) not in EXTERNAL_LOW_BANDS:
            raise ValueError("该低频组合不属于外接台架自检")

    def drive_guard(self):
        """Keep the transfer range separate from the requested sine amplitude."""
        if not self.tones[0].fast:
            return {}
        return dict(
            requestedStartHz=self.high,
            driveGuardV=max(t.compensated_peak(self.amplitude_mv) for t in self.tones if t.fast),
        )

    def excitation_bands(self):
        """Group consecutive native windows by their physical receiver."""
        bands = []
        for tone in self.tones:
            slot = 53 if tone.integrated else 100 if tone.interleaved else 99
            entry = dict(slot=slot, high=tone.high)
            if tone.integrated:
                drive = lockin.excitation(self.amplitude_mv)
                entry.update(voltageGain=drive.gain, waveId=drive.identifier, dacBand=drive.band)
            else:
                ac = tone.excitation(self.amplitude_mv)
                entry.update(voltageGain=ac.gain, excitationWord=ac.word, coarse=ac.coarse)
                if tone.fast:
                    entry.update(
                        dacBand=tone.carrier_band(self.amplitude_mv),
                        compensatedPeakV=tone.compensated_peak(self.amplitude_mv),
                    )
            if bands and bands[-1] == dict(
                entry, firstHz=bands[-1]["firstHz"], lastHz=bands[-1]["lastHz"]
            ):
                bands[-1]["lastHz"] = tone.frequency
            else:
                bands.append(dict(entry, firstHz=tone.frequency, lastHz=tone.frequency))
        return bands

    def positions(self):
        return (t.frequency for t in self.tones)

    def setup(self, ratio):
        base = list(_setup(1, 32768, 0))
        base[2] = (_packet(0, 3), 18)
        base[10] = (_packet(4, dac.bias(self.mv / 1000, ratio)[0]), 2)
        first = self.tones[0]
        bw = 1 if first.high else 3 if first.interleaved else 2
        extra = ()
        init = HIGH if first.high else MID if first.interleaved else LOW
        if self.low < 100:
            extra = (
                (spectral.ZERO, 2),
                (_packet(74, lockin.excitation(self.amplitude_mv).band), 3),
                (lockin.WAVE_QUERY, 0),
            )
        if first.integrated:
            bw = 3 if self.high > 100 else 4 if self.high > 10 else 5 if self.high > 1 else 6
            filters = first.filters
            init = (
                (_packet(9, 1, 1), 5),
                (_packet(98, 0, 0, 1, 0, 0, 0, 0), 0),
                (_packet(9, 1, 1), 5),
                *filters,
            )
        # The initial front end is selected from the requested upper
        # frequency, before 100 kHz is mapped to the last 2048-bin target.
        top = single(self.high) >= 100_000
        # The initial converter bandwidth follows the requested high
        # limit even when its decade is explicitly skipped. At exactly
        # 100 kHz the native receiver selects the special overlap path.
        if top:
            bw = 1 if single(self.high) > 100_000 else 2
        elif single(self.high) > 10000.0001:
            bw = 1
        elif single(self.high) > 1000.0001:
            bw = 2
        if first.fast:
            init = ((_packet(43, 1), 0), *HIGH, (_packet(74, first.carrier_band(self.amplitude_mv)), 3))
        fc = (_packet(6, 1, bw, 1), 100)
        return (
            *base[:17],
            *extra,
            *base[9:11],
            (_packet(120, 34 if top else 3), 5),
            (_packet(117, bw), 115),
            fc,
            fc,
            (spectral.ZERO, 2),
            *init,
        )

    def steps(self, index, x, ratio, *, code=None, retry=False, prior=imp_range.FIRST):
        if self.automatic != (code is not None):
            raise ValueError("自动量程需要上一窗的实际阻抗")
        tone = self.clock(index, prior)
        prior_tone = self.tones[index - 1] if index and not retry else None
        if prior_tone and prior_tone.fast and not tone.fast:
            yield from self.reset_carrier()
        if tone.integrated:
            if prior_tone and prior_tone.high:
                yield _packet(9, 1, 1), 5
            if prior_tone and tone.decade == 2 and getattr(prior_tone, "decade", None) == 1:
                yield from lockin.FILTERS
            yield from tone.steps(
                prior_tone,
                dac.bias(self.mv / 1000, ratio)[0],
                code=code if self.automatic else self.code_for(tone),
                amplitude_mv=self.amplitude_mv,
            )
            return
        if prior_tone and prior_tone.fast:
            if tone.fast:
                yield _packet(74, tone.carrier_band(self.amplitude_mv)), 3
            elif tone.high:
                yield from HIGH
        if prior_tone and prior_tone.high and not tone.high:
            yield from MID if tone.interleaved else LOW
        elif prior_tone and tone.interleaved and not prior_tone.interleaved:
            yield from MID_FILTERS
        if self.automatic:
            yield from imp_range.select(tone, code)
        else:
            yield from imp_range.manual(tone, self.code_for(tone))
        if tone.fast:
            yield _packet(6, 6, 0, 0), 100
        else:
            yield from MID_FILTERS if tone.interleaved else FILTERS
        yield _packet(5, dac.bias(self.mv / 1000, ratio)[0], 1), 2
        yield tone.excitation(self.amplitude_mv).mux, 5
        yield tone.request(self.amplitude_mv), 0

    def reset_carrier(self):
        return (_packet(74, lockin.excitation(self.amplitude_mv).band), 3), (_packet(43, 0), 0)

    def finish(self, last=None):
        end = _finish()
        tail = self.tones[-1 if last is None else last - 1] if last != 0 else None
        stop = ()
        # With no accepted FFT window, the operator may still be in the
        # bias hold. Release before clearing 43 and never set a drive band.
        clear = ((_packet(43, 0), 0),) if last == 0 and self.tones[0].fast else ()
        if tail and tail.fast:
            stop = self.reset_carrier()
            if last in (None, self.count):
                off = (_packet(9, 1, 1), 5)
                stop = (*stop, off, (tail.stop_drive(self.amplitude_mv), 0), off)
        elif tail and tail.interleaved:
            stop = ((tail.stop_drive(self.amplitude_mv), 0), (_packet(9, 1, 1), 5))
        elif tail and not tail.integrated and last in (None, self.count):
            # A split sweep that consumes bin 205 leaves the receiver
            # differently from one cut short inside the same decade.
            scale = 10_000 if tail.high else 1000
            if tail.word == fft_clock.tune(single(205 * 10 * scale / spectral.N))[0]:
                if tail.high and single(self.low) < 9999.9999 and expand(self.density, 11)[2]:
                    stop = LOW
                else:
                    off = (_packet(9, 1, 1), 5)
                    stop = (*((off,) if tail.high else ()), (tail.stop_drive(self.amplitude_mv), 0), off)
        return (
            *stop,
            (spectral.ZERO, 2),
            (_packet(1), 17),
            *clear,
            *end[:-1],
            (_packet(98, 0, 0, 1, 5368, 0, 0, 0), 0),
            end[-1],
        )

    def verification(self, ratio):
        dac.scale(ratio)
        data = dict(
            ratio=ratio,
            dc=[[dac.bias(self.mv / 1000, ratio)[0]] * 2 for _ in self.tones],
            clocks=[[t.word, t.ticks] for t in self.tones],
        )
        if any(t.interleaved for t in self.tones):
            data["prescale"] = [t.prescale for t in self.tones]
        if self.low < 100:
            data["integrations"] = [
                [t.n, t.cycles, t.divider] if t.integrated else None for t in self.tones
            ]
            if self.adaptive:
                data["clock_basis"] = "before-mains-synchronization"
            data["wave_id"] = lockin.excitation(self.amplitude_mv).identifier
        return data


def resolve(settings, *, external=False):
    if (
        set(settings) != {"method", "low", "high", "density"}
        or settings["method"] != "IMP"
        or any(type(settings[k]) is not int for k in ("high", "density"))
        or (
            type(settings["low"]) is not int
            and not (type(settings["low"]) is float and settings["low"] == 0.1)
        )
    ):
        raise ValueError("请核对内置电阻扫频参数")
    p = Sweep(settings["low"], settings["high"], settings["density"])
    if (p.low, p.high, p.density) not in BANDS and not (
        external and fft_clock.supports_sweep(p.low, p.high, p.density)
    ):
        raise ValueError("请核对已验证的阻抗频段和密度")
    if not 3 <= p.count <= (101 if external else 60):
        raise ValueError("阻抗扫描点数不符")
    return p


@dataclass(frozen=True)
class Input(spectral.WindowInput):
    method: str
    length: int
    low: float
    high: float
    density: int | tuple
    adc_zero: float
    adc_gain: float
    second_zero: float
    second_gain: float
    narrow_i_zero: float
    narrow_i_gain: float
    narrow_v_zero: float
    narrow_v_gain: float
    external: bool = False
    code: int = 4
    manual_codes: tuple = field(default=(), kw_only=True)
    line_hz: int = field(default=50, kw_only=True)
    amplitude_mv: float = field(default=5, kw_only=True)
    averaging: Averaging = field(default=Averaging(), kw_only=True)
    has_pilot = False

    @property
    def sensitivity(self):
        return imp_range.manual_sensitivity(self.code)

    def grid(self):
        return program_tones(
            self.low,
            self.high,
            self.density,
            self.manual_codes or self.code,
            self.line_hz,
            averaging=self.averaging,
        )

    def tone(self, index):
        return self.grid()[index - 1]

    def at_gain(self, code, prior):
        return replace(self, code=code)

    @property
    def size(self):
        return self.frame_size(1)

    @property
    def divider(self):
        return self.tone(1).divider

    def frame_size(self, index):
        return self.tone(index).size

    def selected(self, index):
        if not self.manual_codes:
            return self
        code = selected_code(self.manual_codes, self.tone(index))
        return self if self.code == code else replace(self, code=code)

    def _check_index(self, index):
        if type(index) is not int or not 1 <= index <= self.length:
            raise ValueError("阻抗采样点号异常")

    def validate(self, raw, index=1):
        self._check_index(index)
        selected = self.selected(index)
        if selected is not self:
            return selected.validate(raw, index)
        tone = self.tone(index)
        if tone.integrated:
            lockin.validate(
                raw,
                tone,
                self.calibration(index),
                external=self.external,
                limits=self.limits,
                code=self.code,
                voltage_gain=lockin.excitation(self.amplitude_mv).gain,
            )
            return ()
        return super().validate(raw, index)

    def sample(self, raw, index):
        self._check_index(index)
        selected = self.selected(index)
        if selected is not self:
            return selected.sample(raw, index)
        tone = self.tone(index)
        if tone.integrated:
            return lockin.sample(
                raw,
                index,
                tone,
                self.calibration(index),
                external=self.external,
                limits=self.limits,
                code=self.code,
                voltage_gain=lockin.excitation(self.amplitude_mv).gain,
            )
        return super().sample(raw, index)

    def unpack(self, raw, index):
        tone = self.tone(index)
        if tone.interleaved:
            # Each consecutive six bytes holds one sample of I and one of V.
            # Decode a deinterleaved view, retain the untouched wire bytes.
            raw = spectral.split_pairs(raw)
        return raw, tone.n, tone.divider

    def __post_init__(self):
        if isinstance(self.density, list):
            object.__setattr__(self, "density", tuple(self.density))
        object.__setattr__(self, "averaging", Averaging.from_fields(self.averaging))
        # JSON turns the default empty tuple into []. Normalize before the
        # exact planned-vs-received window comparison, including scalar gains.
        if not isinstance(self.manual_codes, (tuple, list)):
            raise ValueError("分频段灵敏度须为序列")
        object.__setattr__(self, "manual_codes", tuple(self.manual_codes))
        if self.manual_codes:
            if not self.external or isinstance(self, TrackingInput):
                raise ValueError("分频段灵敏度仅适用于普通手动扫频")
            check_codes(self.manual_codes)
        if type(self.external) is not bool or self.method != "IMP":
            raise ValueError("阻抗采样路径与方法不符")
        if self.external:
            count = len(self.grid())
        else:
            count = resolve(
                dict(method=self.method, low=self.low, high=self.high, density=self.density)
            ).count
        if type(self.length) is not int or self.length != count:
            raise ValueError("扫频点数不符")
        imp_range.manual_sensitivity(self.code)
        if type(self.line_hz) is not int or self.line_hz not in (50, 60):
            raise ValueError("工频仅支持 50 或 60 Hz")
        if self.code != 4 and not self.external:
            raise ValueError("未核对逐窗灵敏度的阻抗路径")
        self.check_calibration()

    def coefficients(self):
        return (
            *super().coefficients(),
            dict(zero=self.narrow_i_zero, gain=self.narrow_i_gain),
            dict(zero=self.narrow_v_zero, gain=self.narrow_v_gain),
        )

    def calibration(self, index):
        if self.tone(index).high:
            return (2.5, self.narrow_i_zero, self.narrow_i_gain, self.narrow_v_zero, self.narrow_v_gain)
        return super().calibration(index)

    def window(self, index=1):
        from ..decoders.fft_adc import Window

        tone = self.tone(index)
        if tone.integrated:
            raise ValueError("该频点返回相位累加值，没有 FFT 窗")
        span, z1, g1, z2, g2 = self.calibration(index)
        return Window(
            self.method,
            self.mode,
            self.length,
            tone.n,
            span,
            z1,
            g1,
            span,
            z2,
            g2,
            (tone.setting(selected_code(self.manual_codes or self.code, tone), self.amplitude_mv),),
        )


@dataclass(frozen=True)
class TrackingInput(Input):
    """Gain of the last accepted point controls line-frequency synchronization."""

    prior_code: int = field(default=imp_range.FIRST, kw_only=True)

    def grid(self):
        return program_tones(
            self.low, self.high, self.density, 4, self.line_hz, adaptive=True, averaging=self.averaging
        )

    def tone(self, index):
        return lockin.tracked(super().tone(index), index - 1, self.prior_code, self.line_hz)

    def at_gain(self, code, prior):
        return replace(self, code=code, prior_code=prior)


def communication(steps):
    """Compact timings only. Preserve individual samples separately."""
    echoes, phase = [], []
    for index, step in enumerate(steps, 1):
        first = step.get("first_echo")
        if first and len(first) == 3 and step["complete"]:
            echoes.append([index, step["slot"], *(r["ms"] for r in first)])
        if step["slot"] == 53 and step["complete"] and "first_ms" in step:
            phase.append([index, step["first_ms"], step["chunks"], step["ms"]])
    return {"echoes": echoes, "phase": phase}


def validate_communication(data, count, plan):
    if not isinstance(data, dict) or data.keys() != {"echoes", "phase"}:
        raise ValueError("扫频通信记录字段不符")
    for key, size in (("echoes", 5), ("phase", 4)):
        rows = data[key]
        prev = 0
        if not isinstance(rows, list) or len(rows) > 1024:
            raise ValueError("扫频通信记录长度异常")
        for r in rows:
            if not (
                isinstance(r, list)
                and len(r) == size
                and all(type(v) in (int, float) and 0 <= v <= 60000 for v in r)
                and type(r[0]) is int
                and prev < r[0] <= 1024
                and (
                    type(r[1]) is int and r[1] <= 145
                    if key == "echoes"
                    else type(r[2]) is int and 1 <= r[2] <= 50 and r[1] <= r[3]
                )
            ):
                raise ValueError("扫频通信计时异常")
            prev = r[0]
    if len(data["phase"]) != sum(t.integrated for t in plan.tones[:count]):
        raise ValueError("扫频通信计时与已收点数不符")
    return data


def validate_wave(wave):
    """Both 212 tables must be present before the first sweep point."""
    if isinstance(wave, dict) and wave.get("selected") == lockin.WAVE_ID:
        previous, replies = wave.get("previous"), wave.get("replies")
        if type(previous) is int and 0 <= previous <= 65535 and isinstance(replies, list):
            if previous == lockin.WAVE_ID and not replies:
                return
            if (
                previous != lockin.WAVE_ID
                and wave.get("verified") == lockin.WAVE_ID
                and len(replies) == 2
                and all(type(x) is int and 0 <= x < 256 for x in replies)
            ):
                return
    raise ValueError("实验电脑的低频正弦表未确认")
