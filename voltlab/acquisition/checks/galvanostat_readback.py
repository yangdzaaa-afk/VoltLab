"""Offline review of a 660 hardware self-test. No transport or stimulus."""

from ..decoders.adc import single
from . import gain

PAIR = gain.Check("galvanostat", 1, 2.0, 10.0)


def readback(values, coeff):
    """Evaluate the signed amplifier difference, not a CP sample or current."""
    row = gain.pair(values, coeff, PAIR)
    first, last = row["volts"]
    # 0x833B19 stores the difference before the result window takes
    # its absolute value. Comparing a rounded error in percent differs
    # from comparing against the two double-precision bounds.
    delta = single(last - first)
    factor = abs(delta) / PAIR.expected
    within = 0.9 <= factor <= 1.1
    return {
        **row,
        "delta_V": delta,
        "factor": factor,
        "error_pct": single((factor - 1) * 100),
        "within": within,
        "passed": within and not row["clipped"],
    }


def analyze(sensitivity_and_gain, galvanostat, coeff):
    """The final pair is separate so it cannot be mistaken for a range retry."""
    base = gain.summarize(sensitivity_and_gain, coeff)
    current = readback(galvanostat, coeff)
    return {
        **base,
        "galvanostat": current,
        "passed": base["passed"] and current["passed"],
    }
