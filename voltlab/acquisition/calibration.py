"""Read-only interpretation of the 72-byte converter record, CHI 21.02 host layout."""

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


# Entries 8–9 are individual codes. All other entries are sums of 50,000.
DAC_REFERENCES = (1.3, 1.984, 9.92, 1.984)
DAC_SPANS = (0.65535, 0.1, 0.05, 0.01)


def converter_fields(prefix, data):
    """Keep the observed factors, even when the native host substitutes unity.

    A bad optional output pair must not invalidate otherwise usable input data.
    The range checks describe stored coefficients, not a live accuracy test.
    """
    rows = adc_fields(prefix, data)
    words = list(struct.unpack("<18I", data))
    zero, gain = rows[0]["zero"], rows[0]["gain"]

    def sample(code):
        return single(single((single(code) - 32768) * 10 / 32768 - zero) / gain)

    def accumulated(code):
        return single(single(_volts(code, 10.0)) / gain)

    factor = single((sample(words[8]) - sample(words[9])) / 5)
    charge = dict(factor=factor, valid=max(words[8:10]) <= 65535 and 0.85 <= factor <= 1.15)
    dac = []
    for index, (ref, span) in enumerate(zip(DAC_REFERENCES, DAC_SPANS)):
        left, right = words[10 + index * 2 : 12 + index * 2]
        factor = abs(single((accumulated(right) - accumulated(left)) / single(ref)))
        valid = max(left, right) <= 65535 * 50000 and 0.9 <= factor <= 1.1
        dac.append(dict(band=index + 2, span=span, factor=factor, valid=valid))
    return dict(words=words, rows=rows, charge=charge, dac=dac)


def checked_record(record):
    """Independently recompute the pinned worker's report from all 18 words."""
    words = record.get("words") if isinstance(record, dict) else None
    if (
        not isinstance(words, list)
        or len(words) != 18
        or any(type(q) is not int or not 0 <= q <= 0xFFFFFFFF for q in words)
    ):
        raise ValueError("标定原始记录无效")
    data = struct.pack("<18I", *words)
    expected = converter_fields(data[:4], data)
    for key in ("rows", "charge", "dac"):
        actual, wanted = record.get(key), expected[key]
        if actual != wanted:
            raise ValueError("标定复算不符，请检查读取结果")
        # bool compares equal to 0 and 1 in Python. Do not accept it as a number.
        rows = [actual] if key == "charge" else actual
        check = [wanted] if key == "charge" else wanted
        if any(type(r[k]) is not type(x) for r, w in zip(rows, check) for k, x in w.items()):
            raise ValueError("标定复算不符，请检查读取结果")
    return expected


def charge_comparison(record):
    """Compare native creation and reload. Never apply a correction to a live run."""
    report = checked_record(record)
    charge = report["charge"]
    creation = abs(charge["factor"])
    plausible = max(report["words"][8:10]) <= 65535 and 0.85 < creation < 1.15
    reload = charge["factor"] if charge["valid"] else 1.0
    return dict(
        creation=creation,
        loaded=reload,
        status=("consistent" if charge["valid"] else "polarity") if plausible else "outside",
        # Relative difference for Q proportional to 1 / factor, excluding
        # tagged points with offsets/extrapolation. Not an accuracy estimate.
        relative_pct=100 * (reload / creation - 1) if plausible else None,
    )
