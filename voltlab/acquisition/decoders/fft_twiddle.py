"""Generate cached FFT rotation coefficients portably.

The 21.02 x86 kernel spills each sine/cosine pair to binary64, but its
products and sums use the 64-bit x87 significand. On Windows, NumPy
longdouble can be binary64 as well. Use integer * 2**exponent for these
few operations; the sample buffers themselves stay vectorized.
"""

import math


def _binary(x):
    n, d = x.as_integer_ratio()
    return n, 1 - d.bit_length()


def _rounded(n, e):
    # x87 extended significand precision. Round half to the even integer.
    k = abs(n).bit_length() - 64
    if k <= 0:
        return n, e
    high, low = divmod(n, 1 << k)
    half = 1 << (k - 1)
    return high + (low > half or (low == half and (high & 1))), e + k


def _product(x, y):
    return _rounded(x[0] * y[0], x[1] + y[1])


def _plus(x, y):
    e = min(x[1], y[1])
    return _rounded((x[0] << (x[1] - e)) + (y[0] << (y[1] - e)), e)


def _stored(x):
    return math.ldexp(float(x[0]), x[1])


def rotor(a, b, n):
    """Advance the pair with extended temporaries, storing binary64 after each step."""
    a, b, neg = _binary(a), _binary(b), _binary(-b)
    c = 1.0
    d = 0.0
    for j in range(n):
        yield c, d
        u, v = _binary(c), _binary(d)
        c = _stored(_plus(_plus(_product(u, a), _product(v, neg)), u))
        d = _stored(_plus(_plus(_product(v, a), _product(u, b)), v))
