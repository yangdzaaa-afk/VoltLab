"""Declarative one-electron and mass action steps for independent CV modelling.

Concentrations are mol/L in solution or mol/cm² on an immobile surface.
k0 is cm/s or s⁻¹. Reactions containing '- e' are normalized to the reduction
direction before applying the cathodic transfer coefficient. No eval / macros.
"""

import copy
import math
import re

import numpy as np
from scipy.optimize import least_squares
from scipy.linalg import null_space

F = 96485.33212
R = 8.31446261815324
PRESETS = {
    "E": "A+e=B",
    "EE": "A+e=B B+e=C",
    "EEE": "A+e=B B+e=C C+e=D",
    "EEEE": "A+e=B B+e=C C+e=D D+e=F",
    "CE": "A=B B+e=C",
    "EC": "A+e=B B=C",
    "EC′": "A+e=B B=A",
    "ECE": "A+e=B B=C C+e=D",
    "ECEC": "A+e=B B=C C+e=D D=F",
    "Square": "A+e=B C+e=D A=C B=D A+D=C+B",
    "EC₂": "A+e=B B+B=C",
    "EC′₂": "A+e=B B+C=A+D",
}


def number(v, minimum, maximum, label, integer=False):
    try:
        if not isinstance(v, bool) and minimum <= float(v) <= maximum:
            if not integer:
                return float(v)
            if float(v).is_integer():
                return int(v)
    except (ValueError, TypeError, OverflowError):
        pass
    raise ValueError(
        f"{label}请填 {minimum:g} 至 {maximum:g} 之间的" + ("整数" if integer else "有限数值")
    )


def parse(text):
    if not isinstance(text, str) or len(text) > 2048:
        raise ValueError("机理文本过长")
    steps = []
    species = []
    for i, raw in enumerate(re.split(r"[;；\n]", text), 1):
        s = re.sub(r"\s", "", raw).upper().replace("−", "-").replace("⇌", "=").replace("→", "=")
        if not s:
            continue
        if len(steps) >= 11:
            raise ValueError("机理最多 11 步")
        match = re.fullmatch(r"([A-DF-Z])([+-])E=([A-DF-Z])", s)
        electron = match is not None
        if electron:
            a, sign, b = match.groups()
            lhs, rhs = a, b
            s = s.replace("E", "e")
            if sign == "-":
                lhs, rhs = b, a
        elif re.fullmatch(r"[A-DF-Z](\+[A-DF-Z])?=[A-DF-Z](\+[A-DF-Z])?", s):
            lhs, rhs = s.replace("+", "").split("=")
        else:
            raise ValueError(f"第 {i} 行请按 A+e=B、A-e=B 或 A+B=C+D 填写。e 只表示电子")
        if set(lhs) & set(rhs):
            raise ValueError(f"第 {i} 行两侧有相同物种，请先约去")
        for letter in s:
            if letter.isupper() and letter not in species:
                species.append(letter)
        if len(species) > 9:
            raise ValueError("最多支持 9 种物种")
        steps.append(dict(eq=s, left=lhs, right=rhs, electro=electron))
    if not any(q["electro"] for q in steps):
        raise ValueError("机理至少包含一步电子转移")
    return steps, species


def mechanism(text, system="diffusion"):
    steps, names = parse(text)
    ads = system == "surface"
    base = 1e-10 if ads else 0.001
    potentials = sum(r["electro"] for r in steps)
    num = 0
    for j, q in enumerate(steps):
        if q["electro"]:
            q.update(k=10.0 if ads else 0.05, p=round(((potentials - 1) / 2 - num) * 0.1, 6), alpha=0.5)
            num += 1
        else:
            q.update(
                k=0.5 / base ** (len(q["left"]) - 1),
                p=0 if q["eq"] == "B=A" else 0.1 / base ** (len(q["right"]) - 1),
                alpha=0.5,
            )
    species = [dict(name=k, c=base if i == 0 else 0.0, d=1e-5) for i, k in enumerate(names)]
    if "B+C=A+D" in [q["eq"] for q in steps]:
        species[names.index("C")]["c"] = base
    return dict(steps=steps, species=species)


