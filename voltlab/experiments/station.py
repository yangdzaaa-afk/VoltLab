"""Offline potential programs. No serial I/O. SI except where units are explicit."""

import math

import numpy as np

from voltlab.experiments.methods import METHODS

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
    return e + math.log(10) * 8.31446261815324 * (273.15 + t) * ph / 96485.33212331


def program(row, summary=False):
    """Ideal setpoints only. There is no device traffic in this module."""
    from voltlab.experiments.profiles import Profile

    if (
        not isinstance(row, dict)
        or not isinstance(row.get("fields"), dict)
        or row.get("tech") not in METHODS
    ):
        raise ValueError("请检查方法和参数表")
    if row.get("basis") not in ("raw", "rhe"):
        raise ValueError("未知电位标度")
    if not isinstance(row.get("ref"), dict):
        raise ValueError("缺少参比条件")
    data = Profile(row, reference(row["ref"]), summary).render()
    if row.get("macro"):
        m = row["macro"]
        data["notes"].insert(0, f"宏 {m['file']} · 第 {m['line']} 行 · 仅导入条件")
        data["notes"].extend(m.get("notes", []))
        if m.get("assumed"):
            from voltlab.experiments.methods import FIELDS

            keys = "、".join(FIELDS[k][0].split(" /")[0] for k in m["assumed"] if k in FIELDS)
            data["warnings"].append("原宏未指定，需核对" + keys)
        if m.get("unmapped"):
            data["warnings"].append("未映射的命令 " + ", ".join(m["unmapped"]))
    if row.get("legacyFields") is not None:
        data["warnings"].insert(0, "旧版方案包含简化参数，已保留旧值供核对，请先复核补充项")
    return data


def rebase(row, target):
    """Change just the input scale, preserving physical setpoints and increments."""
    from voltlab.experiments.methods import VOLTAGES
    from voltlab.experiments.profiles import steps

    if row.get("basis") not in ("raw", "rhe") or target not in ("raw", "rhe"):
        raise ValueError("未知电位标度")
    data = dict(row["fields"])
    if target == row["basis"]:
        return data
    shift = reference(row["ref"]) * (-1 if target == "raw" else 1)

    def converted(a):
        v = float(a) + shift
        if not math.isfinite(v):
            raise ValueError("请先核对电位输入")
        return format(v, ".9f").rstrip("0").rstrip(".") if abs(v) >= 5e-10 else "0"

    for key in METHODS[row["tech"]][1]:
        if key in VOLTAGES and str(data.get(key, "")).strip():
            data[key] = converted(data[key])
        if key in ("steps", "sequence"):
            simple = key == "steps"
            rows = steps(data[key], 2 if simple else 5, 12 if simple else 6)
            columns = (0,) if simple else (0, 1, 3)
            data[key] = ",".join(
                ":".join(converted(v) if i in columns else format(v, ".14g") for i, v in enumerate(r))
                for r in rows
            )
    return data


def upgrade_plan(row):
    """Retain original simplified inputs and make changed fields reviewable."""
    from voltlab.experiments.methods import FIELDS

    if (
        not isinstance(row, dict)
        or not isinstance(row.get("fields"), dict)
        or row.get("tech") not in METHODS
    ):
        raise ValueError("无法识别方案结构")
    k = row["tech"]
    old = row["fields"]
    keys = METHODS[k][1]
    if row.get("version", 0) >= 2:
        if k == "hmv" and "cycles" not in old:
            return dict(row, fields=dict(old, cycles="1"), legacyFields=old)
        return row
    fields = {key: old.get(key, FIELDS[key][1]) for key in keys}
    if k in ("ca", "cc") and "duration" in old:
        fields.update(count="1", pulse=old["duration"], fast=old["dt"])
        if k == "ca":
            start, stop = map(float, (old["ei"], old["ef"]))
            fields.update(el=min(start, stop), eh=max(start, stop), pn="p" if start < stop else "n")
    if k == "impt" and "dt" in old:
        fields.update(zdt=str(max(1.0, float(old["dt"]))))
    if k == "tafel" and "v" in old:
        fields.update(slow=str(min(10.0, float(old["v"]))))
    if k == "cp" and "duration" in old:
        fields.update(cathTime=old["duration"])
    if k == "cpcr" and "duration" in old:
        fields.update(rate=abs(float(old["current"]) - float(old["final"])) / float(old["duration"]))
    if k == "ssf" and "steps" in old:
        from voltlab.experiments.profiles import steps

        parts = steps(old["steps"], 2, 6)
        fields.update(
            sequence=",".join(
                f"{old['ei']}:{old['ef'] if not i else old['ei']}:{old['v']}:{v}:{t}"
                for i, (v, t) in enumerate(parts)
            )
        )
    return dict(row, version=2, legacyFields=old, fields=fields)


def validate(rows):
    if not isinstance(rows, list) or not 1 <= len(rows) <= 500:
        raise ValueError("请选择 1 到 500 项实验")
    summaries = []
    for row in rows:
        if not isinstance(row, dict) or "fields" not in row:
            raise ValueError("旧版模板没有参比信息，请重新设置电位")
        if not isinstance(row.get("name"), str) or not row["name"].strip():
            raise ValueError("请填写实验名称")
        if str(row.get("area", "")).strip() and value(row, "area") <= 0:
            raise ValueError("请填写正的电极面积")
        data = program(row, summary=True)
        summaries.append(
            {k: data[k] for k in ("values", "shift", "note", "duration", "warnings", "samples")}
        )
    return summaries
