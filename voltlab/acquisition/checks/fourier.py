"""Offline profile-0 FTACV clock, table and signal calculations. No serial I/O."""

import math
import struct
from dataclasses import dataclass

from voltlab.data.fourier import PERIODS, TOTALS

from ..decoders.adc import single
from ..decoders.pulse_adc import Pulse
from ..ocpt import _clock
from ..ocpt_run import _packet
from . import dac
from .common import _finish, _setup, input_setup


def carrier(amplitude, calibration, *, native_gap=False):
    """Native 0x763E50 has no assignment in the 44 to 45 mV gap."""
    if amplitude <= 0.0089:
        code, scale = 5, 0.01
    elif amplitude <= 0.044:
        code, scale = 4, 0.05
    elif amplitude < 0.045:
        if native_gap:
            return 1, single(0.0001)
        raise ValueError("交流幅值位于 44–45 mV 的原厂档位空隙，请明确选择其他幅值")
    elif amplitude <= 0.089:
        code, scale = 3, 0.1
    else:
        code, scale = 2, 0.65535
    return code, single(single(calibration * single(scale)) / 32768)


def output_table(amplitude, calibration, *, native_gap=False):
    band, unit = carrier(amplitude, calibration, native_gap=native_gap)
    key = int(amplitude * 20000 + single(0.1))
    size = 512
    phases = tuple(single(math.sin(single(j / size * 2 * single(math.pi)))) for j in range(size + 100))
    words = [int(single(s * amplitude) / unit + 32768.001) for s in phases]
    if min(words) < 0 or max(words) > 65535:
        raise ValueError("交流波形超出当前输出范围")
    table = struct.pack("<612H", *words)
    return band, unit, key, table


def filter_words(decade, frequency):
    # Switching the amplifier and switching the filter use different
    # boundaries. In particular 0.999 and 1 Hz are not interchangeable.
    k = int(frequency > 0.999) + int(frequency > 9.99)
    relay = {
        7: (7, 7, 70),
        8: (8, 71, 102),
        9: (9, 103, 103),
        10: (73, 104, 104),
        11: (105, 105, 105),
        12: (121, 121, 121),
    }
    control = relay.get(decade, (decade,) * 3)[k]
    nominal = (
        control
        if control <= 9
        else {70: 6, 71: 7, 73: 9, 102: 6, 103: 7, 104: 8, 105: 9, 121: 9}[control]
    )
    bw = max(0, min(6, 9 - nominal - int(frequency > 1) - int(frequency > 10)))
    return control, nominal, bw


@dataclass(frozen=True)
class Fourier:
    start: float
    end: float
    amplitude: float
    frequency: float
    count: int
    points: int
    segments: int
    decade: int
    ratio: float
    calibration: float
    increment: float
    mode: int
    band: int
    unit: float
    key: int
    table: bytes
    setup: tuple
    request: bytes
    finish: tuple
    method = "FTACV"

    @property
    def interval(self):
        return 1 / (self.frequency * self.points)

    @property
    def sensitivity(self):
        return single(10.0**-self.decade)

    @property
    def tables(self):
        return (
            (_packet(23, 612, 0, self.key), self.table),
            (_packet(23, 2, 65535, self.key), struct.pack("<2H", 32768, 32768)),
        )

    def channel(self, coeff):
        if coeff.get("span") != 10 or coeff.get("channel") != 1:
            raise ValueError("FTACV 需要第一通道的 10 V 满标度标定")
        return Pulse(
            self.method,
            self.mode,
            self.count,
            10.0,
            coeff["zero"],
            coeff["gain"],
            single(9.8),
            self.interval,
            "cathodic",
            sensitivity=self.sensitivity,
        )

    def potential(self, index):
        if not 0 <= index < self.count:
            raise ValueError("FTACV 记录索引越界")
        if self.segments == 2 and index > self.count // 2:
            return single(self.end - (index - self.count // 2) * self.increment)
        return single(self.start + index * self.increment)

    def decode(self, raw, coeff):
        if type(raw) is not bytes or len(raw) % 2 or len(raw) > 2 * self.count:
            raise ValueError("FTACV 包含残帧或多余读数")
        spec = self.channel(coeff)
        return tuple(
            (self.potential(j // 2), spec.sample(raw[j : j + 2], j // 2 + 1, 0.0))
            for j in range(0, len(raw), 2)
        )


def ftacv(
    start,
    end,
    amplitude,
    frequency,
    points,
    total,
    segments,
    *,
    decade=4,
    ratio=1.0,
    calibration=1.0,
    native_gap=False,
):
    if (
        any(type(v) not in (int, float) for v in (start, end, amplitude, frequency))
        or not 0.001 <= amplitude <= 0.5
        or not 0.1 <= frequency <= 50
    ):
        raise ValueError("请核对交流幅值 1–500 mV 和频率 0.1–50 Hz")
    if not max(abs(start), abs(end)) + amplitude <= 10 or not abs(end - start) >= 0.01 - 1e-10:
        raise ValueError("直流跨度至少 10 mV，叠加交流后须在参比 ±10 V 内")
    if (
        type(segments) is not int
        or segments not in (1, 2)
        or type(total) is not int
        or total not in TOTALS
        or type(points) is not int
        or points not in PERIODS
    ):
        raise ValueError("FTACV 需选择 1 或 2 段，总点数和周期点数应为支持的二次幂")
    if type(decade) is not int or not 1 <= decade <= 12:
        raise ValueError("请核对灵敏度")
    if (
        type(calibration) not in (float, int)
        or not 0.9 <= calibration <= 1.1
        or type(native_gap) is not bool
    ):
        raise ValueError("交流标定系数或档位选择无效")
    start, end, amplitude, frequency, calibration = map(
        single, (start, end, amplitude, frequency, calibration)
    )
    band, unit, key, table = output_table(amplitude, calibration, native_gap=native_gap)
    size = 512
    tick = single(1 / (frequency * size))
    reload, prescale, factor = _clock(tick)
    scale = size // points
    mode = int(tick * scale >= single(0.000333))
    short = single(tick - single(0.00001))
    remaining = single(short / single(0.000002) + single(0.0001))
    power = 0
    while power < 15 and (2 << power) <= remaining:
        power += 1
    high, low = dac.bias(start, ratio)
    dx = single((end - start) * segments / total)
    delta = int(dx / (10 / 32768) * 65536) & 0xFFFFFFFF
    args = [0] * 37
    args[:5] = [32768, high, low, delta % 65536, delta >> 16]
    args[7:12] = [min(decade, 9), int(decade == 12), reload, prescale, factor or 0]
    args[15:20] = [total % 65536, total >> 16, size, total // segments // points, mode]
    args[21:23] = [1 << power, power]
    args[24:26] = [segments, int(dx > 0)]
    args[29:31] = [scale // 2, scale.bit_length() - 1]
    base = input_setup(decade, _setup(1, 32768, 0))
    base[10] = (_packet(4, high), 2)
    ctrl, analog_range, bw = filter_words(decade, frequency)
    args[7] = analog_range
    setup = (
        *base[:17],
        (_packet(74, band), 3),
        (_packet(67), 0),
        *base[9:11],
        *base[17:],
        (_packet(63), 0),
        (_packet(120, ctrl), 5),
        (_packet(117, bw), 115),
    )
    return Fourier(
        start,
        end,
        amplitude,
        frequency,
        total,
        points,
        segments,
        decade,
        ratio,
        calibration,
        dx,
        mode,
        band,
        unit,
        key,
        table,
        setup,
        _packet(21, *args),
        _finish(),
    )
