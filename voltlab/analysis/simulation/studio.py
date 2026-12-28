"""CV workbench. Source data remain immutable. Model traces carry their settings."""

import json
import math
import numpy as np

from voltlab.formats.dataio import TraceName
from voltlab.reporting.datagrid import literal
from voltlab.analysis.simulation.chemistry import validate, PRESETS, preset, mechanism, Network, number
from voltlab.analysis.simulation.model import simulate
from voltlab.analysis.simulation import fit as cv_fit
from voltlab.formats import cv_file
from voltlab.analysis.fitting import FitJob
from voltlab.analysis.processing import derive
from voltlab.experiments.station import reference


class Lines(list):
    pass


def potential_label():
    return "Potential (V vs. RHE)"


def trace(q):
    o = q["settings"]
    name = TraceName("模拟 CV · " + o["name"])
    name.technique = "CV"
    name.scan = o["rate"] * 1000
    name.source = {
        "t / s": q["t"],
        "界面电位 / V": q["u"],
        "法拉第电流 / A": q["far"],
        "充电电流 / A": q["cap"],
    }
    unit = "M" if o["system"] == "diffusion" else "mol cm⁻²"
    for i, s in enumerate(o["species"]):
        name.source[s["name"] + " 表面浓度 / " + unit] = q["surface"][:, i]
    name.metadata = {
        "数据来源": "独立数值模拟 · 非仪器采集",
        "机理": "；".join(r["eq"] for r in o["steps"]),
        "电流方向": "还原为正" if o["sign"] == "cathodic" else "氧化为正",
        "原始电位": "相对于所选参比",
        "扫速 / mV s⁻¹": name.scan,
        "温度 / °C": o["temp"],
        "面积 / cm²": o["area"],
        "计算步数": q["steps"],
        "网格点数": len(q["distance"]),
        "模拟设置": json.dumps(o, ensure_ascii=False, allow_nan=False),
    }
    return name, ("E", q["e"], q["i"], None)


def prepare_data(items, options):
    shift = reference(options["ref"])
    data = (
        cv_fit.measured(items, shift, options.get("basis") == "rhe", options.get("rate")) if items else []
    )
    return shift, data


def evaluate(options, data, cancel=None, notify=None, fit=False):
    cfg = validate(options["settings"])
    stats = options.get("stats")
    if fit:
        if not data:
            raise ValueError("请先选择实验曲线")
        stats = cv_fit.fit(cfg, data, notify, cancel)
        cfg = stats["settings"]
    if not data or not stats or stats["match"] != cv_fit.signature(cfg, data):
        stats = None
    if data:
        mask = cv_fit.selection(data, cfg["fit"])
    else:
        mask = [None]
    values = []
    for i, sweep in enumerate(data or [None]):

        def report(progress, total):
            if notify:
                notify(dict(curve=i + 1, points=total, sample=progress))

        q = simulate(cfg, *((sweep[1], sweep[3]) if sweep else ()), cancel=cancel, progress=report)
        values.append(q)
    return dict(settings=values[0]["settings"], stats=stats, records=values, source=data, mask=mask)


def describe(out):
    def metrics(q, index):
        rmse = None
        measured = out["source"]
        if measured:
            mask = out["mask"][index]
            rmse = float(np.linalg.norm((q["i"] - measured[index][2])[mask]) / math.sqrt(len(mask)))
        return dict(
            n=len(q["e"]),
            name=measured[index][0] if measured else "模拟",
            rate=measured[index][3] if measured else q["settings"]["rate"],
            nodes=len(q["distance"]),
            steps=q["steps"],
            times=q["t"][q["keep"]].tolist(),
            max=float(max(q["i"])),
            min=float(min(q["i"])),
            rmse=rmse,
            notes=q["notes"],
        )

    first = out["records"][0]
    return dict(
        rows=[metrics(q, i) for i, q in enumerate(out["records"])],
        initial=first["initial"].tolist(),
        stats=out["stats"],
        settings=out["settings"],
        derived=first["derived"],
    )


