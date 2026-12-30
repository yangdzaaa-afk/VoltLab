"""CHI660E 21.02 split-channel FFT clock shared by IMP, IMPE and IMPT."""

from functools import lru_cache

from ..decoders.adc import single

CLOCK = 50_000_000
MODULUS = 1 << 28
N = 2048


def timer(f):
    """7323C0. Minimize relative bin mismatch, with the earlier timer on ties."""

    def mismatch(t):
        cycles = single(single(t / CLOCK) * N * f)
        n = int(cycles)
        return min(abs(single(cycles / k) - 1.0) for k in (n, n + 1))

    return min(range(100, 255), key=mismatch)


def supported(hz):
    # The boundary frequencies select different paths (interleaved / high band).
    return type(hz) is int and 1000 < hz < 10000


def tune(hz):
    # Native ordering matters. The timer uses the float32 DDS output, not
    # the user input (e.g. 2361 Hz), and 21.02 adds 0.001 before truncation.
    word = int(hz * MODULUS / CLOCK + 0.001)
    f = single(word * CLOCK / MODULUS)
    return word, f, timer(f)


@lru_cache(maxsize=128, typed=True)
def fixed(hz):
    if not supported(hz):
        raise ValueError("定频 FFT 当前支持 1001 至 9999 Hz 的整数频率")
    return tune(hz)


def details(hz):
    word, _, ticks = fixed(hz)
    return dict(synthesizedFrequencyHz=word * CLOCK / MODULUS, sampleClockTicks=ticks)
