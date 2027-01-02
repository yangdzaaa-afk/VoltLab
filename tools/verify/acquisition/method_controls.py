"""21.02 single-channel dialog fields, indexed by native numeric control ID.

Only a cross-reference for the offline verifier. A dialog edit limit is not a
drive limit, a complete validation rule, or proof that a control is enabled.
The maps use VoltLab keys, not vendor labels. Indexed editors deliberately
represent multiple fields, unlike scalar controls shared across bands.
"""

from dataclasses import dataclass

from voltlab.experiments.methods import METHODS


@dataclass(frozen=True)
class Dialog:
    resource: int
    controls: dict[int, str]


def _form(resource, *groups, **fields):
    refs = {}
    for group in (*groups, fields):
        for key, ids in group.items():
            for code in [ids] if isinstance(ids, int) else ids:
                if code in refs:
                    raise ValueError(f"{resource}: duplicate control {code}")
                refs[code] = key
    return Dialog(resource, refs)


# Different methods reuse numeric IDs for unrelated dimensions.
_T = dict(ei=134, qt=139)
_S = dict(**_T, sens=321)
_SCAN = dict(**_S, ef=135)
_PULSE = dict(**_SCAN, si=153)
_P = dict(**_PULSE, period=156, sample=155)
_AC = dict(**_PULSE, amp=154, freq=157, period=156, auto=523, bias=1338)
_SWEEP = dict(**_S, si=138, v=137, auto=523, aux=1062)
_DPA = dict(**_S, open1=450, repeat=128, scales=377)
_LIMITS = dict(el=150, eh=149, dt=138)
_Z = dict(**_S, amp=154, freq=157, zcycles=465, bias=1338)
_E = (1076, 1077, 1080, 1084, 1088, 1092, 1094, 1097, 1099, 1101, 1103, 1105)
_TIME = (1072, 1075, 1081, 1085, 1089, 1093, 1096, 1098, 1100, 1102, 1104, 1106)
_SSF = (
    1070,
    1073,
    1078,
    1082,
    1086,
    1090,
    1071,
    1074,
    1079,
    1083,
    1087,
    1091,
    *_E[:6],
    *_TIME[:6],
    *range(351, 357),
)


DIALOGS = {
    "cv": _form(820, _SWEEP, cl=128, eh=149, el=150, pn=436, endE=(1461, 135)),
    "lsv": _form(646, _SWEEP, ef=135, openCircuit=1114),
    "scv": _form(649, _P, segments=128),
    "tafel": _form(654, _SCAN, auto=523, segments=128, hold=278, slow=137),
    "ca": _form(632, _S, count=128, eh=149, el=150, aux=1062, pulse=152, fast=138, pn=436),
    "cc": _form(633, _SCAN, count=128, pulse=152, fast=138),
    "dpv": _form(640, _P, amp=154, width=152),
    "npv": _form(648, _P, width=152),
    "dnpv": _form(638, _P, amp=154, width1=157, width2=540, open1=450),
    "swv": _form(652, _PULSE, amp=154, freq=157),
    "acv": _form(631, _AC),
    "shacv": _form(650, _AC),
    "ftacv": _form(784, _SCAN, segments=128, amp=154, freq=157, total=1629, points=1630),
    "it": _form(644, _S, aux=1062, dt=138, duration=158, scales=377),
    "be": _form(725, ei=134, pre=503, preTime=504, ratio=477, dt=138, sens=321, auto=523, duration=1681),
    "hmv": _form(641, _PULSE, rpm=155, modulation=154, modfreq=157, cycles=465),
    "cp": _form(
        713,
        _LIMITS,
        current=449,
        anodic=450,
        cathTime=524,
        anTime=525,
        initial=377,
        segments=128,
        switch=201,
        highT=1550,
        lowT=1551,
        aux=203,
    ),
    "cpcr": _form(712, _LIMITS, current=449, final=450, rate=137),
    "psa": _form(517, ei=456, deposit=457, ef=135, qt=139, current=458, dt=138),
    "impt": _form(643, _Z, zdt=156, duration=158),
    "impe": _form(642, _Z, ef=135, si=153),
    "eis": _form(
        826,
        _T,
        amp=154,
        high=159,
        low=469,
        impedance=201,
        bias=1338,
        n1=466,
        n2=467,
        n3=468,
        n4=470,
        n5=471,
        avgHigh=(283, 279, 280),
        avgLow=(281, 282, 1409),
        ppd=range(1419, 1430),
    ),
    "dpa": _form(639, _DPA, clean=531, cleanT=524, e1=522, t1=525, e2=535, t2=526),
    "ddpa": _form(
        637,
        _DPA,
        clean=531,
        cleanT=524,
        e1=522,
        t1=525,
        e2=535,
        t2=526,
        clean2=532,
        cleanT2=527,
        e3=523,
        t3=528,
        e4=536,
        t4=529,
        open2=452,
    ),
    "tpa": _form(655, _DPA, ef=135, incr=153, e1=531, t1=524, e2=522, t2=525, e3=535, t3=526),
    "ocp": _form(832, _LIMITS, duration=158),
    "step": _form(651, _S, cycles=128, steps=(*_E, *_TIME), dt=1095),
    "istep": _form(714, cycles=128, currents=(*_E, *_TIME), dt=1095, eh=149, el=150),
    "ssf": _form(343, _S, sequence=_SSF, si=1094, dt=1095, aux=1062),
    "ipad": _form(
        656,
        ei=1076,
        qt=139,
        sens=321,
        repeat=128,
        peak=1077,
        ret=1080,
        stay=1084,
        ox=1088,
        red=1092,
        t1=1072,
        forward=1075,
        backward=1081,
        stayT=1085,
        oxT=1089,
        redT=1093,
        scales=377,
    ),
    "ecn": _form(667, signal=201, dt=138, duration=158, qt=139, sens=321, gain=204),
}

