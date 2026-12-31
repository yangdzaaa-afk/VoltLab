"""Translate the physical editor plan into an exact passive HMV or PSA selection."""

from decimal import Decimal, InvalidOperation

from voltlab.acquisition import we1_check
from voltlab.experiments.station import resolve_modulation, resolve_phases

# No method is completely held after the bounded IMPT entrance. Individual
# parameter domains still fail closed; this is not full hardware coverage.
HELD = {}


def _num(raw, key):
    try:
        value = Decimal(str(raw[key]))
    except (KeyError, InvalidOperation, TypeError, ValueError):
        raise ValueError(f"外接参数 {key} 必须为有限数值") from None
    if not value.is_finite():
        raise ValueError(f"外接参数 {key} 必须为有限数值")
    return value


def _scaled(raw, key, factor):
    value = _num(raw, key) * factor
    if abs(value) > 1e9 or value != value.to_integral_value():
        raise ValueError(f"{key} 精度或数值超出当前驱动范围")
    return int(value)


def hmv(row, raw):
    if any(_num(raw, k) != 0 for k in ("ei", "rpm", "modulation", "qt")) or _num(raw, "sens") != Decimal(
        "1e-4"
    ):
        raise ValueError("HMV 外接只允许零转速、零调制、零初始电位、零静置和 100 µA/V")
    profile = dict(
        end_mv=_scaled(raw, "ef", 1000),
        step_mv=_scaled(raw, "si", 1),
        mhz=_scaled(raw, "modfreq", 1000),
        cycles=_scaled(raw, "cycles", 1),
    )
    reverse = profile["end_mv"] < 0
    if profile == dict(end_mv=-12 if reverse else 12, step_mv=1, mhz=2000, cycles=1):
        profile = None
    config = we1_check.selection("HMV", reverse=reverse, profile=profile, rde_disconnected=True)
    native = we1_check.program(**we1_check.configuration(config))
    if resolve_modulation(row) != native.native:
        raise ValueError("HMV 方案与零转速采集程序不一致")
    return dict(we1=config, interval=native.interval, points=native.count)


def psa(row, raw):
    """Do not convert preview duration into a cap."""
    if str(raw.get("psaGuard", "")).strip():
        raise ValueError("溶出保护时长只在普通样品入口执行")
    if _num(raw, "qt") != 0:
        raise ValueError("PSA WE1 沉积后只支持零静置")
    profile = dict(
        dep_mv=_scaled(raw, "ei", 1000),
        end_mv=_scaled(raw, "ef", 1000),
        current_ua=_scaled(raw, "current", 1000),
        deposit_ms=_scaled(raw, "deposit", 1000),
        sample_us=_scaled(raw, "dt", 1000000),
    )
    reverse = profile["dep_mv"] < 0
    dep = -10 if reverse else 10
    if profile == dict(dep_mv=dep, end_mv=-dep, current_ua=10, deposit_ms=500, sample_us=20000):
        profile = None
    config = we1_check.selection("PSA", reverse=reverse, profile=profile)
    native = we1_check.program(**we1_check.configuration(config))
    ideal, _preview_only = resolve_phases(row)
    if ideal != native:
        raise ValueError("PSA 编辑器与已核对程序的电位、电流方向或采样配置不一致")
    return dict(we1=config, interval=native.sample_us / 1e6, points=None)


def psa_details(row):
    """Keep preview, two acquisition clocks and the diagnostic guard distinct in the VLT."""
    return dict(
        ending="device-tagged-end",
        depositionSeconds=float(_num(row["fields"], "deposit")),
        strippingIntervalSeconds=float(_num(row["fields"], "dt")),
        previewOnlySeconds=float(_num(row["fields"], "duration")),
        # MAX_STRIP counts read-loop iterations. With the marker occupying a turn,
        # 300 data packets without a marker are a fault, not a completed 300-point run.
        receiverAttemptBudget=we1_check.MAX_STRIP,
        maximumCompletedStrippingRows=we1_check.MAX_STRIP - 1,
        expectedDepositionPoints=None,
        expectedStrippingPoints=None,
    )
