"""Offline IMP/IMPE/IMPT trials with reproducible, separate I/V ADC windows.

The synthetic circuit and acquisition clock here are for checking data flow.
They are never used to choose instrument settings or to fill gaps in a recording.
"""

import math
from io import BytesIO

import numpy as np

from voltlab.data import impedance_program as schedule
from voltlab.data.reference import reference, shifted

from . import framing
from .decoders.fft_adc import Window

METHODS = {"eis": "IMP", "impe": "IMPE", "impt": "IMPT"}
TITLES = {"eis": "交流阻抗", "impe": "阻抗随电位", "impt": "阻抗随时间"}
N = 1024
DIV = 240
SPAN = 10.0
RS = 12.0
R0 = 180.0
CAP = 80e-6


def _segmented(p):
    return any(isinstance(p[k], (tuple, list)) for k in ("ppd", "avgLow", "avgHigh", "sens"))


def _axes(key, p, n):
    if not 2 <= n <= 10000:
        raise ValueError(f"试读需要 2 至 10000 对完整的阻抗窗，当前 {n} 对。请调整时长、间隔、频率或步长")
    if key == "eis":
        if p["impedance"] == "multisine":
            raise ValueError("多频傅里叶激励不能使用逐频合成试读")
        if _segmented(p):
            from .checks.frequency import band_preview

            freq = np.asarray([t.frequency for t in band_preview(p)])
        else:
            freq = schedule.frequencies(p["high"], p["low"], p["ppd"])
        return {}, freq, freq
    if key == "impt":
        dt = schedule.spacing(p["zdt"], p["freq"], p["zcycles"])
        axis = {"time_step": dt}
        x = np.arange(1, n + 1) * dt
    else:
        row = [p["ei"], p["ef"], p["si"] / 1000]
        axis = {"bias": row}
        x = schedule.biases(*row)
    return axis, x, np.full(n, p["freq"])


def _cycles(key, p, f):
    if key != "eis":
        return int(p["zcycles"]) if f < 10 else 1
    if f < 1:
        return int(p[f"n{schedule.band(f)}"])
    # Preserve the old ft simulation window length. Neither synthetic bin
    # count selects a different instrument mode or USB clock.
    if f < 1000:
        return int(p["avgLow"])
    base = 32 if p["impedance"] == "ft" else 10
    return max(1, round(base * p["avgHigh"]))


def _model(key, p, x, f):
    if key == "impe":
        r = R0 - 70 * np.exp(-((x / 0.12) ** 2))
        bias = x
    else:
        r = R0 + 50 * np.exp(-x / 15) if key == "impt" else np.full(len(f), R0)
        bias = np.full(len(f), float(p["ei"]))
    z = RS + r / (1 + 2j * np.pi * f * r * CAP)
    u = np.full(len(f), float(p["amp"]) * 0.001, dtype=complex)
    if key == "eis" and p["impedance"] == "galv":
        u[f > 100] *= z[f > 100] / (RS + R0)
    current = u / z
    dc = bias / 1e5
    if p["bias"] == "off":
        removed = np.zeros_like(dc)
    elif p["bias"] in ("below001", "below1", "below100"):
        # The synthetic circuit uses the requested grid. Actual USB timing
        # uses the native receiver band, including at the FFT transition.
        edge = {"below001": 0.01, "below1": 1, "below100": 100}[p["bias"]]
        removed = np.where(f <= edge, dc, 0)
    elif p["bias"] == "range":
        removed = np.where(abs(dc) > abs(current), dc, 0)
    else:
        removed = dc
    return r, z, u, current, bias, dc, removed


def _limits(key, p, model):
    _, _, voltage, current, _, dc, removed = model
    peak = abs(current) + abs(dc - removed)
    if key == "eis" and isinstance(p["sens"], (tuple, list)):
        from .checks.frequency import band_preview, receiver_band

        sense = np.asarray([p["sens"][receiver_band(t)] for t in band_preview(p)], dtype=float)
    else:
        sense = np.full(len(peak), p["sens"], dtype=float)
    if p["auto"] == "on":
        if key != "eis":
            peak_for_range = np.max(peak)
        else:
            peak_for_range = peak
        decade = np.clip(np.ceil(np.log10(peak_for_range / 8)), -12, -1)
        # Decimal powers serialized compactly in VLRX.
        sense[:] = np.array([float(f"1e-{j}") for j in range(1, 13)])[(-decade).astype(int) - 1]
    overload = np.flatnonzero(peak / sense >= SPAN)
    if overload.size:
        raise ValueError(
            f"试读模型第 {overload[0] + 1} 点电流超量程，请开启自动量程或增大灵敏度的 A/V 数值"
        )
    weak = np.flatnonzero(abs(current) / sense * (32768 * DIV / SPAN) < 8)
    if weak.size:
        raise ValueError(
            f"试读模型第 {weak[0] + 1} 点交流电流过小，请开启自动量程、调整直流偏置或增大振幅"
        )
    gain = max(g for g in (1, 5, 10, 50, 100, 500, 1000) if g * max(abs(voltage)) <= 9)
    return sense, gain


