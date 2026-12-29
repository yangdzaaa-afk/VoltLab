"""Offline 660E HMV table, primary request and signed receiver.

This is not a motor driver. The forward model describes setpoints. Actual
rotation speed requires separate feedback from a compatible RDE controller.
"""

import math
import struct
from dataclasses import dataclass

from ..decoders.adc import single
from ..decoders.pulse_adc import Pulse
from ..ocpt import _clock
from ..ocpt_run import _packet
from . import dac
from .common import _finish, _setup


def _check(v, low, high):
    return type(v) in (float, int) and low <= v <= high


def rotation(rpm, modulation):
    if not _check(rpm, 0, 10000) or not _check(modulation, 0, 3600):
        raise ValueError("请核对中心转速与调制参数")
    if modulation > rpm or math.sqrt(rpm) + math.sqrt(modulation) > 100:
        raise ValueError("转速调制超出 0–10000 rpm 范围或平方根指令会反号")
    center = single(math.sqrt(single(rpm)))
    amplitude = single(math.sqrt(single(modulation)))
    cycle = 2 * single(math.pi)
    for j in range(1, 201):
        root = single(center + amplitude * math.sin(j / 200 * cycle))
        yield single(root * root)


def input_setup(code, base):
    """Apply a decade sensitivity on profile 0 without changing filter settings."""
    setup = list(base)
    setup[2] = (_packet(0, min(code, 9)), 18)
    setup[3] = (_packet(8, int(code >= 12), int(code >= 11), int(code >= 10)), 5)
    setup[5] = (_packet(43, int(code >= 9)), 0)
    setup[6] = (_packet(145, int(code <= 2)), 0)
    return setup


@dataclass(frozen=True)
class Modulation:
    start: float
    end: float
    increment: float
    rpm: float
    modulation: float
    frequency: float
    cycles: int
    decade: int
    ratio: float
    count: int
    ticks: int
    positive: str
    speeds: tuple
    table: bytes
    setup: tuple
    request: bytes
    finish: tuple
    method = "HMV"

    @property
    def divider(self):
        return self.ticks * 100 * self.cycles

    @property
    def sensitivity(self):
        return single(10.0 ** (-self.decade))

    def channel(self):
        return Pulse(
            "HMV",
            5,
            self.count,
            10.0,
            0.0,
            1.0,
            9.8,
            self.cycles / self.frequency,
            self.positive,
            sensitivity=self.sensitivity,
            divider=self.divider,
        )

    def coordinate(self, j):
        # Native 0x731A40 multiplies the integer index; it does not accumulate dx.
        x = single(self.start + j * self.increment)
        if j == self.count:
            return min(self.end, x) if self.increment > 0 else max(self.end, x)
        return x

    def decode(self, raw):
        spec = self.channel()
        size = spec.size
        if type(raw) is not bytes or len(raw) % size or len(raw) > size * self.count:
            raise ValueError("HMV 包含残帧或超出设定点数")
        values = []
        for i in range(0, len(raw), size):
            j = i // size + 1
            block = raw[i : i + size]
            if any(int.from_bytes(block[o : o + 5], "little") > 65535 * self.divider for o in (0, 5)):
                raise ValueError(f"第 {j} 点超出 HMV 累加范围")
            values.append((self.coordinate(j), spec.sample(block, j, 0.0)))
        return tuple(values)


def hmv(start, end, step, rpm, modulation, frequency, cycles, *, decade=4, positive="anodic", ratio=1.0):
    if not all(_check(v, -10, 10) for v in (start, end)) or abs(start - end) < 0.01 - 1e-10:
        raise ValueError("起止电位应在 ±10 V 内，间距至少 10 mV")
    if not _check(step, 0.001, 0.02) or not _check(frequency, 1, 5):
        raise ValueError("电位增量应为 1–20 mV，调制频率 1–5 Hz")
    if type(cycles) is not int or not 1 <= cycles <= 10:
        raise ValueError("每步调制周期数应为 1–10 的整数")
    if type(decade) is not int or not 1 <= decade <= 12 or positive not in ("anodic", "cathodic"):
        raise ValueError("请核对电流量程和方向")
    speeds = tuple(rotation(rpm, modulation))
    scale = dac.scale(ratio)
    words = [int(v * 32767 / 10000 / scale + 32768 + single(0.001)) for v in speeds]
    if min(words) < 32768 or max(words) > 65535:
        raise ValueError("转速表超出转换范围")
    start, end, step, frequency = map(single, (start, end, step, frequency))
    count = int(abs(single((end - start) / step)) + 0.001)
    if not count:
        raise ValueError("电位范围不足一个完整增量")
    inc = step if end > start else -step
    tick = single(1 / frequency / 200)
    ticks = int((tick - single(0.00001)) / single(0.000002))
    reload, prescale, _ = _clock(tick)
    high, low = dac.bias(start, ratio)
    settings = input_setup(decade, _setup(1, 32768, 0))
    settings[10] = (_packet(4, high), 2)
    settings.insert(17, (_packet(50), 0))
    args = [0] * 37
    args[:5] = [32768, high, low, *dac.increment(inc, ratio)]
    args[7:9] = [min(decade, 9), int(decade == 12)]
    args[9:11] = [reload, prescale]
    args[15:19] = [count, 0, cycles, 1]
    args[21] = ticks
    args[24:26] = [cycles, int(inc > 0)]
    tail = _finish()
    return Modulation(
        start,
        end,
        inc,
        rpm,
        modulation,
        frequency,
        cycles,
        decade,
        ratio,
        count,
        ticks,
        positive,
        speeds,
        struct.pack("<200H", *words),
        tuple(settings),
        _packet(51, *args),
        (*tail[:-1], (_packet(84, 32768), 2), tail[-1]),
    )
