"""Explicit current-entry units at the offline experiment planning boundary."""

import math

from voltlab.data.reference import value

# Other current-related inputs (sensitivity, charge threshold, etc.) retain
# their instrument-defined units. Only controlled-current setpoints and the
# CPCR current ramp rate are area-scaled.
CONTROLLED = frozenset(("cp", "cpcr", "psa", "istep"))
SCALARS = frozenset(("current", "anodic", "final", "rate"))


def _scaled(text, factor):
    try:
        a = float(text) * factor
    except (TypeError, ValueError, OverflowError):
        raise ValueError("请填写有效电流设定") from None
    if not math.isfinite(a):
        raise ValueError("请填写有限电流设定")
    # No fixed decimals: sub-microamp settings remain representable.
    return format(a, ".15g") if a else "0"


def current_rebase(row, target):
    """Convert only current inputs, keeping their physical current invariant."""
    basis = row.get("currentBasis", "absolute")
    if basis not in ("absolute", "density") or target not in ("absolute", "density"):
        raise ValueError("未知电流输入单位")
    data = dict(row["fields"])
    if row.get("tech") not in CONTROLLED:
        if basis != "absolute" or target != "absolute":
            raise ValueError("当前方法没有恒流输入")
        return data
    # A density-tagged value is incomplete without the exact area even if
    # the destination scale is unchanged.
    if basis == "density" or target == "density":
        area = value(row, "area", 0)
        if area <= 0:
            raise ValueError("电流密度需要有效正电极面积")
    if basis == target:
        return data
    factor = area if target == "absolute" else 1 / area
    for key in SCALARS & data.keys():
        data[key] = _scaled(data[key], factor)
    if "currents" in data:
        from voltlab.experiments.step_values import steps

        # Reuse the existing parser but preserve time text rather than
        # changing the numerical duration or its unit during rebase.
        table = str(data["currents"]).strip().replace("，", ",").replace("：", ":").replace("\n", ",")
        steps(table, 2, 12)
        rows = [r.split(":") for r in table.split(",")]
        data["currents"] = ",".join(f"{_scaled(ma, factor)}:{sec.strip()}" for ma, sec in rows)
    return data
