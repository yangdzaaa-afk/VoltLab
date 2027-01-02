"""CHI660E 21.02 split-channel FFT clock shared by IMP, IMPE and IMPT."""

from functools import lru_cache

from ..decoders.adc import single

CLOCK = 50_000_000
MODULUS = 1 << 28
N = 2048


def timer(f, minimum=100):
    """7323C0. Minimize relative bin mismatch, with the earlier timer on ties."""

    def mismatch(t):
        cycles = single(single(t / CLOCK) * N * f)
        n = int(cycles)
        return min(abs(single(cycles / k) - 1.0) for k in (n, n + 1))

    # The 100 kHz..1 MHz receiver calls 7323C0 with a 50-tick floor.
    # Its search ends before two full cycles per sample, even near 1 MHz.
    return min(range(minimum, min(255, int(2 * CLOCK / f))), key=mismatch)


def supported(hz):
    # The boundary frequencies select different paths (interleaved / high band).
    return type(hz) is int and 1000 < hz < 10000


def split_band(low, high, density):
    """One 2048-point FFT band without a discriminator or ADC gain change."""
    return (
        all(type(x) is int for x in (low, high, density))
        and 1 <= density <= 100
        and (1000 < low < high < 10_000 or 10_000 < low < high <= 80_000)
    )


def mid_band(low, high, density):
    return (
        all(type(x) is int for x in (low, high, density))
        and 1 <= density <= 100
        and 100 <= low < high <= 1000
    )


def supports_sweep(low, high, density, *, automatic=False):
    """Single-band sweeps. Pilot and spectrum feedback are interleaved only."""
    return mid_band(low, high, density) or (not automatic and split_band(low, high, density))


def nominal_grid(scale, high, density, *, include_top=True):
    # 795432 / 796D8D / 798749 search by absolute Hz error, lower index on ties.
    nominal = [
        single(single(scale) * single(10 ** (j / density))) for j in range(density + int(include_top))
    ]
    first = min(range(len(nominal)), key=lambda j: abs(single(nominal[j] - high)))
    return reversed(nominal[: first + 1])


def split_grid(low, high, density):
    if not split_band(low, high, density):
        raise ValueError("该参数不属于单一分路 FFT 频段")
    scale = 1000 if high < 10_000 else 10_000
    yield from split_targets(scale, low, high, density)


def decade(scale, high, density):
    # The native search excludes the common top boundary when the
    # requested start is at least one percent above it.
    # The search target is clamped for each receiver *after* the common
    # endpoint decision. Without the clamp, subtracting microhertz candidates
    # from a large start in binary32 can make all distances appear equal.
    return nominal_grid(scale, min(high, single(scale * 10)), density, include_top=high < 10.1 * scale)


def split_targets(scale, low, high, density):
    for hz in decade(scale, high, density):
        # 79373F scans 1024 generator bins even though it receives 2048 samples.
        bins = 1024 if scale == 100_000 else N
        ideal = hz * bins / (10 * scale)
        k = min(bins - 1, int(ideal) + int(ideal - int(ideal) > 0.5))
        if k == {1000: 1003, 10_000: 2001, 100_000: 537}[scale]:
            k += 1
        freq = single(k * 10 * scale / bins)
        if freq < 0.99 * low:
            break
        yield freq


def tune(hz, *, fast=False, minimum=100):
    # Native ordering matters. The timer uses the float32 DDS output, not
    # the user input (e.g. 2361 Hz), and 21.02 adds 0.001 before truncation.
    word = int(hz * MODULUS / CLOCK + 0.001)
    f = single(word * CLOCK / MODULUS)
    return word, f, timer(f, 50 if fast else minimum)


@lru_cache(maxsize=128, typed=True)
def fixed(hz):
    if not supported(hz):
        raise ValueError("定频 FFT 当前支持 1001 至 9999 Hz 的整数频率")
    return tune(hz)


def details(hz):
    word, _, ticks = fixed(hz)
    return dict(synthesizedFrequencyHz=word * CLOCK / MODULUS, sampleClockTicks=ticks)