# The resource, data exchange and operational branches are separate evidence.
UNMAPPED = {
    ("lsv", "openCircuit"): "开路电位选项",
    ("ssf", "aux"): "辅助输入",
}
SHARED = {
    ("eis", "ppd"): "11 段独立选点，0 跳段",
    ("eis", "avgHigh"): "3 档高频各自累加，手动档按各段均一设置单独对照",
    ("eis", "avgLow"): "3 档中频单独设定。原单值继续表示共用整数",
}


def validate():
    if set(DIALOGS) != set(METHODS):
        raise ValueError("原厂参数窗索引与方法库不一致")
    absent = {
        (tech, key)
        for tech, dialog in DIALOGS.items()
        for key in dialog.controls.values()
        if key not in METHODS[tech][1]
    }
    if absent != set(UNMAPPED):
        raise ValueError(f"请核对尚无独立输入的原厂字段 {absent ^ set(UNMAPPED)}")
    for tech, key in SHARED:
        if list(DIALOGS[tech].controls.values()).count(key) < 2:
            raise ValueError(f"{tech}.{key} 已不再合并多项输入，请更新清单")


# Reference facts only, acquired from the 21.02 MFC edit validators. Command
# generation must never import this file. Keep the measured units explicit.
_EDITS = {
    "amp": (1, 500),
    "dpv.amp": (-500, 500),
    "impt.amp": (0.1, 1500),
    "impe.amp": (1, 1500),
    "eis.amp": (0.01, 700),
    "anTime cathTime": (0.005, 100000),
    "anodic current final": (-2000, 2000),
    "avgHigh": (0.1, 4),
    "avgLow": (1, 256),
    "backward forward": (0.15, 1),
    "cl cp.segments": (1, 1_000_000),
    "clean clean2 e1 e2 e3 e4 ef eh ei el endE pre": (-10, 10),
    "cleanT cleanT2 tpa.t1 tpa.t2": (0, 32),
    "count": (1, 320),
    "psa.current": (0, 2000),
    "step.cycles istep.cycles": (1, 10000),
    "hmv.cycles": (1, 10),
    "deposit highT hold lowT preTime qt istep.seconds": (0, 100000),
    "it.dt ocp.dt": (1e-06, 50),
    "cp.dt cpcr.dt": (1e-05, 32),
    "step.dt ssf.dt": (0.0001, 1),
    "be.dt": (0.01, 100),
    "psa.dt scv.sample": (0.0001, 50),
    "istep.dt": (1e-05, 1),
    "ecn.dt width1 width2": (0.01, 10),
    "it.duration cv.v": (0.001, 10_000_000),
    "be.duration": (10, 100_000_000),
    "impt.duration": (1, 500000),
    "ocp.duration": (0.001, 500000),
    "ecn.duration dpa.repeat ddpa.repeat tpa.repeat": (10, 100000),
    "ipad.ei ox peak red ret stay": (-3.276, 3.276),
    "fast": (1e-06, 10),
    "swv.freq": (1, 100000),
    "acv.freq": (0.1, 10000),
    "shacv.freq": (0.1, 5000),
    "ftacv.freq acv.period": (0.1, 50),
    "impt.freq high": (0.0001, 1e06),
    "impe.freq": (0.0001, 100000),
    "incr": (0, 20),
    "low": (1e-05, 100000),
    "modfreq": (1, 5),
    "modulation": (0, 3600),
    "n1 n2 n3": (1, 25),
    "n4": (1, 16),
    "n5": (1, 4),
    "oxT redT stayT ipad.t1": (0.05, 1),
    "dpv.period npv.period": (0.01, 50),
    "scv.period": (0.001, 2500),
    "dnpv.period": (0.05, 50),
    "shacv.period si": (1, 50),
    "ppd ratio": (0, 100),
    "pulse": (0.0001, 1000),
    "rate": (1e-09, 100),
    "ipad.repeat": (5, 65535),
    "rpm seconds ssf.seconds.first": (0, 10000),
    "dpv.sample npv.sample": (0.0001, 10),
    "dnpv.sample": (0.001, 0.5),
    "step.seconds.first": (0.001, 10000),
    "istep.seconds.first": (0.001, 100000),
    "tafel.segments ftacv.segments": (1, 2),
    "scv.segments": (1, 1000),
    "cv.si lsv.si": (0.1, 64),
    "hmv.si": (1, 20),
    "impe.si": (1, 250),
    "slow width": (0.001, 10),
    "dpa.t1 ddpa.t1 dpa.t2 ddpa.t2 t3 t4": (0.01, 32),
    "ssf.v": (0.1, 50000),
    "lsv.v": (0.001, 20_000_000),
    "zcycles": (1, 100),
    "zdt": (1, 20000),
}

