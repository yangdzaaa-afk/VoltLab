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
    ("be", "sens"): "独立手动灵敏度",
    ("ssf", "aux"): "辅助输入",
    ("ipad", "scales"): "多标度选择",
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
