"""One bounded sensitivity check from the CHI hardware test, profile 0.

Only the first pair on the 1 µA/V range. No scan, cell-on, user values,
higher levels, automatic range change or calibration writes.
"""

from ..calibration import checked_record
from ..ocpt_run import _packet
from ..spot import reading
from . import gain
from .analog import CURRENT, INPUT

SETUP = ((_packet(6, 2, 0, 2), 0), (_packet(0, 6), 18), (_packet(74, 3), 5))
RESTORE = ((_packet(3, 32768), 2), (_packet(74, 1), 5))
LEVELS = (-8.1, -0.1)


def plan(calibration, coeff):
    info = checked_record(calibration)
    if info["rows"][0] != coeff:
        raise ValueError("零偏与灵敏度检查标定不一致")
    band = info["dac"][1]
    if not band["valid"] or band["band"] != 3:
        raise ValueError("100 mV 档标定异常，未启动灵敏度检查")
    return gain.low_codes(band["factor"])


def _value(code, coeff):
    if type(code) is not int or not 0 <= code <= 65535 * 50000:
        raise ValueError("灵敏度读数超出范围")
    return -reading(code.to_bytes(4, "little"), coeff)["potential_V"]


def summarize(numbers, record, offsets):
    coeff = offsets["coefficient"]
    codes = plan(record, coeff)
    if type(numbers) is not list or len(numbers) > 2:
        raise ValueError("灵敏度读数个数无效")
    samples = [
        dict(target_mV=level, code=code, raw=n, volts=_value(n, coeff))
        for n, level, code in zip(numbers, LEVELS, codes)
    ]
    result = dict(samples=samples, result=None, passed=False)
    if not offsets["passed"]:
        if numbers:
            raise ValueError("零偏未通过后仍有灵敏度数据")
        return dict(result, state="offset")
    if not numbers:
        raise ValueError("缺少灵敏度读数")
    if abs(samples[0]["volts"]) > 9.45:
        if len(numbers) != 1:
            raise ValueError("首次过载后仍有后续读数")
        return dict(result, state="clipped")
    detail = gain.pair(numbers, coeff, gain.CHECKS[0])
    state = "clipped" if detail["clipped"] else "ok" if detail["passed"] else "deviation"
    return dict(result, state=state, result=detail, passed=detail["passed"])


def measure(link, offsets, *, cancel=None):
    """Called inside the native offset sequence, immediately after #10(0)."""
    record = checked_record(link.calibration)
    coeff = offsets["coefficient"]
    codes = plan(record, coeff)
    numbers = link.trace["sensitivity_prefix"] = []
    if offsets["passed"]:
        try:
            for packet, ms in SETUP:
                link.request(packet, wait_ms=ms)
            for code in codes:
                if cancel is not None and cancel():
                    raise InterruptedError("灵敏度检查已取消")
                link.request(_packet(3, code), wait_ms=202)
                link.request(INPUT, wait_ms=10)
                raw = link.request(CURRENT, size=4, timeout=0.55)
                numbers.append(int.from_bytes(raw, "little"))
                if abs(_value(numbers[-1], coeff)) > 9.45:
                    break
        finally:
            if link.aligned:
                # Return to zero before selecting the wider band. The common
                # hardware-test cleanup follows, including both zero commands.
                for packet, ms in RESTORE:
                    link.request(packet, wait_ms=ms)
    result = summarize(numbers, record, offsets)
    link.trace.update(sensitivity=result, converters=record)
    link.trace.pop("sensitivity_prefix")
    return result


def verify_steps(steps, count):
    """Require a complete transcript, including all restore requests."""
    verify_measurement(steps, count, with_header=True)


def verify_measurement(steps, count, *, with_header=False):
    prefix = (
        ([63, 112, 112, 112] if with_header else [])
        + [74, 3, 4, 5, 11, 57, 63, 6, 126, 3, 4, 0, 8, 121, 122, 1, 62, 93, 92]
        + [0, 9, 7] * 6
        + [93, 92, 9, 7, 10]
    )
    tail = ([6, 0, 74] + [3, 9, 7] * count + [3, 74] if count else []) + [3, 4, 0, 8, 10]
    expected = prefix + tail
    if type(steps) is not list or count not in (0, 1, 2) or len(expected) != len(steps):
        raise ValueError("灵敏度检查记录长度异常")
    for i, (row, slot) in enumerate(zip(steps, expected)):
        size = {63: 1, 62: 26, 7: 4, 112: 72 if i == 3 else 4}.get(slot, 0)
        if (
            type(row) is not dict
            or row.get("complete") is not True
            or type(row.get("slot")) is not int
            or row["slot"] != slot
            or type(row.get("bytes", 0)) is not int
            or row.get("bytes", 0) != size
        ):
            raise ValueError("灵敏度检查有未确认的操作")
