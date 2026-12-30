"""Independent input check for the detached, zero-start 1 kΩ programs.

The normal counter/reference electrode test is for the external cell. This
path uses the hardware self-test, the *signed* first pair and one zero-level
reading on the actual measurement range. Both computers recompute these.
No retries, external relay instruction, arbitrary packets or saved approvals.
"""

import json
import struct

from ..calibration import converter_fields
from ..spot import reading
from . import (
    amperometric,
    ft_resistor,
    hmv_resistor,
    integrated,
    multistep,
    offsets,
    sensitivity,
    sweep_step,
)
from .analog import CURRENT
from .common import CHECK, RANGE, SENSITIVITY

PROGRAMS = {
    **{k: (amperometric, slot) for k, slot in amperometric.SLOTS.items()},
    "STEP": (multistep, 82),
    "IPAD": (integrated, 85),
    "SSF": (sweep_step, 81),
    "FTACV": (ft_resistor, 21),
    "HMV": (hmv_resistor, 51),
}


def supported(plan):
    if getattr(plan, "method", None) not in PROGRAMS:
        return False
    module, slot = PROGRAMS[plan.method]
    allowed = (
        (amperometric.Program, amperometric.Sequence) if module is amperometric else (module.Program,)
    )
    if (
        type(plan) not in allowed
        or plan.mv != 0
        or plan.range_code != RANGE
        or plan.sensitivity != SENSITIVITY
        or plan.request[:2] != slot.to_bytes(2, "little")
        or plan
        != (
            module.canonical(plan)
            if module in (ft_resistor, hmv_resistor)
            else module.resolve(plan.settings())
        )
        or sum(p == CHECK for p, _ in plan.setup) != 1
        or any(p[:2] == b"\x02\0" for p, _ in (*plan.setup, *plan.finish))
    ):
        raise ValueError("内阻检查只适用于已核对的零起点程序")
    return True


def assess(words, zero, samples, initial, coeff):
    if (
        not isinstance(words, list)
        or len(words) != 18
        or any(type(w) is not int or not 0 <= w <= 0xFFFFFFFF for w in words)
    ):
        raise ValueError("内阻核对缺少完整标定")
    data = struct.pack("<18I", *words)
    record = converter_fields(data[:4], data)
    if record["rows"][0] != coeff:
        raise ValueError("内阻核对和采集的输入标定不一致")
    baseline = offsets.summarize(zero, coeff)
    pair = sensitivity.summarize(samples, record, baseline)
    info = dict(
        kind="internal-1k",
        words=words,
        offsets=zero,
        pair=samples,
        initial=initial,
        passed=False,
        reason=pair["state"],
        resistance_ohm=None,
        zero_current_uA=None,
    )
    if pair["passed"]:
        a, b = (r["volts"] for r in pair["samples"])
        # The model expects a positive 8 mV step on a 1 µA/V range.
        # Never replace the signed change by its magnitude here.
        if b <= a or abs(a + 8.1) > 0.2 or abs(b + 0.1) > 0.05:
            info["reason"] = "polarity" if b <= a else "levels"
        else:
            estimate = 0.008 / ((b - a) * 1.0e-6)
            info.update(
                resistance_ohm=estimate, reason="response" if not 980 <= estimate <= 1020 else "zero"
            )
    if initial is not None:
        if info["reason"] != "zero" or type(initial) is not int or not 0 <= initial <= 65535 * 50000:
            raise ValueError("内阻检查的零输入记录错误")
        voltage = -reading(initial.to_bytes(4, "little"), coeff)["potential_V"]
        ok = abs(voltage) <= 0.01
        info.update(
            zero_current_uA=voltage * SENSITIVITY * 1.0e6, passed=ok, reason="ok" if ok else "baseline"
        )
    return info


def recheck(info, spec):
    try:
        coeff = dict(channel=1, span=10.0, zero=spec.adc_zero, gain=spec.adc_gain)
        expected = assess(info["words"], info["offsets"], info["pair"], info["initial"], coeff)
        if json.dumps(expected, sort_keys=True) != json.dumps(info, sort_keys=True):
            raise ValueError
        return expected
    except (KeyError, TypeError, ValueError, OverflowError, RecursionError):
        raise ValueError("内置电阻自检原码与复算结果不符") from None


def inspect(link, coeff, cancel):
    """One measurement on the same port, with its own verified restoration."""
    start = len(link.steps)
    zero = offsets.execute(link, coeff, low_pair=True, cancel=cancel)
    pair = link.trace["sensitivity"]["samples"]
    sensitivity.verify_measurement(link.steps[start:], len(pair))
    if link.trace.get("exit_sequence") != "sent":
        raise IOError("内置电阻自检退出未确认")
    report = assess(
        link.calibration["words"],
        [v["raw"] for v in zero["readings"]],
        [v["raw"] for v in pair],
        None,
        coeff,
    )
    link.trace["connection_check"] = report
    if report["reason"] != "zero":
        raise IOError("内置电阻两点响应或零偏异常，未启动采集")
    return report


def verify_zero(link, report, coeff):
    code = int.from_bytes(link.request(CURRENT, size=4, timeout=0.55), "little")
    check = assess(report["words"], report["offsets"], report["pair"], code, coeff)
    link.trace["connection_check"] = check
    if not check["passed"]:
        raise IOError("采集档位零输入超限，未启动采集")
    return check
