"""Read-only interpretation of the first eight ADC entries, CHI 21.02 host layout."""

import struct

from .decoders.adc import single


def check_prefix(data):
    if len(data) != 4 or data in (bytes(4), b"\xff" * 4):
        raise ValueError("标定首项为空或不完整，已停止")
    if abs(_volts(int.from_bytes(data, "little"), 10.0)) >= single(0.12):
        raise ValueError("标定首项超出原厂零点检查范围，已停止")


def _volts(value, span):
    return (single(value) / 50000 - 32768) * span / 32768


def adc_fields(prefix, data):
    """Report raw coefficient exceptions instead of silently replacing them by 0 and 1."""
    check_prefix(prefix)
    if len(data) != 72 or data[:4] != prefix:
        raise ValueError("两次标定读取不一致或长度错误")
    rows = []
    values = struct.unpack_from("<8I", data)
    for index, (span, reference) in enumerate(((10.0, 9.0), (2.5, 2.4)) * 2):
        zero = single(_volts(values[index], span))
        delta = single(_volts(values[index + 4], span) - zero)
        gain = abs(single(delta / single(reference)))
        if abs(zero) >= single(0.12) or not single(0.95) < gain < single(1.05):
            raise ValueError("标定记录有异常系数，未替换为默认值")
        rows.append(dict(channel=index // 2 + 1, span=span, zero=zero, gain=gain))
    return rows
