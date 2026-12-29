"""Deterministic VLRX inputs for offline checks. No instrument I/O."""

import io

import numpy as np

from voltlab.acquisition.decoders.adc import Channel, sweep
from voltlab.acquisition.decoders.charge_adc import Charge, SweepStep
from voltlab.acquisition.decoders.fft_adc import Window
from voltlab.acquisition.decoders.potential_adc import MODES, Potential
from voltlab.acquisition.decoders.pulse_adc import WIDTH, Pulse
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


def impedance_demo(method="IMP"):
    """A known synthetic series R and parallel RC, using full 2048-point windows."""
    n = 2048
    axis = {}
    freq = np.geomspace(50000.0, 0.5, 51)
    resistance = np.full(51, 180.0)
    if method == "IMPT":
        axis = {"time": list(range(1, 52))}
        resistance = 180 + 50 * np.exp(-np.arange(51) / 15)
        freq[:] = 20
    elif method == "IMPE":
        potential = np.linspace(-0.25, 0.25, 51)
        axis = {"potential": potential.tolist()}
        resistance = 180 - 70 * np.exp(-((potential / 0.09) ** 2))
        freq[:] = 20
    center = 119
    div = 180
    sens = 1.0e-4
    amp = 50
    settings = [(float(f), center / (n * float(f)), div, sens, amp) for f in freq]
    spec = Window(method, "fft24", len(freq), n, 2.5, 0.0, 1.0, 2.5, 0.0, 1.0, settings)
    cycle = np.exp(1j * 2 * np.pi * center * np.arange(n) / n)

    def raw(v):
        adc = np.rint((1 + v / 2.5) * 32768 * div).astype("<u4")
        return adc.view(np.uint8).reshape(-1, 4)[:, :3].tobytes()

    payload = bytearray()
    for f, r in zip(freq, resistance):
        z = 12.0 + r / (1 + 2j * np.pi * f * r * 0.00008)
        u = 0.002 * cycle
        payload.extend(raw(-(u / z).real / sens))
        payload.extend(raw(u.real * amp))
    return header(spec, axis, "synthetic") + b"".join(
        pack(payload[k : k + 5017]) for k in range(0, len(payload), 5017)
    )


def _blocks(spec, axis, signals):
    """Interleave synthetic ADC readings, deliberately splitting across point boundaries."""
    widths = getattr(spec, "widths", (spec.size,))
    if len(signals) != len(widths):
        raise ValueError("合成信号与采样分量数不符")
    values = []
    for width, signal in zip(widths, signals):
        column = np.broadcast_to(signal, (spec.length,))
        values.append(column if width == 1 else np.rint(32768 * (1 + column / spec.full_scale)))
    data = b"".join(int(v).to_bytes(w, "little") for row in zip(*values) for w, v in zip(widths, row))
    return header(spec, axis, "synthetic") + b"".join(
        pack(data[i : i + 73]) for i in range(0, len(data), 73)
    )


