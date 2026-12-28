"""EIS results, including a reproducible link from fitted parameters to their spectrum."""

import hashlib
import json

import numpy as np

from voltlab.analysis.impedance import model as impedance
from voltlab.data import TraceName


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
