"""Ideal estimates separated from measured currents and hardware commands."""

import math

from voltlab.analysis.equations.catalog import RULES
from voltlab.analysis.equations.responses import DomainError
from voltlab.analysis.equations.units import INPUTS, convert
from voltlab.data.reference import F, R

__all__ = ("RULES", "INPUTS", "evaluate")


def evaluate(key, values):
    if key not in RULES:
        raise ValueError("没有这条试算公式")
    rule = RULES[key]
    data = convert(rule.fields.split(), values)
    try:
        value = rule.calculate(**data) * rule.factor
    except DomainError:
        raise
    except (ArithmeticError, ValueError):
        raise ValueError("输入超出可计算范围，请检查量级和单位") from None
    if not math.isfinite(value) or (not rule.signed and (value < 0 or (value == 0 and not rule.zero))):
        raise ValueError("结果超出可计算范围，请检查量级和单位")
    note = ""
    if key == "ac":
        ratio = data["n"] * F * data["amplitude"] / (R * data["temp"])
        note = f"nFΔE/(RT) = {ratio:.4g}，请核对小振幅条件。"
    return dict(value=value, unit=rule.unit, label=rule.result, note=note)