def preset(key="E", system="diffusion"):
    if key not in PRESETS:
        raise ValueError("未知机理")
    return dict(
        schema=1,
        name=key,
        system=system,
        sign="cathodic",
        area=0.07,
        temp=25.0,
        ru=0.0,
        cdl=0.0,
        init=0.3,
        high=0.3,
        low=-0.3,
        positive=False,
        rate=0.1,
        segments=2,
        step=0.001,
        grid="normal",
        equilibrium=False,
        resolve=True,
        dimensionless=False,
        fit=dict(vary=["r0.k", "r0.p"], skip=1, limit=80, target=0.0, low="", high=""),
        **mechanism(PRESETS[key].replace(" ", "\n"), system),
    )


def validate(doc):
    if not isinstance(doc, dict) or doc.get("schema", 1) != 1:
        raise ValueError("未知的模拟设置版本")
    o = copy.deepcopy(doc)
    if o.get("system") not in ("diffusion", "surface") or o.get("sign") not in ("cathodic", "anodic"):
        raise ValueError("请选择体系和电流方向")
    if o.get("grid") not in ("fast", "normal", "fine"):
        raise ValueError("请选择计算精度")
    for k in ("positive", "equilibrium", "resolve", "dimensionless"):
        if not isinstance(o.get(k, False), bool):
            raise ValueError("请检查模拟选项")
        o[k] = o.get(k, False)
    fit = o.setdefault("fit", {})
    if (
        not isinstance(fit, dict)
        or not isinstance(fit.get("vary", []), list)
        or not isinstance(fit.get("bounds", {}), dict)
    ):
        raise ValueError("拟合选项格式不正确")
    fit.setdefault("vary", [])
    for k, v in [("skip", 1), ("limit", 80), ("target", 0), ("low", ""), ("high", "")]:
        fit.setdefault(k, v)
    o["name"] = re.sub(r"[\x00-\x1f]", " ", str(o.get("name", "CV")))[:64] or "CV"
    for k, lo, hi, label in [
        ("area", 1e-10, 1e6, "面积"),
        ("temp", -100, 300, "温度"),
        ("ru", 0, 1e10, "未补偿电阻"),
        ("cdl", 0, 1e10, "总电容"),
        ("init", -10, 10, "起始电位"),
        ("high", -10, 10, "上限"),
        ("low", -10, 10, "下限"),
        ("rate", 1e-6, 2e4, "扫速"),
        ("step", 1e-5, 0.06400001, "采样间隔"),
        ("segments", 1, 1000000, "扫描段数"),
    ]:
        o[k] = number(o.get(k), lo, hi, label, k == "segments")
    if o["high"] - o["low"] < 0.00999999 or not o["low"] <= o["init"] <= o["high"]:
        raise ValueError("上下限至少相隔 10 mV，且应包含起始电位")
    if o["init"] in (o["high"], o["low"]):
        o["positive"] = o["init"] == o["low"]
    if not isinstance(o.get("steps"), list) or not isinstance(o.get("species"), list):
        raise ValueError("缺少物种或反应步骤")
    if not 1 <= len(o["steps"]) <= 11 or not 2 <= len(o["species"]) <= 9:
        raise ValueError("请核对物种和反应数")
    if not all(isinstance(q, dict) for q in o["species"] + o["steps"]):
        raise ValueError("反应数据格式不正确")
    steps, names = parse("\n".join(str(q.get("eq", "")) for q in o["steps"]))
    if names != [q.get("name") for q in o["species"]] or len(steps) != len(o["steps"]):
        raise ValueError("机理与物种表不一致，请重新解析")
    for i, (q, raw) in enumerate(zip(steps, o["steps"]), 1):
        if not q["electro"] and o["system"] == "surface" and len(q["left"]) != len(q["right"]):
            raise ValueError(f"第 {i} 步未守恒表面位点。请显式写出空位物种")
        q["k"] = number(raw.get("k"), 0, 1e20, "第 %d 步速率" % i)
        q["p"] = number(
            raw.get("p"),
            -10 if q["electro"] else 0,
            10 if q["electro"] else 1e20,
            "第 %d 步电位或反向速率" % i,
        )
        q["alpha"] = number(raw.get("alpha", 0.5) if q["electro"] else 0.5, 0, 1, "转移系数")
    if not any(q["k"] > 0 and q["electro"] for q in steps):
        raise ValueError("至少启用一个电子转移反应")
    o["steps"] = steps
    for q in o["species"]:
        q["c"] = number(q.get("c"), 0, 1e6, "浓度")
        q["d"] = number(q.get("d", 1e-5), 1e-15, 1, "扩散系数") if o["system"] == "diffusion" else 1e-5
    if not any(q["c"] > 0 for q in o["species"]):
        raise ValueError("初始浓度不能全为零")
    return o


