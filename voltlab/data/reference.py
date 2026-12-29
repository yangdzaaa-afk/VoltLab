"""Convert reference potentials to RHE without importing the experiment editor."""

import math

import numpy as np

F = 96485.33212331  # C/mol
R = 8.31446261815324  # J/(mol K)

# Metrohm 8.108.5083EN, appendix tables 1–2. mV versus SHE.
TABLES = {
    "ag3": (
        range(0, 61, 5),
        [224.2, 220.9, 217.4, 214, 210.5, 207, 203.4, 199.8, 196.1, 192.3, 188.4, 184.4, 180.3],
    ),
    "ags": (
        range(0, 61, 5),
        [220.5, 216.1, 211.5, 206.8, 201.9, 197, 191.9, 186.7, 181.4, 176.1, 170.7, 165.3, 159.8],
    ),
    "sce": (
        [0, 10, 15, 20, 25, 30, 35, 40, 50, 60],
        [260.2, 254.1, 250.9, 247.7, 244.4, 241.1, 237.7, 234.3, 227.2, 219.9],
    ),
}


def value(d, key, lo=-math.inf, hi=math.inf):
    try:
        v = float(d[key])
    except (KeyError, TypeError, ValueError):
        raise ValueError(f"请填写有效数值（{key}）") from None
    if not math.isfinite(v) or not lo <= v <= hi:
        raise ValueError(f"{key} 超出范围 {lo:g} 至 {hi:g}")
    return v


def shifted(potential, shift):
    """Reformat an editable setpoint once, with a resolution of one nanovolt."""
    v = float(potential) + shift
    if not math.isfinite(v):
        raise ValueError("请先核对电位输入")
    return format(v, ".9f").rstrip("0").rstrip(".") if abs(v) >= 5e-10 else "0"


def reference(ref):
    kind = ref["kind"]
    if kind == "total":
        return value(ref, "offset", -10, 10)
    t = value(ref, "temp", 0, 60) if kind in TABLES else value(ref, "temp", -273.14, 500)
    ph = value(ref, "ph", -5, 20)
    if kind in TABLES:
        e = float(np.interp(t, *TABLES[kind])) / 1000
    elif kind == "she":
        e = value(ref, "offset", -10, 10)
    else:
        raise ValueError("未知参比类型")
    return e + math.log(10) * R * (273.15 + t) * ph / F
