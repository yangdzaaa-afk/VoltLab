"""Fine-resolution DC words on the 660E, independent of the ADC path."""

from ..decoders.adc import single


def scale(ratio):
    if type(ratio) not in (float, int) or not 0.98 <= ratio <= 1.02 or single(ratio) != ratio:
        raise ValueError("设备参考系数无效，不能生成电位指令")
    return single(ratio * single(1.02564))


def bias(potential, ratio):
    """70D5B0. Potential in V. High word first, low word retained for AC."""
    code = int((single(potential) * 32767 / 10 / scale(ratio) + 32768) * 65536 + single(0.1))
    if not 0 <= code <= 0xFFFFFFFF:
        raise ValueError("电位超出转换范围")
    return divmod(code, 65536)


def increment(potential, ratio):
    """70D480. Unlike the bias, the signed increment has the low word first."""
    delta = single(potential) / (10 / 32768) / scale(ratio) * 65536
    code = int(delta + (2**32 if delta <= 0 else 0))
    if not 0 < code <= 0xFFFFFFFF:
        raise ValueError("无效电位增量")
    return code & 0xFFFF, code >> 16


def delta(v):
    # Signed 16.16 in units of the binary32 0.1 mV increment. In particular
    # 1 mV - 25 mV is not an exact multiple of the native quantum.
    value = single(v) / single(0.0001) * 65536
    code = int(value + (2**32 if value < 0 else 0))
    return code & 65535, (code >> 16) & 65535
