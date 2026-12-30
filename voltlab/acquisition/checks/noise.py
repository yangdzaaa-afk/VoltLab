"""Offline ECN sequence and reconstruction for an already recorded input.

No port access. ECN has a dedicated zero-resistance measurement connection.
Its setup does not establish a route through the built-in test resistor.
"""

from dataclasses import dataclass

from ..decoders.adc import single, timed
from ..decoders.potential_adc import Potential
from ..ocpt import _clock
from ..ocpt_run import _packet
from ..spot import reading
from .common import RANGE, SENSITIVITY, _finish, _setup
from .dac import scale

INTERVALS = (0.1, 0.125, 0.2, 0.25, 0.5, 1, 2, 5, 10)
CHANNELS = ("I", "U", "IU")
GAINS = (1, 10, 100, 1000)
REFERENCE = _packet(7, 9, 50000)


@dataclass(frozen=True)
class Noise:
    spec: Potential
    setup: tuple
    request: bytes
    finish: tuple
    baseline: float | None
    reference: tuple[int, ...]
    method = "ECN"

    def times(self):
        # Unlike OCPT, ECN stores the running single-precision time, even at
        # normal exit. The 21.02 display downsampling threshold is not crossed.
        yield from timed(self.spec)


def _stable(reference, first):
    previous = 0.0
    if not reference:
        raise ValueError("电位噪声分支需要初始读数")
    for i, code in enumerate(reference):
        if type(code) is not int or not 0 <= code <= 50000 * 65535:
            raise ValueError("ECN 初始读数越界")
        observed = -reading(code.to_bytes(4, "little"), first)["potential_V"]
        if abs(single(observed - previous)) <= 0.0001:
            if i != len(reference) - 1:
                raise ValueError("ECN 初始记录包含稳定后多余的读数")
            return observed
        previous = observed
    raise ValueError("ECN 初始读数尚未稳定")


def correction(baseline, ratio, amplification, dual):
    # At 1000x the host adds a factor of ten and limits the compensation.
    v = -baseline
    if amplification == 1000:
        v = single(max(-9.999, min(9.999, single(v * 10))))
    value = v * 32767 / 10 / scale(ratio) + 32768
    # 70D540 stores the high word of a 16.16 value. 70D630 truncates directly.
    word = (int(value * 65536 + single(0.1)) >> 16) if dual else int(value + single(0.1))
    if not 0 <= word <= 65535:
        raise ValueError("ECN 补偿数值越界")
    return _packet(5, word, 1) if dual else _packet(11, word)


def primary(channel, interval, points, amplification=1, positive="anodic"):
    """Slot 30 has no baseline or calibration fields. Those belong to setup and decode."""
    if (
        type(channel) is not str
        or channel not in CHANNELS
        or type(interval) not in (int, float)
        or interval not in INTERVALS
        or type(points) is not int
        or not 2 <= points <= 1000
        or not 10 <= interval * points <= 300
        or type(amplification) is not int
        or amplification not in GAINS
        or positive not in ("anodic", "cathodic")
    ):
        raise ValueError("请核对 ECN 的通道、采样间隔、时长及增益")
    dual = channel == "IU"
    if channel == "I" and amplification != 1:
        raise ValueError("ECN 标定、初始读数或电压增益与通道不符")
    dt = single(interval)
    div = int(interval * 250000) - 250 if dual else int(interval * 500000) - 550
    return _primary(channel, dt, div), dt, div


def build(
    channel,
    interval,
    points,
    *,
    first,
    second=None,
    reference=(),
    amplification=1,
    positive="anodic",
    ratio=1.0,
):
    packet, dt, div = primary(channel, interval, points, amplification, positive)
    dual = channel == "IU"
    if (
        dual != (second is not None)
        or (channel == "I" and reference)
        or not isinstance(reference, (tuple, list))
    ):
        raise ValueError("ECN 标定、初始读数或电压增益与通道不符")
    for j, c in enumerate((first, second) if dual else (first,), 1):
        if (
            type(c) is not dict
            or c.get("channel") != j
            or c.get("span") != 10
            or any(type(c.get(k)) not in (float, int) for k in ("zero", "gain"))
            or not abs(c["zero"]) < 0.12
            or not 0.95 < c["gain"] < 1.05
        ):
            raise ValueError("ECN 需要对应通道的 10 V 标定")
    spec = Potential(
        "ECN",
        5,
        points,
        10.0,
        single(first["zero"]),
        single(first["gain"]),
        dt,
        channel=channel,
        divider=div,
        amplification=amplification,
        positive=positive if "I" in channel else None,
        overflow_at=single(10 * single(0.98)),
        sensitivity=SENSITIVITY if "I" in channel else None,
        second_scale=10.0 if dual else None,
        second_zero=single(second["zero"]) if dual else None,
        second_gain=single(second["gain"]) if dual else None,
    )
    front = _setup(6, 32768, 6)
    selector = 123 if dual else 8
    before = [
        *front[:17],
        (_packet(35), 100),
        (_packet(93, 0), 3),
        (_packet(91, 1), 3),
        (_packet(92, 1), 3),
        *front[17:],
        (_packet(selector, 0, 0, 0), 5),
    ]
    after = []
    baseline = None
    if "U" in channel:
        if not dual:
            before.append((_packet(48), 100))
        baseline = _stable(reference, dict(first, zero=spec.adc_zero, gain=spec.adc_gain))
        before.extend((REFERENCE, 0) for _ in reference)
        before.append((correction(baseline, ratio, amplification, dual), 2))
        gain_code = GAINS.index(amplification)
        if gain_code:
            before.append((_packet(selector, *([0] * (3 - gain_code) + [1] * gain_code)), 5))
        after.append((_packet(47), 3 if dual else 0))
    return Noise(spec, tuple(before), packet, (*after, *_finish()), baseline, tuple(reference))


def _primary(channel, dt, div):
    words = [0] * 37
    words[0] = words[1] = 32768
    words[7] = RANGE
    words[9:12] = _clock(dt)
    words[15] = 1
    words[17:23] = [1, 1, 5, CHANNELS.index(channel), div & 65535, div >> 16]
    words[24] = 2
    return _packet(30, *words)