def _signals(key):
    """Representative resolved segments. These are transport fixtures, never response predictions."""
    n = 241
    u = np.linspace(0, 1, n)
    base = dict(method=key, length=n, full_scale=2.5, adc_zero=0.0, adc_gain=1.0, interval=0.04)
    current = dict(overflow_at=2.4, positive="anodic", sensitivity=1e-5)
    ramp = {"segments": [[-0.48, 0.004, n]]}
    peak = 0.8 * np.exp(-(((u - 0.37) / 0.08) ** 2)) + 0.35 * np.exp(-(((u - 0.74) / 0.05) ** 2))
    decay = 1.4 / np.sqrt(1 + u * 120)
    if key in ("CV", "LSV"):
        axis = dict(start=-0.48, low=-0.48, high=0.48, up=True)
        base["length"] = 480 if key == "CV" else 240
        spec = Channel(**base, mode=1, step=0.004, rate=0.1, **dict(current, sensitivity=0.001))
        # A 1 kΩ load with current in A, relative to the unshifted source voltage.
        return _blocks(spec, axis, [np.array(list(sweep(spec, **axis)))])
    if key == "OCPT":
        spec = Channel(**base, mode=2, overflow_at=2.4)
        return _blocks(spec, {}, [-0.215 + 0.03 * np.exp(-u * 6)])
    if key in ("SCV", "CA", "TAFEL"):
        spec = Channel(**base, mode=4 if key == "TAFEL" else 1, **current)
        voltage = {"CA": decay, "TAFEL": 0.006 * np.sinh(12 * (u - 0.5)), "SCV": peak + 0.05 * u}[key]
        return _blocks(spec, {} if key == "CA" else ramp, [voltage])
    if key == "CC":
        return _blocks(Charge(**base, mode=1, **current), {}, [decay])
    if key == "SSF":
        return _blocks(SweepStep(**base, mode=1, phase="sweep", **current), ramp, [peak + 0.04 * u])
    if key == "ECN":
        spec = Potential(
            **base, mode=5, channel="IU", second_scale=2.5, second_zero=0.0, second_gain=1.0, **current
        )
        rng = np.random.default_rng(660)
        return _blocks(spec, {}, [rng.normal(0, 0.04, n), rng.normal(0, 0.002, n)])
    if key in MODES:
        spec = Potential(**base, mode=2)
        y = -0.2 - 0.1 * u - 0.05 * np.tanh(16 * (u - 0.5))
        return _blocks(spec, {}, [0, y] if key in ("CP", "PSA") else [y])
    if key not in WIDTH:
        raise ValueError("请指定自检类型")
    mode = next(iter(WIDTH[key]))
    if key == "BE":
        current.update(sensitivity=None, fixed_code=5)
    if key == "FTACV":
        current.update(positive="cathodic")
    if key == "DPV":
        current.update(pulse=0.05)
    if key in ("ACV", "SHACV"):
        current.update(cycles=4)
    if key in ("DPA", "DDPA", "TPA"):
        current.update(divisors=(1,) * len(WIDTH[key][mode]))
    spec = Pulse(**base, mode=mode, **current)
    y = decay if spec.kind == "t" else peak + 0.03 * u
    signals = {
        "ACV": [y, 0.4 * y, -y, -0.4 * y, 0, 0],
        "SHACV": [0.4 * y, y, -0.4 * y, -y, 0, 0],
        "IPAD": [0.3, -0.3, y],
        "HMV": [y, -y, 0],
        "DNPV": [-0.4 * y, y],
        "FTACV": [y + 0.18 * np.sin(24 * np.pi * u)],
    }
    values = signals.get(key)
    if values is None:
        values = [y * (-0.55) ** j for j in range(len(spec.widths))]
    return _blocks(spec, ramp if spec.kind == "E" else {}, values)


def demonstration(p):
    if isinstance(p, str) and p.startswith("method/"):
        key = p[7:]
        if key in ("IMP", "SWV", "i-t"):
            return demonstration({"IMP": "imp", "SWV": "swv", "i-t": "whole"}[key])
        if key in ("IMPE", "IMPT"):
            return impedance_demo(key), key + " · 20 Hz"
        return _signals(key), key + " · 合成信号"
    if p not in ("truncated", "whole", "swv", "imp"):
        raise ValueError("请指定自检类型")
    if p == "imp":
        raw, title = impedance_demo(), "IMP · 12 Ω + (180 Ω ∥ 80 µF)"
    elif p == "swv":
        raw, title = pulse_demo(), "SWV"
    else:
        raw, title = demo(p == "truncated"), "i-t"
    return raw, title


