"""FTACV sampling constraints shared by acquisition and analysis."""

PERIODS = (4, 8, 16, 32, 64, 128, 256)
TOTALS = (8192, 16384, 32768, 65536)


def orders(points):
    """Sine quadrature is unobservable at the Nyquist frequency."""
    if type(points) is not int or points not in PERIODS:
        raise ValueError("请核对 FTACV 每周期点数")
    return range(1, min(6, (points - 1) // 2) + 1)