def _raw(v):
    code = np.rint((1 + v / SPAN) * (32768 * DIV)).astype("<u4")
    return code.view(np.uint8).reshape(-1, 4)[:, :3].tobytes()


def trial(key, p, n):
    axis, x, freq = _axes(key, p, n)
    if len(freq) != n or len(x) != n:
        raise ValueError("阻抗试读与波形预览点数不一致，请核对电位标度、频率与步长")
    model = _model(key, p, x, freq)
    _, _, u, i, *_ = model
    sens, gain = _limits(key, p, model)
    if key == "eis" and _segmented(p):
        from voltlab.data.impedance_bands import expand

        from .checks.frequency import band_preview, receiver_band

        levels = (*expand(p["avgHigh"], 3), *expand(p["avgLow"], 3), *(p[f"n{i}"] for i in range(1, 6)))
        base = 32 if p["impedance"] == "ft" else 10
        cycles = [
            max(1, round(levels[idx] * (base if idx < 3 else 1)))
            for idx in map(receiver_band, band_preview(p))
        ]
    else:
        cycles = [_cycles(key, p, f) for f in freq]
    settings = [
        (float(f), float(f"{c / (N * f):.9g}"), DIV, float(s), gain)
        for f, c, s in zip(freq, cycles, sens, strict=True)
    ]
    if key != "eis":
        settings = settings[:1]
    spec = Window(METHODS[key], "fft24", n, N, SPAN, 0.0, 1.0, SPAN, 0.0, 1.0, settings)
    output = BytesIO()
    output.write(framing.header(spec, axis, "synthetic"))
    angles = 2j * np.pi * np.arange(N) / N
    waves = {}
    block = bytearray()
    batch = max(1, min(10, math.ceil(n / 160)))
    for j, c in enumerate(cycles):
        if c not in waves:
            waves[c] = np.exp(angles * c)
        carrier = waves[c]
        block.extend(_raw(-(i[j] * carrier).real / sens[j]))
        block.extend(_raw((u[j] * carrier).real * gain))
        if (j + 1) % batch == 0 or j == n - 1:
            output.write(framing.pack(block))
            block.clear()
    return output.getvalue(), TITLES[key] + " · 双通道试读", _note(key, p, axis)


def _note(key, p, axis):
    extra = ""
    if key == "impt":
        extra = f"间隔设为 {p['zdt']:g} s，按至少 {axis['time_step']:.7g} s 取一对完整窗，Rct = 180 + 50 exp(−t/15) Ω。"
    elif key == "impe":
        extra = "按完整步长扫描，Rct = 180 − 70 exp(−(E参比/0.12)²) Ω。"
    else:
        extra = "Rct = 180 Ω。每个频点独立合成，平均参数折算为窗口周期数。"
        if p["impedance"] == "galv":
            extra += "高于 100 Hz 用振幅除以 192 Ω 设定模型交流电流。"
    return (
        "合成电路为 12 Ω 串联 (Rct ∥ 80 µF)。"
        + extra
        + "以 E参比 / 100 kΩ 估算直流背景，按量程时仅补偿超过交流峰值的背景。"
        "背景只用于核对量程，保存双路交流窗。加速试读，仅检验分析与保存，不预测实测结果和耗时。"
    )


def describe(spec, design, rows, source):
    """Use only delivered coordinates, never unreceived points or future results."""
    key = design["tech"]
    if METHODS.get(key) != spec.method:
        raise ValueError("试读方法与阻抗采样窗不一致")
    fields = dict(design["fields"])
    if design["basis"] == "rhe":
        fields["ei"] = shifted(fields["ei"], -reference(design["ref"]))
    x, re, im = rows[:3]
    f = source["频率 / Hz"]
    r, z, u, i, bias, dc, removed = _model(key, fields, x, f)
    factor = source["幅值修正系数"]
    expected = z * (1 + factor)
    columns = {
        "参比偏置 / V": bias,
        "模型 Rct / Ω": r,
        "模型交流电压峰值 / V": abs(u),
        "模型交流电流峰值 / A": abs(i),
        "模型直流背景 / A": dc,
        "模型直流补偿 / A": removed,
        "理论实部 / Ω": z.real,
        "理论虚部 / Ω": z.imag,
        "修正后预期实部 / Ω": expected.real,
        "修正后预期虚部 / Ω": expected.imag,
        "复阻抗相对偏差 / %": 100 * abs((re + 1j * im) / expected - 1),
    }
    for label, values in columns.items():
        values.flags.writeable = False
        source[label] = values
