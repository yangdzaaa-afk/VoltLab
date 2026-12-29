"""A single Open Circuit Potential reading, distinct from an OCPT sweep.

The host measures with the first 10 V range and a fixed 50000-conversion
window. Raw words and the coefficient pair are retained without a device ID.
"""

from math import frexp

from .chi660 import isolated
from .decoders.adc import single


def _corrected_voltage(code, zero):
    """21.02 50,000-count path at the precision used in the x87 reference.

    Subtracting the ADC offset can nearly cancel the first division. A
    binary64 intermediate loses significant digits there. Quantize the
    quotient to its 64-bit significand, then subtract before reducing to
    single precision. This path is for isolated readings, not rapid streams.
    """
    count = int(single(code))
    bits = 64 - frexp(count / 50000)[1]
    rounded, remainder = divmod(count << bits, 50000)
    if remainder > 25000 or (remainder == 25000 and rounded % 2):
        rounded += 1
    centered = (rounded - (32768 << bits)) * 10
    numerator, denominator = zero.as_integer_ratio()
    return single((centered * denominator - (numerator << (bits + 15))) / (denominator << (bits + 15)))


def reading(data, coeff):
    if len(data) != 4 or (coeff["channel"], coeff["span"]) != (1, 10.0):
        raise ValueError("需要完整读数和第一通道 10 V 标定")
    code = int.from_bytes(data, "little")
    if not 0 <= code <= 65535 * 50000:
        raise ValueError("读数超出累加器物理范围")
    z, g = coeff["zero"], coeff["gain"]
    if not abs(z) < single(0.12) or not single(0.95) < g < single(1.05):
        raise ValueError("读取的标定参数越界")
    volts = _corrected_voltage(code, z)
    potential = -single(volts / g)
    return dict(raw=code, zero=z, gain=g, potential_V=potential, near_limit=abs(potential) >= 9.8)


def measure(link):
    """Execute only the separate menu operation. No initial bias or sweep input."""
    # The first delay also covers the 20 ms calibration object setup and the
    # 50 ms delay in its reference factor path.
    link.request(bytes((120, 0, 1, 0, 3, 0)), wait_ms=85)
    ratio, rows = link.read_calibration()
    link.request(bytes((11, 0, 1, 0, 0, 128)), wait_ms=12)
    link.request(bytes((6, 0, 3, 0, 3, 0, 0, 0, 3, 0)), wait_ms=100)
    profile = link.profile()
    link.request(bytes((93, 0, 1, 0, 0, 0)), wait_ms=3)
    link.trace["exit_sequence"] = "pending"
    try:
        link.request(bytes((91, 0, 1, 0, 1, 0)), wait_ms=3)
        link.request(bytes((92, 0, 1, 0, 1, 0)), wait_ms=103)
        link.request(bytes((48, 0, 0, 0)))
        selector = 0 if profile == 3 else 9
        data = link.request(bytes((7, 0, 2, 0, selector, 0, 80, 195)), size=4, timeout=0.55)
    finally:
        if link.aligned:
            link.request(bytes((92, 0, 1, 0, 0, 0)), wait_ms=3)
            link.request(bytes((91, 0, 1, 0, 0, 0)), wait_ms=3)
            link.request(bytes((47, 0, 0, 0)), wait_ms=10)
            link.trace["exit_sequence"] = "sent"
    return dict(profile=profile, ratio=ratio, **reading(data, rows[0]))


def isolated_spot(port, *, confirmed, trace):
    """Bench check only. A floating input is not a measured sample potential."""
    with isolated(port, confirmed=confirmed, trace=trace) as link:
        result = measure(link)
    trace["spot"] = dict(result, isolated=True)
    return result
