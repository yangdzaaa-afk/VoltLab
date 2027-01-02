"""21.02 DAC pair selection for CV/LSV (13), CA/CC (16) and STEP (82)."""

from dataclasses import dataclass
from struct import unpack_from

from ..decoders.adc import single
from ..ocpt_run import _packet
from . import dac

SPAN = single(6.552)
COARSE = _packet(74, 0)
FINE = _packet(74, 1)


def _code(value, unit):
    word = int(single(value) / unit + 32768 + single(0.1))
    if not 0 <= word <= 65535:
        raise ValueError("电位超出所选电位档")
    return word


def _pair(word, high):
    return ((_packet(3, word), 2), (_packet(4, high), 2))


@dataclass(frozen=True)
class Levels:
    first: int
    high: int
    low: int
    values: tuple
    coarse: bool
    # STEP checks the initial voltage before choosing the common range.
    startup: tuple | None

    def settings(self, setup):
        result = list(setup)
        connected = _pair(self.first, self.high)
        if self.startup is None:
            result[8] = (COARSE if self.coarse else FINE, 5)
            result[9:11] = connected
        else:
            result[9:11] = self.startup
            result[17:17] = (((COARSE, 5),) if self.coarse else ()) + connected
        return tuple(result)


def encode(start_mv, targets_mv, ratio, *, multi=False):
    """Preserve all input levels, including the unused word slots of method 82."""
    values = (start_mv, *targets_mv)
    if any(type(x) not in (float, int) or not -10000 <= x <= 10000 for x in values):
        raise ValueError("电位相对实际参比须在 ±10 V 内")
    first, *levels = (single(x / 1000) for x in values)
    if multi:
        levels.extend([0.0] * (12 - len(levels)))
    lo, hi = min(first, *levels), max(first, *levels)
    if hi - lo > 2 * SPAN:
        raise ValueError("同一电位程序的原厂跨度超过 13.104 V")
    coarse = hi - lo > SPAN
    quantum = single(0.0002 if coarse else 0.0001)
    top = single(32767 * quantum)
    shift = max(hi - top, min(lo + top, 0.0))
    high, low = dac.bias(shift, ratio)
    startup = None
    if multi:
        unit = single(0.0001)
        bound = single(32767 * unit)
        clipped = min(bound, max(first, -bound))
        startup = _pair(_code(clipped, unit), dac.bias(first - clipped, ratio)[0])
    return Levels(
        _code(first - shift, quantum),
        high,
        low,
        tuple(_code(v - shift, quantum) for v in levels),
        coarse,
        startup,
    )


def switch_index(setup):
    """Location of the first filter, following the connected pair in STEP."""
    return 20 if setup[17] == (COARSE, 5) else 19


def _triplet(native):
    return unpack_from("<3H", native.request, 4 + (230 if native.request[0] == 82 else 0))


def check_pair(native):
    first, high, _ = _triplet(native)
    setup = native.setup
    if native.request[0] == 82:
        at = switch_index(setup)
        if setup[8] != (FINE, 5) or setup[at - 2 : at] != _pair(first, high):
            raise ValueError("多步阶跃接通前的电位档或电位字不符")
    elif setup[9:11] != _pair(first, high):
        raise ValueError("初始电位与主请求不符")


def _volts(word, coarse, high, low, ratio):
    value = (word - 32768) / (5000 if coarse else 10000)
    if (high, low) == (32768, 0):
        return value
    return value + (high - 32768 + low / 65536) * (10 * dac.scale(ratio) / 32767)


def startup(native, ratio):
    setup = native.setup
    first, high = (unpack_from("<H", p, 4)[0] for p, _ in setup[9:11])
    return _volts(first, setup[8][0] == COARSE, high, 0, ratio)


def connected(native, ratio):
    first, high, _ = _triplet(native)
    return _volts(first, coarse_range(native), high, 0, ratio)


def coarse_range(native):
    return native.setup[8][0] == COARSE or (native.request[0] == 82 and switch_index(native.setup) == 20)


def describe(native, levels, ratio):
    """Reconstruct from actual words. Standalone slot 4 omits the low word."""
    check_pair(native)
    first, high, low = _triplet(native)
    coarse = coarse_range(native)
    result = dict(levelsV=[_volts(x, coarse, high, low, ratio) for x in levels])
    if coarse or (high, low) != (32768, 0) or native.setup[10][0] != _packet(4, 32768):
        result.update(
            stepResolutionMV=0.2 if coarse else 0.1,
            stepBias=(high, low) != (32768, 0) or native.setup[10][0] != _packet(4, 32768),
            connectedV=_volts(first, coarse, high, 0, ratio),
            initialProgramV=_volts(first, coarse, high, low, ratio),
        )
    return result


def sweep_levels(native, ratio, envelope=None):
    """Check the initial pair and both limits of the generated ramp.

    Slot 4 selects only the upper bias word before the scan. Slot 13
    carries the fractional remainder for the waveform itself.
    """
    words = unpack_from("<37H", native.request, 4)
    first, high, low = words[:3]
    coarse = coarse_range(native)
    scale = 5 if coarse else 10
    ticks = words[19] == 1 and words[22] == 0
    expected = round(native.buffered_rate * native.timing.interval * 1000 * scale) if ticks else scale
    if native.request[0] != 13 or words[20] != expected:
        raise ValueError("扫描电位档与主请求不符")
    check_pair(native)
    if not coarse and (high, low) == (32768, 0) and not native.legacy_lengths:
        return {}
    initial = _volts(first, coarse, high, low, ratio)
    divisor = scale * 1000 if ticks or words[19] in (6, 46) else 1000
    distance = words[17] / divisor
    span = words[18] / divisor
    bottom = initial + distance - span if words[25] else initial - distance
    top = bottom + span
    if envelope is not None and not all(
        -10 <= v <= 10 and envelope["minPotentialV"] <= v <= envelope["maxPotentialV"]
        for v in (startup(native, ratio), initial, bottom, top)
    ):
        raise ValueError("实际标定后的扫描电位超出保护范围，未启用输出")
    return dict(
        scanResolutionMV=0.2 if coarse else 0.1,
        scanBias=(high, low) != (32768, 0),
        scanStartV=initial,
        scanLowV=bottom,
        scanHighV=top,
        **(
            dict(
                legacyLengths=list(native.legacy_lengths),
                scanLengths=list(words[17:19]),
                scanLengthUnitMV=1000 / divisor,
            )
            if native.legacy_lengths
            else {}
        ),
    )
