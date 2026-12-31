"""One offline compiler for human entry units and instrument setpoint units.

This is a coordinate conversion, not an authorization to operate a sample.
Never infer a reference or electrode area from a missing parameter.
"""

from copy import deepcopy

from voltlab.data.reference import value

from .current_units import current_rebase
from .methods import METHODS
from .station import rebase, validate

# Hardware setpoints are never densities. The electrode geometry belongs to
# the submitted plan and the analysis, not to the low-level command.
PHYSICAL_UNITS = frozenset(
    (
        "cv",
        "lsv",
        "it",
        "ca",
        "cc",
        "step",
        "ssf",
        "hmv",
        "dpv",
        "npv",
        "dnpv",
        "swv",
        "dpa",
        "ddpa",
        "tpa",
        "be",
        "cp",
        "cpcr",
        "psa",
        "istep",
        "eis",
        "impe",
        "impt",
    )
)


def compile_operating_plan(row):
    """Retain entered coordinates and compile a fresh raw/absolute design.

    Method validation is performed before and after conversion. Absolute
    voltage setpoints (including staged tables) are translated; excursions,
    scan rates, pulse amplitudes and time fields retain their original units.
    Current-controlled setpoints scale by area only in density-entry mode.
    """
    row = deepcopy(row)
    if not isinstance(row, dict) or row.get("tech") not in METHODS:
        raise ValueError("请选择实验方法")
    fields = row.get("fields")
    if not isinstance(fields, dict) or set(fields) - set(METHODS[row["tech"]][1]):
        raise ValueError("请核对实验参数")
    if any(isinstance(v, bool) for v in fields.values()) or isinstance(row.get("area"), bool):
        raise ValueError("实验参数不能用布尔值代替数值")
    validated = validate([row])[0]
    raw_fields = current_rebase(dict(row, fields=rebase(row, "raw")), "absolute")
    raw_row = dict(row, basis="raw", fields=raw_fields)
    if "currentBasis" in row:
        raw_row["currentBasis"] = "absolute"
    if row["tech"] in PHYSICAL_UNITS and str(row.get("area", "")).strip():
        if value(row, "area") <= 0:
            raise ValueError("电极面积必须为正")
        raw_row["area"] = ""
    raw_validated = validate([raw_row])[0]
    if raw_validated["samples"] != validated["samples"]:
        raise ValueError("原始标度与输入标度的采样点数不一致，请核对设定精度")
    return dict(
        inputPlan=row,
        operationalPlan=raw_row,
        referenceOffsetV=validated["shift"],
        sourcePotentialBasis=row["basis"],
        sourceCurrentBasis=row.get("currentBasis", "absolute"),
        displayPotentialBasis="rhe" if validated["shift"] is not None else "original",
        displayCurrentBasis="density" if str(row.get("area", "")).strip() else "absolute",
        nominalPoints=validated["samples"],
        dispatchable=False,
    )