def graph(out, style, shift):
    series = Lines()
    series.cv = out
    series.cv_shift = shift
    series.cv_tags = []
    series.cv_windows = []
    o = out["settings"]
    view = style.get("view", "current")
    data = out["source"]
    focus = int(style.get("index") or 0)
    focus = max(0, min(focus, len(out["records"]) - 1))
    q = out["records"][focus]

    def add(name, x, y, tag="line"):
        series.append((name, x, y, None))
        series.cv_tags.append(tag)

    unit = "Current (A)"
    xlabel = potential_label()
    notes = list(dict.fromkeys(s for rec in out["records"] for s in rec["notes"]))
    if view == "current":
        for i, r in enumerate(out["records"]):
            x = r["e"] + shift
            factor = r["factor"] if o["dimensionless"] else 1.0
            if data:
                name, _, y, rate = data[i]
                prefix = f"{rate * 1e3:g} " if len(data) > 1 else ""
                add(prefix + "Data", x, y / factor, "data")
                add(
                    prefix + ("Fit" if out["stats"] and out["stats"]["converged"] else "Model"),
                    x,
                    r["i"] / factor,
                    "model",
                )
                if len(data) == 1:
                    mask = out["mask"][i]
                    if len(mask) and (
                        o["fit"].get("low") not in ("", None) or o["fit"].get("high") not in ("", None)
                    ):
                        series.cv_windows.extend([min(x[mask]), max(x[mask])])
                diff = (r["i"] - y)[out["mask"][i]]
                notes.append(f"{name} · RMSE {np.linalg.norm(diff) / math.sqrt(len(diff)):.5g} A")
            else:
                add("CV", x, r["i"] / factor)
        if o["dimensionless"]:
            unit = "Dimensionless current"
    elif view == "components":
        for k, t in [("i", "Total"), ("far", "Faradaic"), ("cap", "Charging")]:
            add(t, q["e"] + shift, q[k])
    elif view == "residual":
        if not data:
            raise ValueError("请先选择要比较的曲线")
        xlabel = "Time (s)"
        for i, r in enumerate(out["records"]):
            name, _, y, rate = data[i]
            add(f"{rate * 1e3:g} mV/s", r["t"], r["i"] - y, "residual")
    elif view == "potential":
        xlabel = "Time (s)"
        unit = potential_label()
        add("Applied", q["t"], q["e"] + shift)
        add("Surface", q["t"], q["u"] + shift, "dashed")
    elif view in ("profile", "surface"):
        ads = o["system"] == "surface"
        if view == "profile" and ads:
            raise ValueError("固定吸附层没有溶液扩散剖面")
        point = max(0, min(int(style.get("sample") or 0), len(q["keep"]) - 1))
        unit = "Surface concentration (pmol/cm²)" if ads else "Concentration (mM)"
        xlabel = "Distance (µm)" if view == "profile" else "Time (s)"
        for i, s in enumerate(o["species"]):
            if view == "surface":
                add(s["name"], q["t"], q["surface"][:, i] * (1e12 if ads else 1e3))
            else:
                add(s["name"], q["distance"] * 1e4, q["profiles"][point, :, i] * 1e3)
        if view == "profile":
            j = q["keep"][point]
            series.title = f"t = {q['t'][j]:.4g} s    E = {q['e'][j] + shift:.4f} V vs. RHE"
    else:
        raise ValueError("未知的 CV 显示方式")
    if unit == "Current (A)":
        largest = max(np.max(abs(y)) for _, _, y, _ in series)
        scale, tag = next(
            (s, t)
            for s, t in [(1, "A"), (1e3, "mA"), (1e6, "µA"), (1e9, "nA"), (1e12, "pA")]
            if largest * s >= 1 or s == 1e12
        )
        for i, (name, x, y, f) in enumerate(series):
            series[i] = name, x, y * scale, f
        unit = ("Model − data" if view == "residual" else "Current") + " (" + tag + ")"
    series.summary = describe(out)
    return (xlabel, unit), series, notes


