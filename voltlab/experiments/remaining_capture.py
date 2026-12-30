"""Exact endpoint-limited PSA mapping, not a protocol encoder or instrument driver."""

from decimal import Decimal, InvalidOperation

from voltlab.acquisition import we1_check
from voltlab.experiments.station import resolve_phases

# These fixed checks exist independently, but cannot implement the editor's control contract.
HELD = {
    "be": "BE 方案可按实测电流比或电量结束，并包含预电解；已有 WE1 诊断固定为 20 点/2 秒。不会用定时诊断替代本方案。",
    "impt": "IMPT 方案按时长和窗间隔编排；已有内阻诊断按 5 或 10 个完整窗结束，接收时间不固定。不会把时长换算成固定窗数。",
}


def _num(raw, key):
    try:
        value = Decimal(str(raw[key]))
    except (KeyError, InvalidOperation, TypeError, ValueError):
        raise ValueError(f"PSA 参数 {key} 必须为有限数值") from None
    if not value.is_finite():
        raise ValueError(f"PSA 参数 {key} 必须为有限数值")
    return value


def psa(row, raw):
    """Called after ordinary editor validation and reference conversion. Never convert preview into a cap."""
    dep, end = _num(raw, "ei"), _num(raw, "ef")
    if (
        abs(dep) != Decimal("0.010")
        or end != -dep
        or _num(raw, "deposit") != Decimal("0.5")
        or _num(raw, "current") != Decimal("0.010")
        or _num(raw, "dt") != Decimal("0.020")
        or _num(raw, "qt") != 0
    ):
        raise ValueError(
            "PSA 仅限已有 WE1 诊断：沉积 ±10 mV、终止于相反设定、10 µA 幅值、沉积 0.5 s、零静置、20 ms 溶出采样"
        )
    reverse = dep < 0
    native = we1_check.program("PSA", reverse=reverse)
    ideal, _preview_only = resolve_phases(row)
    if ideal != native:
        raise ValueError("PSA 编辑器与已核对程序的电位、电流方向或采样配置不一致")
    return dict(
        we1=we1_check.selection("PSA", reverse=reverse), interval=native.sample_us / 1e6, points=None
    )


def psa_details(row):
    """Keep preview, two acquisition clocks and the diagnostic guard distinct in the VLT."""
    return dict(
        ending="device-tagged-end",
        depositionSeconds=0.5,
        strippingIntervalSeconds=0.020,
        previewOnlySeconds=float(_num(row["fields"], "duration")),
        # MAX_STRIP counts read-loop iterations. With the marker occupying a turn,
        # 300 data packets without a marker are a fault, not a completed 300-point run.
        receiverAttemptBudget=we1_check.MAX_STRIP,
        maximumCompletedStrippingRows=we1_check.MAX_STRIP - 1,
        expectedDepositionPoints=None,
        expectedStrippingPoints=None,
    )