_NATIVE_LIMITS = {name: bounds for names, bounds in _EDITS.items() for name in names.split()}
_INTEGER = set("cl count segments cycles modfreq zcycles ppd n1 n2 n3 n4 n5 repeat".split())
_MILLI = set("amp si v slow incr current anodic final rate".split())


def operand(key, code):
    """A sequence widget owns several numeric axes. Final-E also has an enable switch."""
    if key in ("steps", "sequence", "currents"):
        if code in _TIME:
            return "seconds.first" if code == 1072 else "seconds"
        if 351 <= code <= 356:
            return "v"
        return "current" if key == "currents" else "ei"
    if key == "endE" and code == 1461:
        return "endSwitch"
    return key


def reference(tech, code):
    """Kind and nominal edit limits in editor units, before all joint constraints."""
    key = operand(DIALOGS[tech].controls[code], code)
    if key in ("pn", "sens", "bias", "points", "total", "scales", "initial"):
        return ("choice",)
    if key in ("switch", "impedance", "signal", "gain") or (tech, key) == ("cp", "aux"):
        return ("radio",)
    if key in ("auto", "openCircuit", "endSwitch", "open1", "open2", "aux"):
        return ("check",)
    name = f"{tech}.{key}"
    bounds = _NATIVE_LIMITS[name] if name in _NATIVE_LIMITS else _NATIVE_LIMITS[key]
    return ("int" if key in _INTEGER else "float", *bounds)


def check_native(tech, values):
    """Check the cached field profile without using Python display strings as data."""
    import math

    for value in values:
        key = operand(value.key, value.code)
        factor = 1000 if key in _MILLI else 1
        kind, *limits = reference(tech, value.code)
        if DIALOGS[tech].controls[value.code] != value.key or value.kind != kind:
            raise ValueError(f"{tech}/{value.code} 原厂绑定类型或字段不符")
        if any(
            not math.isclose(x * factor, y, rel_tol=6e-8)
            for x, y in zip(
                (value.lower, value.upper) if value.lower is not None else (), limits, strict=True
            )
        ):
            raise ValueError(f"{tech}/{value.code} 原厂绑定或单位范围有变化")
