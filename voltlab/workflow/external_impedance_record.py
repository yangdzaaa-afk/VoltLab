"""Recompute external impedance records before reopening their stored curves."""

import numpy as np

from voltlab.acquisition import external_impedance
from voltlab.acquisition.checks import frequency as frequency_check
from voltlab.acquisition.checks import spectral


def _pair(md, name):
    return dict(zero=md[name + "零点 / V"], gain=md[name + "增益"])


def verify(items, settings, state, *, prefix=False):
    """Validate the exact raw window sequence, then compare the plotted values.

    No USB calls; bookmarks may retain a prefix of the same approved plan.
    Exit confirmation is separate from numerical completeness.
    """
    md = items[0][0].metadata or {}
    saved = md.get("核对的实验方案")
    try:
        if (
            not isinstance(saved, dict)
            or saved != settings.get("plannedDeviceCheck")
            or saved.get("scope") != "external-we1-only"
        ):
            raise ValueError("外接阻抗计划记录与审核不符")
        plan = external_impedance.resolve(md["检查设置"])
        if (
            saved["program"]["externalImpedance"] != md["检查设置"]
            or md.get("外接切换证据") != {"slot": 2, "wait_ms": 17}
            or md.get("内置电阻") is not False
            or md.get("外接阻抗") is not True
        ):
            raise ValueError("外接阻抗切换记录或采集配置不符")
        if plan.method == "IMP":
            spec = plan.channel(*[_pair(md, label + " 档") for label in
                                    ("第一通道 10 V", "第二通道 10 V", "第一通道 2.5 V", "第二通道 2.5 V")],
                                external=True)
            if saved.get("frequencyHz") != list(plan.positions()):
                raise ValueError("外接阻抗原厂频率格记录不符")
            if plan.low < 100:
                frequency_check.validate_wave(md.get("交流波形核对"))
        else:
            spec = plan.channel(_pair(md, "ADC "), _pair(md, "第二通道"), external=True)
        frames = items[0][0].frames
        count = len(frames)
        if not 1 <= count <= plan.count or (state == "complete" and not prefix and count != plan.count):
            raise ValueError("外接阻抗采样窗数量不符")
        for name, data in items:
            if (name.technique != plan.method or name.frames != frames or len(data[1]) != count
                    or name.metadata.get("核对的实验方案") != saved):
                raise ValueError("外接阻抗同步通道不符")
        points = [spec.sample(raw, i+1)[0] for i, raw in enumerate(frames)]
        if plan.method == "IMP":
            if len(items) != 1:
                raise ValueError("扫频应仅有一个复阻抗通道")
            kind, re, negim, frequency = items[0][1]
            expected = np.array([(p.values[0], -p.values[1], p.auxiliary[0]) for p in points]).T
            if kind != "Z" or not np.array_equal(np.asarray([re, negim, frequency]), expected):
                raise ValueError("外接阻抗曲线与原码复算不符")
        else:
            if tuple(x.metadata.get("通道") for x, _ in items) != spectral.LABELS:
                raise ValueError("外接 IMPE 同步通道标签不符")
            expected = np.array([(p.auxiliary[14], *p.values) for p in points]).T
            x = np.asarray(list(plan.positions())[:count])
            for i, (_, (kind, xs, ys, _)) in enumerate(items):
                if kind != "ZE" or not np.array_equal(xs, x) or not np.array_equal(ys, expected[i]):
                    raise ValueError("外接 IMPE 曲线与原码复算不符")
    except (KeyError, TypeError, AttributeError, IndexError) as exc:
        raise ValueError("外接阻抗审核和原码记录不完整") from exc
