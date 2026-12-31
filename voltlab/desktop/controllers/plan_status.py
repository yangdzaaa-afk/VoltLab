"""Read-only plan diagnostics. No port search, acknowledgement or run token."""

from voltlab.acquisition import passive_program
from voltlab.experiments import sample_route
from voltlab.experiments.native_program import compile_requests

from . import capture
from . import planned_capture as plans
from . import planned_capture_targets as targets

# Explicit sets, not "all except": newly added techniques have no evidence by default.
# docs/verification/WE1实测计划核查.md, CHI660E 22.02. Evidence is for the
# method, NOT a validation of this particular set of inputs or attached load.
EDITOR_WE1 = frozenset(
    "cv lsv scv tafel ca cc dpv npv dnpv swv acv shacv ftacv it dpa ddpa tpa ipad "
    "be hmv ssf step eis impt impe cp cpcr istep psa".split()
)
FIXED = {"ocp": "fixed-detached", "ecn": "fixed-detached"}


def _route(row, scope):
    try:
        if scope != targets.EXTERNAL:
            checked, _ = plans.resolve(row)
            count = checked["points"]
        elif row["tech"] in passive_program.METHODS:
            checked, _ = plans.passive(row)
            count = checked["points"]
        else:
            _, review = capture._resolve_we1_plan(targets.operational(row))
            count = review["samples"]
    except (ValueError, ArithmeticError) as exc:
        return dict(scope=scope, matches=False, reason=str(exc))
    return dict(scope=scope, matches=True, sampleLimit=count)


def status(audit, *, editor=False):
    row = audit["inputPlan"]
    tech = row["tech"]
    result = compile_requests(audit)
    evidence = "editor-we1" if tech in EDITOR_WE1 else FIXED.get(tech, "none")
    result.update(sampleAllowed=False, methodEvidence=evidence, routes=[])
    if editor and tech in sample_route.METHODS_SUPPORTED:
        try:
            _, program, _ = sample_route.resolve(row)
        except (ValueError, ArithmeticError) as exc:
            result["samplePlan"] = dict(matches=False, reason=str(exc))
        else:
            result["samplePlan"] = dict(matches=True, points=program["points"])
        return result
    try:
        scopes = plans.acquisition_targets(None, None, dict(method=tech))
    except ValueError as exc:
        result["routeError"] = str(exc)
    else:
        result["routes"] = [_route(row, scope) for scope in scopes]
    return result
