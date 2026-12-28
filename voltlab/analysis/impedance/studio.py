"""EIS workspace, including a reproducible link from fitted parameters to their spectrum."""

import hashlib
import json

import numpy as np

from voltlab.formats.dataio import TraceName
from voltlab.reporting.datagrid import literal
from voltlab.analysis.fitting import FitJob
from voltlab.analysis.impedance import model as impedance
from voltlab.formats import imp_file


def signature(item, options):
    _, f, z = impedance.spectrum(item)
    model = impedance.normalize(options["model"])
    for e in model["elements"]:
        e.pop("pos", None)
    payload = json.dumps([model, options.get("weight", "modulus")], sort_keys=True, ensure_ascii=False)
    digest = hashlib.sha256(payload.encode())
    for values in [f.astype("<f8"), z.astype("<c16"), impedance.selection(f, options)]:
        digest.update(values.tobytes())
    return digest.hexdigest()


def evaluate(items, options, partial=False):
    o = dict(options, partial=partial)
    o["fitted"] = bool(len(items) == 1 and o.get("match") and o["match"] == signature(items[0], o))
    result = impedance.evaluate(items, o)
    rows = result[1]
    rows.fitted = o["fitted"]
    if not o["fitted"]:
        result[2].insert(0, "模型对照 · 当前谱未按这组参数拟合")
    return result


def solve(item, o, notify, cancel):
    result = impedance.fit(item, o["model"], o, notify, cancel)
    result["match"] = signature(item, dict(o, model=result["model"]))
    return result


def simulate(model, settings):
    f = impedance.grid(**{k: settings[k] for k in ("high", "low", "density") if k in settings})
    c = impedance.Circuit(model)
    z = c.solve(f)
    name = TraceName(f"模拟阻抗 · {len(c.parts)} 个元件")
    name.technique = "IMP"
    name.metadata = {
        "数据来源": "独立电路模拟 · 非仪器采集",
        "频率范围": f"{f.max():.6g} 到 {f.min():.6g} Hz，{len(f)} 点",
        "数值约定": impedance.LAWS[c.model["law"]],
        "等效电路": json.dumps(c.model, ensure_ascii=False),
    }
    return name, ("Z", z.real, -z.imag, f)


def generate(model, settings, view):
    item = simulate(model, settings)
    _, f, z = impedance.spectrum(item)
    if view == "bode":
        data = (("Frequency (Hz)", "|Z| (Ω)"), [("Model", f, abs(z), None)], [])
    elif view == "phase":
        data = (("Frequency (Hz)", "−Phase angle (°)"), [("Model", f, -np.angle(z, deg=True), None)], [])
    else:
        rows = impedance.ImpedanceRows()
        rows.append(("Model", z.real, -z.imag, f))
        rows.styles.append("model")
        rows.fitted = False
        data = (("Z′ (Ω)", "−Z″ (Ω)"), rows, [])
    return data


def spreadsheet(wb, rows):
    p = wb.create_sheet("电路参数")
    p.freeze_panes = "B2"
    for col in "ABCDEFGHIJKLMN":
        p.column_dimensions[col].width = 18
    p.column_dimensions["A"].width = 32
    p.append(
        [
            "数据",
            "元件名",
            "类型",
            "节点 A",
            "节点 B",
            "参数",
            "单位",
            "数值",
            "锁定",
            "下限",
            "上限",
            "标准误",
            "状态",
        ]
    )
    for d in rows.details:
        for v in d["parameters"]:
            p.append(
                [
                    literal(d["file"]),
                    literal(v["name"]),
                    v["kind"],
                    v["a"],
                    v["b"],
                    v["label"],
                    v["unit"],
                    v["value"],
                    v["fixed"],
                    v["lower"],
                    v["upper"],
                    v["se"],
                    "已拟合" if rows.fitted else "模型对照",
                ]
            )
    for i, (name, f, z, pred, used) in enumerate(rows.spectra, 1):
        ws = wb.create_sheet("阻抗残差" + str(i))
        ws.freeze_panes = "D3"
        for col in "ABCDEFGHIJKLMN":
            ws.column_dimensions[col].width = 21
        info = rows.details[i - 1]
        ws.append(
            [
                literal(str(name)),
                "RMSE / Ω",
                info["rmse"],
                "加权 RMS",
                info["weighted"],
                "有效秩",
                info["rank"],
                "自由参数数",
                info["free"],
                "条件数",
                info["condition"],
                " · ".join(info["warning"]),
            ]
        )
        ws.append(
            [
                "原始点号",
                "f / Hz",
                "纳入统计",
                "测量 Re / Ω",
                "测量 Im / Ω",
                "模型 Re / Ω",
                "模型 Im / Ω",
                "模型−数据 Re / Ω",
                "模型−数据 Im / Ω",
                "ΔRe / |Z| (%)",
                "ΔIm / |Z| (%)",
            ]
        )
        for n, (f0, zz, pp, flag) in enumerate(zip(f, z, pred, used), 1):
            d = pp - zz
            ws.append(
                [
                    n,
                    f0,
                    bool(flag),
                    zz.real,
                    zz.imag,
                    pp.real,
                    pp.imag,
                    d.real,
                    d.imag,
                    100 * d.real / abs(zz) if zz else None,
                    100 * d.imag / abs(zz) if zz else None,
                ]
            )


class Workspace:
    def __init__(self):
        self.job = None

    def stop(self):
        if self.job:
            self.job.cancel.set()

    def call(self, cmd, p, api, frame, save):
        if cmd == "eisCatalog":
            return impedance.catalog()
        if cmd == "eisLayout":
            from voltlab.analysis.impedance.layout import position

            return position(p["model"], p.get("mode"), p.get("direction"))
        if cmd == "eisSave":
            model = p["model"]
            if p.get("format") == "imp":
                return save("Circuit.imp", imp_file.pack(model))
            return save("Circuit.json", imp_file.dump(model))
        if cmd == "eisPoll":
            if self.job is None:
                raise ValueError("没有启动拟合")
            return self.job.status(bool(p and p.get("stop")))
        if cmd == "eisGenerate":
            return api._add([simulate(p["model"], p["grid"])])
        if cmd == "eisValidate":
            return impedance.Circuit(p["model"]).model
        index = p.get("id")
        if index is not None:
            index = impedance.integer(index, "数据编号", 0, len(api._items) - 1)
            item = api._items[index]
        if cmd == "eisPreview":
            o = p["circuit"]
            if index is None:
                result = generate(o["model"], p["grid"], o.get("view"))
            else:
                result = evaluate([item], o)
            return frame(
                result,
                dict(
                    paper={
                        "layout": "single",
                        "legend": "auto" if o.get("view") in ("residual", "relative") else "off",
                    }
                ),
            )
        if index is None:
            raise ValueError("请选择一条阻抗谱")
        if cmd == "eisEstimate":
            return impedance.estimate(item, p["preset"])
        if cmd == "eisStart":
            if self.job and self.job.thread.is_alive():
                raise ValueError("有拟合尚未结束")
            self.job = FitJob(solve, item, p["circuit"])
            return True
        raise ValueError("未知阻抗操作")
