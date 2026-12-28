"""Extraction, multi-species batch reporting and elapsed-time plots."""

import json
from datetime import datetime

import numpy as np

from voltlab.analysis.measure import automatic, measure
from voltlab.analysis.peaks.autopeak import detect
from voltlab.analysis.processing import axis_step, slices
from voltlab.analysis.quantitation.calibration import (
    QuantRows,
    clean,
    compute,
    inverse,
    label,
    pick_index,
    scalar,
)
from voltlab.analysis.signals import local, semi
from voltlab.data.reference import reference

UNIT = {"raw": "A", "derivative": "A/V", "semi": "A/V½"}
POTENTIAL = "电位窗口 / V"
GAIN = {"A": 1.0, "mA": 1e3, "µA": 1e6, "nA": 1e9}


def integer(v, name, max_allowed=1000000):
    x = scalar(v, name, 0)
    if x != int(x) or x > max_allowed:
        raise ValueError(f"{name} 需要 0 至 {max_allowed} 的整数")
    return int(x)


def species(o):
    specs = o.get("species")
    if not isinstance(specs, list) or not 1 <= len(specs) <= 12:
        raise ValueError("请设置 1–12 个组分")
    parsed = []
    names = set()
    for j, d in enumerate(specs, 1):
        title = clean(d.get("name", ""), 64) or "组分 " + str(j)
        if title.casefold() in names:
            raise ValueError("组分名称不能重复")
        names.add(title.casefold())
        a, b = sorted(scalar(d.get(k), title + " · 窗口端点") for k in ("low", "high"))
        if a == b:
            raise ValueError("电位窗口两端不能相同")
        if any(lo <= b and hi >= a for name, lo, hi, *_ in parsed):
            raise ValueError("各组分的电位窗口不能重叠或共用端点")
        if o.get("quantity") == "concentration":
            m = scalar(d.get("slope"), title + " · 斜率")
            off = scalar(d.get("intercept", 0), title + " · 截距")
            if not m:
                raise ValueError("反推浓度时斜率不能为零")
        else:
            m = off = None
        parsed.append((title, a, b, m, off))
    return parsed


def extract(name, d, o, shift):
    kind, x, y, f = d
    if kind != "E":
        raise ValueError("多组分报告使用电位扫描数据")
    result = []
    target = integer(o.get("segment", 0), "扫描段")
    parts = slices(name, kind, x)
    if target > len(parts):
        raise ValueError("扫描段号超过数据范围")
    signal = o.get("signal", "raw")
    if signal not in UNIT:
        raise ValueError("请选择原曲线、半微分或一阶导数")
    for seg, s in enumerate(parts, 1):
        if target and target != seg:
            continue
        u, v = x[s], y[s]
        if len(u) < 6:
            continue
        if signal != "raw":
            step = abs(axis_step(u))
            v = semi(v, step, True) if signal == "semi" else local(v, 15, 1, step)
        width = scalar(o.get("width", 0.5), "搜索宽度", 1e-10)
        shape = o.get("shape", "diffusion")
        for p in detect(u, v, width, shape, o.get("polarity", "scan")):
            result.append(
                dict(
                    segment=seg,
                    point=s.start + p.apex + 1,
                    E=float(u[p.apex]) + shift,
                    original=float(u[p.apex]),
                    height=float(p.current),
                )
            )
    return result


def timestamp(name):
    value = (getattr(name, "metadata", None) or {}).get("实验时间")
    if value:
        try:
            return datetime.fromisoformat(value)
        except (ValueError, TypeError):
            return None


def report(items, o, ref=0.0):
    if not items:
        raise ValueError("请先选择待报告的电位曲线")
    ts = o.get("method") == "time"
    raw = o.get("scale", "reference") == "reference"
    shift = 0.0 if raw else ref
    q = o.get("quantity", "height")
    if q not in ("height", "concentration"):
        raise ValueError("不支持的报告量")
    signal = o.get("signal", "raw")
    scale = o.get("unit", "A")
    if scale not in GAIN or signal not in UNIT:
        raise ValueError("请检查信号单位")
    unit = UNIT[signal].replace("A", scale)
    quantity = "Concentration" if q == "concentration" else "Peak height"
    labels = (
        "Time (s)" if ts else "File index",
        label(quantity, o.get("xunit", "") if q == "concentration" else unit),
    )
    specs = species(o)
    rows = QuantRows()
    rows.title = clean(o.get("title", ""), 100)
    data = []
    warnings = []
    for i, (name, d) in enumerate(items, 1):
        time = timestamp(name)
        try:
            hits = extract(name, d, o, shift)
            error = ""
        except (ValueError, ArithmeticError) as exc:
            hits = []
            error = str(exc)
        if ts and time is None:
            error = "缺实验时间，无法放入时间轴"
        data.append((i, name, time, hits, error))
    if ts:
        data.sort(key=lambda entry: entry[2] or datetime.max)
    start = data[0][2] if ts else None
    for title, lo, hi, m, b in specs:
        x, y = [], []
        for i, name, time, hits, error in data:
            stamp = time.isoformat(" ") if time else ""
            sec = (time - start).total_seconds() if start and time else None
            rec = dict(
                name=str(name),
                file=i,
                species=title,
                stamp=stamp,
                seconds=sec,
                low=lo,
                high=hi,
                scale="原始参比" if raw else "RHE",
                unit=unit,
                shape=o.get("shape", "diffusion"),
                signal=signal,
            )
            if m is not None:
                rec.update(slope=m, intercept=b, concentrationUnit=o.get("xunit", ""))
            j, count = pick_index(
                [p["E"] for p in hits],
                [p["height"] for p in hits],
                lo,
                hi,
                o.get("policy", "first"),
                integer(o.get("ordinal", 1), "峰序号"),
            )
            rec["count"] = count
            if j is None:
                rec["warning"] = error or ("未检出符合条件的峰" if not count else "指定峰序号超出范围")
            else:
                rec.update(hits[j])
                value = rec["height"] * GAIN[scale]
                rec["response"] = abs(value) if o.get("absolute", False) else value
                val = rec["response"]
                if m is not None:
                    val = rec["concentration"] = inverse(val, m, b)
                hints = [error] if error else []
                if m is not None and val < 0:
                    hints.append("负浓度，请检查空白、方向和标定范围")
                if count > 1:
                    hints.append(f"窗口内 {count} 个候选峰")
                rec["warning"] = " · ".join(hints)
                if not error:
                    x.append(sec if ts else i)
                    y.append(val)
            rows.entries.append(rec)
            if rec["warning"]:
                warnings.append(f"{name} · {title} · {rec['warning']}")
        if x:
            rows.append((title, np.asarray(x, float), np.asarray(y, float), None))
            rows.tags.append("trend" if len(x) == len(items) else "gaps")
    ok = sum(len(r[1]) for r in rows)
    rows.stats = dict(
        total=len(rows.entries), n=ok, missing=len(rows.entries) - ok, unit=unit, shift=shift
    )
    if not raw:
        warnings.insert(0, f"统一使用当前 RHE 换算，偏移 {shift:+.6g} V，请核对各文件的参比与条件")
    return labels, rows, [f"{len(items)} 条曲线　·　{len(specs)} 组分　·　{ok} 个有效结果"] + warnings


