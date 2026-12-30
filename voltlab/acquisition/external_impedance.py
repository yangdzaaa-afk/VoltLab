"""Provisional, bounded external WE1 impedance driver; no real sample mode."""

from . import dummy
from .checks import frequency, spectral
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
    raise ValueError("外接 WE1 支持已核对的 ≥100 Hz FFT 扫频及 0.1–100、1–1000、1–80000 Hz（每十倍频程5点），或 2000 Hz、±0.010 V 的 IMPE；其他低频或 IMPT 时长尚未核对")


def resolve(config, interval=None, points=None):
    return require_plan(dummy.resolve(config, interval, points))


def acquire(port, *, confirmed, interval, points, internal, trace, ready, received, cancel):
    plan = resolve(internal, interval, points)
    if confirmed is not True:
        raise ValueError("需明确确认只接原 WE1 模拟电解池，未连接样品")
    if cancel():
        trace.update(closed=True, series=dict(state="cancelled"))
        return
    # The same exclusive firmware/USB gate as the external WE1 diagnostics.
    # "isolated" is its historical transport name, not a load assertion.
    with isolated(port, confirmed=True, trace=trace) as link:
        ratio, rows = link.read_calibration()
        trace["ratio"] = ratio
        if link.profile() != 0:
            raise ValueError("硬件配置与外接 WE1 阻抗检查不符")
        spectral.execute(link, plan, ratio, rows, ready, received, cancel,
                         preflight=dummy.preflight, check=dummy.CHECK, external=True)
