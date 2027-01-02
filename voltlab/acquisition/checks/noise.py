"""Offline ECN sequence and reconstruction for an already recorded input.

No port access. ECN has a dedicated zero-resistance measurement connection.
Its setup does not establish a route through the built-in test resistor.
"""

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from ..decoders.adc import range_base, single, timed
from ..decoders.potential_adc import Potential
from ..ocpt import _clock
from ..ocpt_run import _packet
from ..spot import reading
from .common import RANGE, _finish, _setup, input_setup
from .common import SENSITIVITY as SENSITIVITY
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
    range_code: int = RANGE
    quiet: float = 0.0
    seconds: float | None = None
    method = "ECN"

    def times(self):
        # Unlike OCPT, ECN stores the running single-precision time, even at
        # normal exit. Keep every timed input before native display decimation.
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


def point_count(seconds, interval):
    # 7573E1 and 75819E stop above duration plus half an interval.
    # Count physical intervals exactly. Do not let the running float32
    # display clock accumulate drift and change the requested duration.
    return int((Decimal(str(seconds)) / Decimal(str(interval))).to_integral_value(rounding=ROUND_HALF_UP))


def range_code(sensitivity):
    try:
        return next(code for code in range(1, 10) if Decimal(str(sensitivity)) == Decimal(10) ** -code)
    except (StopIteration, ArithmeticError, ValueError):
        raise ValueError("ECN 灵敏度须为 1e-9 至 1e-1 A/V 的整十倍档位") from None


def primary(channel, interval, points, amplification=1, positive="anodic", *, code=RANGE, seconds=None):
    """Slot 30 has no baseline or calibration fields. Those belong to setup and decode."""
    if (
        type(channel) is not str
        or channel not in CHANNELS
        or type(interval) not in (int, float)
        or not 0.01 <= interval <= 10
        or type(points) is not int
        or not 1 <= points <= 10_000_000
        or type(code) is not int
        or not 1 <= code <= 9
        or (
            not 10 - 1e-10 <= interval * points <= 100000 + 1e-10
            if seconds is None
            else (
                type(seconds) not in (int, float)
                or not 10 <= seconds <= 100000
                or point_count(seconds, interval) != points
            )
        )
        or type(amplification) is not int
        or amplification not in GAINS
        or positive not in ("anodic", "cathodic")
    ):
        raise ValueError("请核对 ECN 的通道、采样间隔、时长及增益")
    dual = channel == "IU"
    if channel == "I" and amplification != 1:
        raise ValueError("ECN 标定、初始读数或电压增益与通道不符")
    dt = single(interval)
    # Native 757252 / 758004: subtract the converter overhead before
    # float32 storage, then truncate. Decimal-rate approximations lose codes.
    conversion = single(0.000002)
    overhead = single(0.0001)
    window = dt / 2 - overhead * 5 if dual else dt - overhead * 8 - single(0.0003)
    div = int(single(window / conversion))
    return _primary(channel, dt, div, code), dt, div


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
    code=RANGE,
    quiet=0.0,
    seconds=None,
):
    if type(quiet) not in (float, int) or not 0 <= quiet <= 100000:
        raise ValueError("请核对 ECN 静置时长")
    packet, dt, div = primary(
        channel, interval, points, amplification, positive, code=code, seconds=seconds
    )
    dual = channel == "IU"
    if (
        dual != (second is not None)
        or (channel == "I" and reference)
        or not isinstance(reference, (tuple, list))
    ):
        raise ValueError("ECN 标定、初始读数或电压增益与通道不符")
    spec = calibrated(channel, dt, points, div, code, amplification, positive, first, second)
    before = list(startup(channel, code, quiet))
    selector = 123 if dual else 8
    baseline = None
    if "U" in channel:
        baseline = _stable(reference, dict(first, zero=spec.adc_zero, gain=spec.adc_gain))
        before.extend((REFERENCE, 0) for _ in reference)
        before.append((correction(baseline, ratio, amplification, dual), 2))
        gain_code = GAINS.index(amplification)
        if gain_code:
            before.append((_packet(selector, *([0] * (3 - gain_code) + [1] * gain_code)), 5))
    return Noise(
        spec, tuple(before), packet, finish(channel), baseline, tuple(reference), code, quiet, seconds
    )


def calibrated(channel, dt, points, div, code, amplification, positive, first, second):
    dual = channel == "IU"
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
    return Potential(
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
        sensitivity=range_base(code) if "I" in channel else None,
        second_scale=10.0 if dual else None,
        second_zero=single(second["zero"]) if dual else None,
        second_gain=single(second["gain"]) if dual else None,
    )


def finish(channel):
    return (((_packet(47), 3 if channel == "IU" else 0),) if "U" in channel else ()) + _finish()


def startup(channel, code, quiet):
    # The ECN zero-resistance input never selects the dummy resistor.
    front = input_setup(code, _setup(6, 32768, min(6, 10 - code)))
    before = [
        *front[:17],
        (_packet(35), 100),
        (_packet(93, 0), 3),
        (_packet(91, 1), 3),
        (_packet(92, 1), 3),
        front[17],
    ]
    if quiet:
        before.extend([*front[9:11], (_packet(5, 32768, 0), 2)])
    before.extend([front[18], (_packet(123 if channel == "IU" else 8, 0, 0, 0), 5)])
    if channel == "U":
        before.append((_packet(48), 100))
    return tuple(before)


def _primary(channel, dt, div, code=RANGE):
    words = [0] * 37
    words[0] = words[1] = 32768
    words[7] = code
    words[9:12] = _clock(dt)
    words[15] = 1
    words[17:23] = [1, 1, 5, CHANNELS.index(channel), div & 65535, div >> 16]
    words[24] = 2
    return _packet(30, *words)
