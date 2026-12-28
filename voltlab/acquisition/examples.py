"""Deterministic VLRX inputs for offline checks. No instrument I/O."""

import io

import numpy as np

from voltlab.acquisition.decoders.adc import Channel
from voltlab.acquisition.decoders.fft_adc import Window
from voltlab.acquisition.decoders.pulse_adc import Pulse
from voltlab.acquisition.framing import header, pack


def demo(interrupt=False):
    """Deterministic transfer exercising response splitting and an overflow."""
    spec = Channel(
        method="i-t",
        mode=2,
        length=1000,
        full_scale=10.0,
        adc_zero=0.001,
        adc_gain=1.002,
        overflow_at=9.8,
        interval=0.01,
        positive="cathodic",
        sensitivity=1.0e-6,
    )
    t = (np.arange(spec.length) + 1) * spec.interval
    signal = (
        1.35
        + 4.2 * np.exp(-0.5 * ((t - 2.65) / 0.24) ** 2)
        + 3.3 * np.exp(-0.5 * ((t - 6.65) / 0.47) ** 2)
    )
    values = np.rint(((-signal * spec.adc_gain + spec.adc_zero) / spec.full_scale + 1) * 32768).astype(
        "<u2"
    )
    values[350] = 65535
    data = values.tobytes()
    if interrupt:
        data = data[:1501]
    out = io.BytesIO()
    out.write(header(spec, {}, "synthetic"))
    for i in range(0, len(data), 57):
        out.write(pack(data[i : i + 57]))
    return out.getvalue()


def pulse_demo():
    """Square-wave two-channel signal split at different byte offsets."""
    spec = Pulse("SWV", 1, 240, 2.5, 0.0, 1.0, 2.4, 0.04, "anodic", 1e-5)
    e = -0.38 + np.arange(spec.length) * 0.004
    peak = np.exp(-0.5 * ((e - 0.014) / 0.042) ** 2) + 0.53 * np.exp(-0.5 * ((e - 0.277) / 0.035) ** 2)
    drift = e * 0.11 + 0.33
    values = np.rint(
        (1 + np.column_stack((drift + peak, -0.02 + drift - 0.44 * peak)) / spec.full_scale) * 32768
    ).astype("<u2")
    data = values.tobytes()
    return header(spec, {"segments": [[-0.38, 0.004, spec.length]]}, "synthetic") + b"".join(
        pack(data[i : i + 13]) for i in range(0, len(data), 13)
    )


def impedance_demo():
    """A known synthetic series R and parallel RC, using full 2048-point windows."""
    n = 2048
    freq = np.geomspace(50000.0, 0.5, 51)
    center = 119
    div = 180
    sens = 1.0e-4
    amp = 50
    settings = [(float(f), center / (n * float(f)), div, sens, amp) for f in freq]
    spec = Window("IMP", "fft24", len(freq), n, 2.5, 0.0, 1.0, 2.5, 0.0, 1.0, settings)
    cycle = np.exp(1j * 2 * np.pi * center * np.arange(n) / n)

    def raw(v):
        adc = np.rint((1 + v / 2.5) * 32768 * div).astype("<u4")
        return adc.view(np.uint8).reshape(-1, 4)[:, :3].tobytes()

    payload = bytearray()
    for f in freq:
        z = 12.0 + 180.0 / (1 + 2j * np.pi * f * 180.0 * 0.00008)
        u = 0.002 * cycle
        payload.extend(raw(-(u / z).real / sens))
        payload.extend(raw(u.real * amp))
    return header(spec, {}, "synthetic") + b"".join(
        pack(payload[k : k + 5017]) for k in range(0, len(payload), 5017)
    )


def demonstration(p):
    if p not in ("truncated", "whole", "swv", "imp"):
        raise ValueError("请指定自检类型")
    if p == "imp":
        raw, title = impedance_demo(), "IMP · 12 Ω + (180 Ω ∥ 80 µF)"
    elif p == "swv":
        raw, title = pulse_demo(), "SWV"
    else:
        raw, title = demo(p == "truncated"), "i-t"
    return raw, title