def responses(items, o, source):
    """Send the same point-by-point result as the measuring pane to a calibration sheet."""
    if not items:
        raise ValueError("先选择用于标定的扫描或计时电流曲线")
    manual = o.get("mode") == "window"
    if manual and not o.get("fromX") and not o.get("toX"):
        raise ValueError("请先在主图选取测量区间")
    opts = dict(
        o,
        paper={"unit": "A"},
        area="",
        r=o.get("r", "") if manual else "",
        cycle="",
        relationship="curve",
    )
    if o.get("mode") == "manual":
        from voltlab.analysis.peaks import manual as manual_studio

        _, rows, _ = manual_studio.calculate(items, opts, False)
    elif manual:
        _, rows, _ = measure(items, opts)
    else:
        _, rows, _ = automatic(items, opts)
    candidates = [[] for _ in items]
    units = set()
    field = source.get("field", "current")
    scale = source.get("unit", "µA")
    if scale not in GAIN:
        raise ValueError("信号单位无效")
    for ii, (_, d) in enumerate(rows.metrics):
        i = ii if manual else int(d["曲线"]) - 1
        loc = next((d[k] for k in ("Ep / V", "Ew / V", "tp / s", "tw / s") if k in d), None)
        unit = scale
        if field == "charge":
            value = next(
                (
                    d[k]
                    for k in ("电量 / C", "有符号净电量 / C", "区间电量 / C", "净电量 / C")
                    if d.get(k) is not None
                ),
                None,
            )
            unit = "C"
        elif field == "area":
            value = next((d[k] for k in ("面积 / (V A)", "Ah / V·A", "Ap / V·A") if k in d), None)
            unit = "V A"
        elif field == "current":
            value = next(
                (d[k] for k in ("ip / A", "iw / A", "净峰电流 / A", "时间均值 / A") if k in d), None
            )
        else:
            raise ValueError("请选择峰高、积分电量或峰面积")
        if value is None:
            continue
        value = float(value) * (GAIN[unit] if unit in GAIN else 1.0)
        if source.get("absolute", True):
            value = abs(value)
        units.add(unit)
        if len(units) > 1:
            raise ValueError("单位不一致，不能合在同一条标定曲线")
        meta = dict(
            file=str(items[i][0]),
            point=d,
            absolute=bool(source.get("absolute", True)),
            unit=unit,
            shift=opts.get("shift"),
            recipe=opts.get("recipe", []),
        )
        where = str(d.get("扫描段", "")) + " 段 · " if "扫描段" in d else ""
        where += (
            f"{loc:.5g} " + ("s" if "tp / s" in d or "tw / s" in d else "V")
            if loc is not None
            else "区间均值"
        )
        candidates[i].append(
            dict(
                location=where,
                y=value,
                unit=unit,
                origin=json.dumps(meta, ensure_ascii=False, default=lambda v: float(v)),
            )
        )
    if not units:
        raise ValueError("当前测量结果没有所选物理量，请核对区间、扫速或峰形")
    return dict(
        rows=[dict(name=str(name), choices=hits) for (name, _), hits in zip(items, candidates)],
        unit=next(iter(units)),
    )


def calculate(items, o, allow_empty=False):
    config = o["quant"]
    if config["method"] not in ("time", "report"):
        return compute(config)
    shift = (
        reference(o["ref"]) if config.get("scale") == "rhe" and o.get("basis", "raw") == "raw" else 0.0
    )
    if config.get("scale") == "reference" and o.get("basis") == "rhe":
        raise ValueError("原始数据已标为 RHE，请将报告窗口设为 RHE")
    result = report(items, config, shift)
    if not result[1] and not allow_empty:
        raise ValueError(result[2][1] if len(result[2]) > 1 else "没有可显示的报告项目")
    return result
