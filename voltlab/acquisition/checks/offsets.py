"""Zero-offset portion of the CHI660E hardware test, not a calibration.

Only the 22.02 profile-0 path on a detached bench. The optional first
sensitivity pair requires a separate explicit request. Never run a scan,
user-settable DAC values, write to calibration memory or retries.
"""

from ..chi660 import isolated
from ..decoders.adc import single
from ..link660 import VERSION_QUERY, firmware_fields
from ..ocpt_run import _packet
from ..spot import reading
from . import sensitivity
from .analog import CURRENT, INPUT, POTENTIAL

RANGES = (1, 2, 3, 4, 5, 6)
ZERO = 32768
# 0x83277A and 0x835100, with the reference factor verified before the first DAC write.
INITIAL = (
    (_packet(74, 1), 5),
    (_packet(3, ZERO), 2),
    (_packet(4, ZERO), 2),
    (_packet(5, ZERO, 0), 2),
    (_packet(11, ZERO), 2),
    (_packet(57, 0), 2),
)
FILTER = ((_packet(6, 0, 0, 2), 0), (_packet(126, 0, 2), 3))
SETUP = (
    (_packet(3, ZERO), 2),
    (_packet(4, ZERO), 2),
    (_packet(0, 0), 18),
    (_packet(8, 0, 0, 0), 5),
    (_packet(121, 0), 5),
    (_packet(122, 0, 0, 0), 25),
    (_packet(1), 100),
)
SWITCH_IN = ((_packet(93, 1), 5), (_packet(92, 1), 5))
SWITCH_OUT = ((_packet(93, 0), 5), (_packet(92, 0), 5))
# Host cleanup at 0x833B2F. The preceding high-voltage gain tests are excluded.
RESTORE = (
    (_packet(3, ZERO), 2),
    (_packet(4, ZERO), 2),
    (_packet(0, 1), 18),
    (_packet(8, 0, 0, 0), 5),
    (_packet(10, 0), 0),
)


def decode(raw, coeff, code):
    # 0x82FCD0 and 0x82FD90 both use the unnegated first ADC channel.
    # Zero offsets are in converter volts, not terminal volts or amperes.
    voltage = -reading(raw, coeff)["potential_V"]
    # 0x7D59A0 compares potential to a double. The per-range limit at
    # 0x7D5A4A is a float. Include all six readings as in the results dialog.
    limit = 0.01 if code is None else single(0.01)
    return dict(
        range=code,
        raw=int.from_bytes(raw, "little"),
        offset_V=voltage,
        passed=abs(voltage) <= limit,
    )


def summarize(numbers, coeff):
    if (
        type(numbers) is not list
        or len(numbers) != 7
        or any(type(x) is not int or not 0 <= x <= 65535 * 50000 for x in numbers)
    ):
        raise ValueError("零偏检查需要七个完整的累积读数")
    if (
        type(coeff) is not dict
        or set(coeff) != {"zero", "gain", "span", "channel"}
        or any(type(value) not in (int, float) for value in coeff.values())
    ):
        raise ValueError("零偏检查标定格式异常")
    rows = [
        decode(n.to_bytes(4, "little"), coeff, code)
        for n, code in zip(numbers, (*RANGES, None), strict=True)
    ]
    return dict(
        readings=rows,
        coefficient=coeff,
        passed=all(row["passed"] for row in rows),
        limit_V=0.01,
        profile=0,
    )


def execute(link, coeff, *, low_pair=False, cancel=None):
    """Caller has already verified the firmware, profile and calibration."""

    def send(steps):
        for packet, wait in steps:
            link.request(packet, wait_ms=wait)

    def measure(packet, code):
        link.request(INPUT, wait_ms=10)
        data = link.request(packet, size=4, timeout=0.55)
        entry = decode(data, coeff, code)
        partial.append(entry)
        return entry

    if type(low_pair) is not bool:
        raise ValueError("灵敏度检查选项无效")
    if low_pair:
        sensitivity.plan(link.calibration, coeff)
    partial = link.trace["offset_prefix"] = []
    link.trace["exit_sequence"] = "pending"
    switched = False
    try:
        send(INITIAL)
        if link.profile() != 0:
            raise ValueError("零偏检查时仪器配置发生变化")
        send(FILTER)
        send(SETUP)
        firmware = firmware_fields(link.request(VERSION_QUERY, size=26))
        link.trace["offset_firmware"] = firmware
        # The transport records its first reply with elapsed time and length.
        # Only the vendor version and revision identify this firmware.
        if any(link.trace["firmware"].get(k) != v for k, v in firmware.items()):
            raise ValueError("零偏检查前后固件信息不一致")
        switched = True
        send(SWITCH_IN)
        for code in RANGES:
            if cancel is not None and cancel():
                raise InterruptedError("零偏检查已取消")
            link.request(_packet(0, code), wait_ms=68 if code < 4 else 168)
            row = measure(CURRENT, code)
            if abs(row["offset_V"]) > 0.1:
                raise IOError("电流通道零偏超出 100 mV，已停止继续切换量程")
        send(SWITCH_OUT)
        switched = False
        measure(POTENTIAL, None)
        link.request(_packet(10, 0))
        result = summarize([entry["raw"] for entry in partial], coeff)
        if low_pair:
            sensitivity.measure(link, result, cancel=cancel)
    finally:
        if link.aligned:
            if switched:
                send(SWITCH_OUT)
            send(RESTORE)
            link.trace["exit_sequence"] = "sent"
    link.trace.pop("offset_prefix")
    link.trace["offsets"] = result
    return result


def check(port, *, confirmed, trace, low_pair=False):
    with isolated(port, confirmed=confirmed, trace=trace) as link:
        if link.profile() != 0:
            raise ValueError("零偏检查仅核对过 CHI660E 配置 0")
        _, rows = link.read_calibration()
        return execute(link, rows[0], low_pair=low_pair)
