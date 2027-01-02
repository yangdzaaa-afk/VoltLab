"""Time-based offline trials with the same ADC/clock readers as external records."""

from math import expm1

import numpy as np

from .decoders.adc import Channel
from .decoders.potential_adc import Potential
from .synthetic import count, records


def trial(key, *, interval, duration, points, quiet, **args):
    if key not in ("it", "ocp", "ecn"):
        raise ValueError("请选择 i-t、OCPT 或 ECN")
    if not 0 < interval <= duration or not 2 <= points <= 5_000_000:
        raise ValueError("定时试读需要 2 至 5,000,000 点，请调整总时长或采样周期")
    common = dict(
        mode=5,
        length=points,
        full_scale=10.0,
        adc_zero=0.0,
        adc_gain=1.0,
        interval=interval,
        overflow_at=9.8,
        divider=16384,
    )
    if key == "ocp":
        spec = Channel(method="OCPT", **common)
        note = f"模拟开路电位缓慢趋于稳定。参比标度下，触及 {args['low']:.5g} V 或 {args['high']:.5g} V 时提醒并保留后续点。"
    elif key == "it":
        spec = Channel(method="i-t", **common, sensitivity=args["sensitivity"], positive="anodic")
        note = "模拟 1 MΩ 与串联的 1 kΩ、2 mF 并联。只试读主通道，电量限值只标记，量程不足会削顶并提示。"
    else:
        channel = {"i": "I", "e": "U", "both": "IU"}[args["signal"]]
        current = dict(positive="anodic", sensitivity=args["sensitivity"]) if "I" in channel else {}
        second = dict(second_scale=10.0, second_zero=0.0, second_gain=1.0) if channel == "IU" else {}
        spec = Potential(
            method="ECN",
            **common,
            **current,
            **second,
            channel=channel,
            amplification=args["gain"] if "U" in channel else 1,
        )
        note = "使用可重复的合成噪声，按所选通道和增益读取。电压波动不加 RHE 偏移。"

    def batches():
        rng = np.random.default_rng(660)
        for start in range(0, points, 32768):
            k = np.arange(start, min(points, start + 32768), dtype=float)
            t = (k + 1) * interval
            if key == "ocp":
                voltage = -0.215 + 0.03 * np.exp(-t / 20) + 0.002 * np.exp(-t / 6) * np.sin(0.5 * t)
                analog = [-voltage]
            elif key == "it":
                a = interval / 2
                amps = args["level"] * (1e-6 + (-expm1(-a)) / a * np.exp(-k * a) / 1000)
                analog = [amps / spec.sensitivity]
            else:
                u, v = rng.standard_normal((len(t), 2)).T
                ripple = np.sin(0.25 * (t + quiet))
                amps = 5e-9 * (u + 0.4 * ripple)
                voltage = 30e-6 * (0.3 * u + 0.9539392014 * v + 0.2 * ripple)
                analog = []
                if spec.current:
                    # The single-current input and the first word in the
                    # paired input enter 21.02 with opposite front-end signs.
                    # Keep one symmetric set of representable codes across
                    # modes, including the float32 exponent change at midscale.
                    volts = amps / spec.sensitivity
                    unit = spec.full_scale * (64 / (32768 * spec.divider))
                    analog.append(np.rint(volts / unit) * unit * (1 if spec.channel == "IU" else -1))
                if "U" in spec.channel:
                    analog.append(-voltage * spec.amplification)
            yield [count(a, spec.full_scale, spec.divider) for a in analog]

    if quiet:
        note += f"静置 {quiet:g} s 不记点。"
    axis = {"grid": "ideal"} if key == "ocp" else {}
    return records(spec, axis, batches()), spec.method + " · 定时试读", note
