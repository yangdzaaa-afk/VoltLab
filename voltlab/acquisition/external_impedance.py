"""Provisional, bounded external WE1 impedance driver; no real sample mode."""

from dataclasses import replace

from . import dummy
from .checks import frequency, impt_clock, spectral
from .chi660 import isolated


def require_plan(plan):
    if (type(plan) is frequency.Sweep and
            (plan.low, plan.high, plan.density) in frequency.BANDS and
            (plan.low >= 100 or (plan.low, plan.high, plan.density) in frequency.EXTERNAL_LOW_BANDS)):
        return plan
    if (type(plan) is spectral.Check and plan.method == "IMPE" and plan.frequency == 2000
            and type(plan.step_mv) is int and plan.step_mv in spectral.STEPS
            and type(plan.up) is bool and plan.count == 1 + 20 // plan.step_mv):
        return plan
    if type(plan) is spectral.Timed:
        impt_clock.bounds(plan.spacing_ms, plan.duration_ms)
        return plan
    raise ValueError("外接 WE1 支持已核对的 ≥100 Hz FFT 扫频及 0.1–100、1–1000、1–80000 Hz（每十倍频程5点），或 2000 Hz 的 IMPE/IMPT 有限参数；其他低频尚未核对")


def resolve(config, interval=None, points=None):
    if type(config) is dict and "amplitude_mv" in config:
        base = config.copy()
        mv = base.pop("amplitude_mv")
        if (
            type(mv) is not int or mv != 2
            or base.get("method") not in ("IMPE", "IMPT")
            or base.get("frequency") != 2000
        ):
            raise ValueError("外接阻抗的低幅激励仅支持 2 mV、2000 Hz 的 IMPE 或 IMPT")
        return replace(resolve(base, interval, points), amplitude_mv=mv)
    if type(config) is dict and set(config) == {"method", "frequency", "spacing_ms", "duration_ms"}:
        if config["method"] != "IMPT" or type(config["frequency"]) is not int or config["frequency"] != 2000:
            raise ValueError("IMPT 定时仅支持 2000 Hz")
        if (
            interval is not None and (type(interval) not in (int, float) or interval != 1.0)
            or points is not None and (type(points) is not int or points != impt_clock.MAX_ATTEMPTS)
        ):
            raise ValueError("IMPT 不能把设定时长转换为固定点数")
        return require_plan(spectral.Timed("IMPT", 2000, impt_clock.MAX_ATTEMPTS, 0, True,
                                          config["spacing_ms"], config["duration_ms"]))
    return require_plan(dummy.resolve(config, interval, points))


def acquire(
    port, *, confirmed, interval, points, internal, trace, ready, received, cancel, window_status=None
):
    plan = resolve(internal, interval, points)
    if confirmed is not True:
        raise ValueError("需明确确认只接原 WE1 模拟电解池，未连接样品")
    if cancel():
        trace.update(closed=True, series=dict(state="cancelled"))
        return
    # The same exclusive firmware/USB gate as the external WE1 diagnostics.
    # "isolated" is its historical transport name, not a load assertion.
    with isolated(port, confirmed=True, trace=trace) as link:
        link.window_status = window_status
        ratio, rows = link.read_calibration()
        trace["ratio"] = ratio
        if link.profile() != 0:
            raise ValueError("硬件配置与外接 WE1 阻抗检查不符")
        spectral.execute(link, plan, ratio, rows, ready, received, cancel,
                         preflight=dummy.preflight, check=dummy.CHECK, external=True)