def current_trial(plan, *, trip=False):
    """Exercise the selected drive schedule with synthetic, quantized voltages.

    This signal tests the timing and the limit path. It is not a cell model.
    """
    from .current_stream import drive_axis

    spec = plan.channel(dict(span=getattr(plan, "span", 10), channel=1, zero=0.0, gain=1.0))
    axis = drive_axis(plan)
    n = spec.length
    if n < (4 if trip else 2):
        raise ValueError("试读至少需要两个读数，模拟越限至少需要四个读数")
    a, b = plan.low, plan.high
    resolution = spec.full_scale / (32768 * spec.divider * spec.amplification)
    if b - a < 8 * resolution:
        raise ValueError("电位窗口过窄，无法区分试读信号与电位限值")
    # Pick a bounded test signal independent of the programmed current.
    u = np.arange(1, n + 1) / n
    values = (a + b) / 2 + (b - a) * (0.30 * np.sin(4 * np.pi * u) - 0.09 * np.cos(10 * np.pi * u))
    if trip:
        start = min(n - 2, max(2, n * 2 // 3))
        bound = spec.full_scale / spec.amplification
        margin = min(max(4 * resolution, (b - a) * 0.025), max(bound - b, a + bound - resolution))
        if margin < 4 * resolution:
            raise ValueError("电位窗口覆盖可表示的电位范围，无法模拟越限")
        if b + margin <= bound:
            values[start] = b + margin
        elif a - margin >= -spec.full_scale / spec.amplification + resolution:
            values[start] = a - margin
        else:
            raise ValueError("电位窗口覆盖可表示的电位范围，无法模拟越限")
    codes = np.rint(32768 * spec.divider - values / resolution)
    if min(codes) < 0 or max(codes) > 65535 * spec.divider:
        raise ValueError("试读信号超出当前电位量程")
    raw = b"".join(int(v).to_bytes(spec.size, "little") for v in codes)
    stride = max(3, len(raw) // 100) | 1
    data = header(spec, axis, "synthetic") + b"".join(
        pack(raw[i : i + stride]) for i in range(0, len(raw), stride)
    )
    return data, plan.method + (" · 模拟越限" if trip else " · 当前时序")


def modulation_trial(plan):
    """Test known harmonics or a signed HMV difference at the selected sampling rate."""
    from voltlab.data.fourier import orders

    from .modulated_stream import description

    n = plan.count
    if n < 2:
        raise ValueError("调制扫描试读至少需要两个记录点")
    u = np.arange(n) / n
    if plan.method == "FTACV":
        spec = plan.channel(dict(span=10.0, channel=1, zero=0.0, gain=1.0))
        # Known non-stationary amplitudes on a constant DC level per period.
        # The signal is independent of the chemical sample and applied bias.
        pos = np.arange(n) // plan.points * plan.points / n
        phase = 2 * np.pi * (np.arange(n) % plan.points) / plan.points
        signal = 0.3 * (pos - 0.5)
        for k in orders(plan.points):
            envelope = 0.08 + 1.2 * np.exp(-(((pos - 0.18 - 0.09 * k) / 0.12) ** 2))
            signal += envelope * np.sin(k * phase + 0.18 * k) / k
        raw = np.rint(32768 * (1 - signal / spec.full_scale)).astype("<u2").tobytes()
        title = "已知谐波"
    else:
        spec = plan.channel()
        value = 1.4 * np.exp(-(((u - 0.41) / 0.14) ** 2)) - 0.65 * np.exp(-(((u - 0.76) / 0.11) ** 2))

        def encode(a):
            v = np.rint(32768 * spec.divider * (1 + a / spec.full_scale)).astype("<u8")
            return v.view(np.uint8).reshape(-1, 8)[:, :5]

        raw = np.column_stack(
            [encode(value + 0.5), encode(0.5 - value), np.zeros(n, dtype=np.uint8)]
        ).tobytes()
        title = "有符号差值"
    stride = max(3, len(raw) // 100) | 1
    data = header(spec, description(plan), "synthetic") + b"".join(
        pack(raw[i : i + stride]) for i in range(0, len(raw), stride)
    )
    return data, plan.method + " · " + title