def render_trace(ax, rows, i, x, y, color, label):
    tag = rows.cv_tags[i]
    if i == 0:
        for potential in rows.cv_windows:
            ax.axvline(potential, ls=":", color="#607785", linewidth=1.3)
        if tag == "residual":
            ax.axhline(0, ls="--", color="#607785", linewidth=1.3)
    if tag == "data":
        ax.plot(
            x,
            y,
            marker="o",
            markevery=max(1, len(y) // 130),
            mfc="none",
            ms=4.5,
            linestyle="none",
            color=color,
            label=label,
            markeredgewidth=1.15,
        )
    else:
        ax.plot(
            x,
            y,
            color=color,
            label=label,
            lw=1.8 if tag == "model" else 2,
            ls="--" if tag == "dashed" else "-",
        )


def spreadsheet(wb, rows):
    out = rows.cv
    o = out["settings"]
    sheet = wb.create_sheet("CV 模型")
    sheet.freeze_panes = "B2"
    for col in "ABCDEFGHI":
        sheet.column_dimensions[col].width = 22
    sheet.append(["机理", literal(o["name"]), "体系", o["system"], "电流符号", o["sign"]])
    sheet.append(["RHE 偏移 / V", rows.cv_shift, "温度 / °C", o["temp"], "面积 / cm²", o["area"]])
    sheet.append(["Ru / Ω", o["ru"], "总 Cdl / µF", o["cdl"], "计算精度", o["grid"]])
    sheet.append(["反应式", "正向 k 或 k⁰", "E°′ / V 或反向 k", "阴极 α", "约束"])
    for i, r in enumerate(o["steps"]):
        sheet.append(
            [
                r["eq"],
                r["k"],
                r["p"],
                r["alpha"] if r["electro"] else None,
                "由平衡关系推算" if any(d["index"] == i for d in out["records"][0]["derived"]) else "",
            ]
        )
    unit = "M" if o["system"] == "diffusion" else "mol/cm²"
    sheet.append(["物种", "输入 / " + unit, "起始 / " + unit, "扩散系数 / cm² s⁻¹"])
    for s, c in zip(o["species"], out["records"][0]["initial"]):
        sheet.append([s["name"], s["c"], c, s["d"] if o["system"] == "diffusion" else None])
    stats = out.get("stats")
    if stats:
        sheet.append(["收敛", stats["converged"], "条件数", stats["condition"], "秩", stats["rank"]])
        sheet.append(
            ["目标点数", stats["n"], "RMSE / A", stats["rmse"], "二范数 ÷ N / A", stats["error"]]
        )
        for s in stats["warnings"]:
            sheet.append([s])
        sheet.append(["变量", "单位", "起始值", "拟合值", "标准误"])
        for d in stats["parameters"]:
            sheet.append([d[k] for k in ("label", "unit", "initial", "estimate", "se")])
    else:
        sheet.append(["模型对照 · 未在当前数据上拟合"])
    for i, q in enumerate(out["records"]):
        measured = out["source"][i] if out["source"] else None
        ws = wb.create_sheet("CV 数值" + str(i + 1))
        ws.freeze_panes = "D3"
        t = q["t"]
        ws.append(
            [
                "数据",
                literal(measured[0]) if measured else "独立模拟",
                "扫速 / V s⁻¹",
                measured[3] if measured else o["rate"],
            ]
        )
        ws.append(
            [
                "时间 / s",
                "施加电位 / V",
                "界面电位 / V",
                "E / V RHE",
                "法拉第 / A",
                "充电 / A",
                "模型 / A",
                "输入 / A",
                "模型减输入 / A",
                "拟合区间及取点",
            ]
            + [s["name"] + " 表面 / " + unit for s in o["species"]]
        )
        column = np.zeros(len(t), bool)
        if measured:
            column[out["mask"][i]] = True
        for j, time in enumerate(t):
            obs = measured[2][j] if measured else None
            ws.append(
                [
                    time,
                    q["e"][j],
                    q["u"][j],
                    q["e"][j] + rows.cv_shift,
                    q["far"][j],
                    q["cap"][j],
                    q["i"][j],
                    obs,
                    q["i"][j] - obs if measured else None,
                    bool(column[j]),
                    *q["surface"][j],
                ]
            )
        if o["system"] == "diffusion":
            ws = wb.create_sheet("CV 剖面" + str(i + 1))
            ws.freeze_panes = "D2"
            ws.append(["时间 / s", "E / V RHE", "距离 / µm"] + [s["name"] + " / M" for s in o["species"]])
            for j, profile in zip(q["keep"], q["profiles"]):
                for dist, values in zip(q["distance"], profile):
                    ws.append([t[j], q["e"][j] + rows.cv_shift, dist * 1.0e4, *values])


def calculate(items, o):
    settings = o["cvmodel"]
    shift, data = prepare_data(items, dict(ref=o["ref"], basis=o["basis"], rate=settings.get("rate")))
    return graph(evaluate(settings, data), settings, shift)


class Workspace:
    def __init__(self):
        self.job = None
        self.result = None
        self.shift = 0.0

    def stop(self):
        if self.job:
            self.job.cancel.set()

    def run(self, options, data, fit, notify, cancel):
        output = evaluate(options, data, fit=fit, notify=notify, cancel=cancel)
        if not cancel.is_set():
            self.result = output
        return describe(output)

    @staticmethod
    def items(p, api):
        ids = p.get("ids", [])
        if not isinstance(ids, list) or any(type(j) != int or j < 0 or j >= len(api._items) for j in ids):
            raise ValueError("请重新选择曲线")
        items = [api._items[j] for j in ids]
        if items and p.get("recipe"):
            items = derive(items, p)
        return items

    def call(self, cmd, p, api, frame, save, book):
        if cmd == "cvCatalog":
            return list(PRESETS)
        if cmd == "cvPreset":
            return preset(p["key"], p["system"])
        if cmd == "cvParse":
            return mechanism(p["text"], p["system"])
        if cmd == "cvRestore":
            items = self.items(p, api)
            text = (
                (getattr(items[0][0], "metadata", None) or {}).get("模拟设置")
                if len(items) == 1
                else None
            )
            return validate(json.loads(text)) if text else None
        if cmd == "cvSave":
            cfg = p["settings"]
            if p.get("format") == "sim":
                return save("Mechanism.sim", cv_file.pack(cfg))
            return save("Mechanism.json", cv_file.dump(cfg))
        if cmd == "cvInspect":
            cfg = validate(p["settings"])
            net = Network(cfg)
            return dict(
                settings=cfg,
                parameters=cv_fit.variables(cfg),
                derived=net.derived,
                equilibrium=net.at_equilibrium(cfg["init"]).tolist() if p.get("equilibrium") else None,
            )
        if cmd == "cvSuggest":
            shift, data = prepare_data(self.items(p, api), p)
            if not data:
                raise ValueError("请先选择曲线")
            suggestion = cv_fit.estimate(data)
            if not suggestion:
                raise ValueError("找不到两侧独立峰，请手动指定拟合范围")
            return suggestion
        if cmd == "cvStart":
            if self.job and self.job.thread.is_alive():
                raise ValueError("已有计算正在进行")
            shift, data = prepare_data(self.items(p, api), p)
            self.shift = shift
            self.result = None
            self.job = FitJob(self.run, p, data, bool(p.get("fit")))
            return True
        if cmd == "cvPoll":
            if not self.job:
                raise ValueError("没有启动模拟")
            return self.job.status(bool(p and p.get("stop")))
        if self.result is None:
            raise ValueError("请先计算")
        if cmd == "cvGraph":
            return frame(graph(self.result, p, self.shift), dict(paper=p.get("paper", {})))
        if cmd == "cvAdd":
            if self.result["source"]:
                raise ValueError("拟合请应用至分析，独立模拟才能作为新曲线")
            return api._add([trace(self.result["records"][0])])
        if cmd == "cvExport":
            from voltlab.reporting.paper import chart

            out = graph(self.result, p, self.shift)
            options = dict(mode="cvmodel", cvmodel=self.result["settings"], shift=self.shift)
            ext = p["format"]
            if ext == "xlsx":
                return save("CV.xlsx", book(out, [], options))
            if ext in ("png", "pdf", "svg"):
                return save("CV." + ext, chart(out, ext, p.get("paper", {})))
        raise ValueError("未知的 CV 模拟操作")