class Network:
    def __init__(self, o):
        self.o = o
        names = [q["name"] for q in o["species"]]
        steps = o["steps"]
        self.c = np.array([q["c"] for q in o["species"]], float)
        self.d = np.array([q["d"] for q in o["species"]], float)
        self.f = F / (R * (o["temp"] + 273.15))
        self.surface = o["system"] == "surface"
        self.count = n = len(names)
        self.derived = []
        self.stoich = S = np.zeros((n, len(steps)))
        self.mass = []
        self.et = []
        prior = []
        lnK = []
        for j, q in enumerate(steps):
            lhs = tuple(names.index(c) for c in q["left"])
            rhs = tuple(names.index(c) for c in q["right"])
            for i in lhs:
                S[i, j] -= 1
            for i in rhs:
                S[i, j] += 1
            et = q["electro"]
            k, p = q["k"], q["p"]
            if (et and k > 0) or (not et and k > 0 and p > 0):
                vec = np.r_[S[:, j], -int(et)]
                const = self.f * p if et else math.log(k) - math.log(p)
                if prior and np.linalg.matrix_rank(np.array(prior + [vec])) == len(prior):
                    weights = np.linalg.lstsq(np.array(prior).T, vec, rcond=None)[0]
                    target = float(weights @ lnK)
                    if abs(target - const) > 1e-6 and not o["resolve"]:
                        raise ValueError(f"第 {j + 1} 步与已有热力学循环矛盾，请检查平衡常数或允许推算")
                    if abs(target) > 650:
                        raise ValueError("反应平衡常数超出数值范围")
                    p = target / self.f if et else k * math.exp(-target)
                    if (et and abs(p) > 10) or (not et and not 0 < p <= 1e20):
                        raise ValueError("推算得到的电位或反向速率超出范围")
                    self.derived.append(dict(index=j, value=p, old=q["p"]))
                    q["p"] = p
                else:
                    prior.append(vec)
                    lnK.append(const)
            if et and k > 0:
                self.et.append((lhs[0], rhs[0], k, p, q["alpha"], j))
            if not et and (k or p):
                self.mass.append((lhs, rhs, k, p, j))
        self.matrix = S[:, [q[-1] for q in self.et]]
        # A positive conserved combination is needed for a closed surface.
        if self.surface and np.any(S.sum(axis=0) != 0):
            raise ValueError("总表面位点不守恒")

    def at_equilibrium(self, e):
        # Restrict detailed balance to species reachable from the initial feed.
        active = set(np.flatnonzero(self.c))
        terms = []
        for a, b, k, p, alpha, j in self.et:
            terms.append(((a,), (b,), self.f * (p - e), j))
        for a, b, k, p, j in self.mass:
            if not k * p:
                raise ValueError("含单向化学步骤，无法用详细平衡初始化。请使用给定浓度")
            terms.append((a, b, math.log(k) - math.log(p), j))
        while True:
            count = len(active)
            for a, b, _, _ in terms:
                if active.issuperset(a) or active.issuperset(b):
                    active.update(a + b)
            if len(active) == count:
                break
        idx = sorted(active)
        terms = [v for v in terms if active.issuperset(v[0] + v[1])]
        if not terms:
            return self.c.copy()
        M = self.stoich[np.ix_(idx, [v[-1] for v in terms])].T
        target = np.array([v[2] for v in terms])
        invariants = null_space(M).T
        if not len(invariants):
            raise ValueError("没有独立浓度守恒量，无法求封闭体系平衡")
        scale = max(self.c)
        original = self.c[idx] / scale
        totals = invariants @ original
        target = target - M.sum(axis=1) * math.log(scale)

        def residual(z):
            return np.r_[M @ z - target, invariants @ np.exp(z) - totals]

        def jac(z):
            return np.vstack((M, invariants * np.exp(z)))

        seed = np.linalg.lstsq(M, target, rcond=None)[0]
        seed -= max(seed)
        result = least_squares(
            residual,
            np.clip(seed, -590, 0),
            jac=jac,
            bounds=(-600, 35),
            max_nfev=1000,
            gtol=1e-12,
            ftol=1e-12,
            xtol=1e-12,
        )
        if max(abs(result.fun)) > 1e-7:
            raise ValueError("无法同时满足详细平衡与守恒约束，请检查闭合反应和起始电位")
        c = np.zeros(self.count)
        c[idx] = np.exp(result.x) * scale
        return c
