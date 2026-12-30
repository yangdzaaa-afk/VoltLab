"""Route only to a reviewed, installed standalone native OPJU backend.

A catalog announcing availability does not prove the current workbook schema.
The backend's validate/encode methods provide the exact pinned manifest and
full value/readback checks. This thin adapter never handles file destinations.
"""

from dataclasses import dataclass
from importlib import import_module

ORDINARY_KINDS = ("single", "multicolumn")
KINDS = (*ORDINARY_KINDS, "stage", "pair")
MODULE = "voltlab.reporting.origin.standalone_runtime"


def _backend():
    try:
        return import_module(MODULE)
    except ModuleNotFoundError as exc:
        if exc.name != MODULE:
            raise
        return None


def capability(kinds=ORDINARY_KINDS):
    """Report only the explicitly requested verified native template kinds."""
    if not kinds or any(kind not in KINDS for kind in kinds):
        raise ValueError("独立 OPJU 图窗类型无效。")
    try:
        backend = _backend()
        if backend is None:
            return False, ""
        reasons = []
        for kind in kinds:
            reason = backend.unavailable(kind)
            if not reason:
                return True, ""
            reasons.append(reason)
        return False, "；".join(dict.fromkeys(reasons))
    except (ImportError, OSError, ValueError, AttributeError):
        return False, "独立 OPJU 模块或验收模板不可用。"


@dataclass(frozen=True)
class Plan:
    backend: object
    kind: str
    workbook: dict


def export_capability(com_reason, kinds=ORDINARY_KINDS):
    """Prefer the already verified COM route, otherwise discover exact kinds."""
    if not com_reason:
        return "", "orglab"
    support, detail = capability(kinds)
    if support:
        return "", "standalone"
    return (com_reason + "；" + detail if detail else com_reason), None


def prepare(workbook, kind, com_reason):
    """Reject unverified routes/schemas before asking for a file destination."""
    if kind not in KINDS:
        raise ValueError("独立 OPJU 当前未验收这种图窗类型。")
    try:
        backend = _backend()
    except (ImportError, OSError, ValueError) as exc:
        raise ValueError(com_reason + "；独立 OPJU 模块不可用。") from exc
    if backend is None:
        raise ValueError(com_reason)
    try:
        if reason := backend.unavailable(kind):
            raise ValueError(com_reason + "；" + reason)
        backend.validate(workbook, kind)
    except (ImportError, OSError, AttributeError) as exc:
        raise ValueError("独立 OPJU 模块或验收模板不可用。") from exc
    return Plan(backend, kind, workbook)


def encode(plan):
    """No capability re-routing or fallback after the preflight plan is chosen."""
    if not isinstance(plan, Plan) or plan.kind not in KINDS:
        raise ValueError("独立 OPJU 导出计划无效。")
    if reason := plan.backend.unavailable(plan.kind):
        raise ValueError(reason)
    # The backend rechecks pinned templates/schema/values and the resulting
    # file. A failure propagates; an existing COM route is never tried here.
    return plan.backend.encode(plan.workbook, plan.kind)
