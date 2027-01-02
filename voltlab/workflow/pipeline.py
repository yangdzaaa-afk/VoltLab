"""Apply experiment checks and processing consistently for replay, reports and interactive analysis."""

from voltlab.analysis import convention, corrosion
from voltlab.analysis.core import process
from voltlab.analysis.impedance import results as eis_results
from voltlab.analysis.measure import automatic, interval, measure
from voltlab.analysis.peaks import manual as manual_studio
from voltlab.analysis.peaks import plots as graph_studio
from voltlab.analysis.processing import derive, transform
from voltlab.analysis.quantitation import report as quant_report
from voltlab.analysis.simulation import results as cv_results
from voltlab.data import be, bench, current_program, noise, phases
from voltlab.data.conditions import RECORDED, analysis_conditions, analysis_defaults, recorded_transforms
from voltlab.data.reference import reference
from voltlab.data.units import scale_current
from voltlab.experiments.thresholds import check_limit, differences
from voltlab.workflow import coulometry, fourier, phase_report, stages
from voltlab.workflow.prefix import quality_notes, visible_name


def portion(items, percent):
    out = []
    for name, (k, x, y, f) in items:
        n = max(2, len(x) * percent // 100)
        out.append((visible_name(name, n), (k, x[:n], y[:n], None if f is None else f[:n])))
    return out


def raw_view(o):
    return dict(
        o,
        mode="raw",
        recipe=[],
        cycle="",
        scan="",
        r="",
        limit=100,
        paper={
            k: v
            for k, v in o.get("paper", {}).items()
            if k in ("unit", "chargeUnit", "voltageUnit", "timeUnit", "layout", "theme")
        },
    )


class Prepared(tuple):
    def __new__(cls, result, checks):
        labels, rows, notes = result
        value = super().__new__(cls, (labels, rows, [*notes, *checks]))
        value.checks = checks
        return value


def potential_shift(kind, options):
    basis = options.get("basis")
    if basis == "original" and kind in ("V", "E", "ZE"):
        return ""
    if basis == "rhe":
        return "0"
    if basis != "raw":
        raise ValueError("请确认电位标度")
    ref = options.get("ref")
    if not isinstance(ref, dict) or not ref.get("kind"):
        raise ValueError("缺少参比电极信息，请确认参比条件后再换算 RHE")
    return str(reference(ref))


def prepare(items, o, preview=False):
    if not items:
        raise ValueError("请选择曲线")
    resistor = bench.guard(items, o)
    warnings, mixed_original = (
        ([], False)
        if resistor or any(bench.we1(name) for name, _ in items)
        else analysis_conditions(items, o)
    )
    joint_peak_potential = o.get("mode") == "window" and o.get("relationship") == "log"
    recipe = o.get("recipe")
    joint_recipe = isinstance(recipe, list) and any(
        isinstance(step, dict) and step.get("op") in ("mean", "subtract") for step in recipe
    )
    # The existing mixed_original flag also protects the label of an already
    # converted source. When every source really is stored vs. RHE, their
    # original values have one confirmed common scale: no shift is needed.
    original_rhe = (
        mixed_original
        and (joint_peak_potential or joint_recipe)
        and o.get("basis") == "original"
        and analysis_defaults(items)["settings"]["basis"] == "rhe"
    )
    if original_rhe:
        mixed_original = False
    if (
        mixed_original
        and len(items) > 1
        and (
            joint_peak_potential
            or joint_recipe
            or o.get("mode") in {"cap", "tafel", "corrosion", "cvmodel", "report", "special"}
        )
    ):
        raise ValueError("所选曲线的电位基准不能确认一致，请先确认参比后再做联合分析")
    if not resistor and items[0][1][0] in ("E", "V", "ZE") and "basis" in o:
        o["shift"] = (
            "0" if original_rhe else "" if o["basis"] == RECORDED else potential_shift(items[0][1][0], o)
        )
    elif items[0][1][0] == "t" and phases.phased(items[0][0]):
        # One saved set of conditions is reused across both channels. Only
        # voltage levels in the stage table use the reference on a current trace.
        o.pop("shift", None)
    plan = o.get("conditionsFrom")
    events = [(name, check_limit(name, d, plan), differences(name, plan)) for name, d in items]
    checks = list(warnings)
    for (name, data), (_, event, diff) in zip(items, events, strict=True):
        info = getattr(name, "metadata", None) or {}
        checks.extend(quality_notes(name))
        if info.get("未记录参比") is True:
            checks.append(
                str(name)
                + (
                    " · 未记录参比，显示原始空载电位"
                    if not o.get("shift")
                    else " · 未记录参比，当前标度仅供显示检查"
                )
            )
        if info.get("核验范围"):
            checks.append(str(name) + " · " + info["核验范围"])
        if diff:
            checks.append(str(name) + "  ·  条件差异 · " + " · ".join(diff))
        if (
            event
            and plan
            and plan.get("tech") == "be"
            and event.get("unit") != "%"
            and not be.before(name)
            and str(plan.get("fields", {}).get("ratio", "")).strip()
        ):
            extra = check_limit(name, data, {"tech": "be", "fields": {"ratio": plan["fields"]["ratio"]}})
            if extra:
                checks.append("离线试算 · " + str(name) + "  ·  " + extra["text"])
        if event:
            checks.append("离线试算 · " + str(name) + "  ·  " + event["text"])
    transforms = recorded_transforms(items, o)
    if transforms:
        o.pop("currentRule", None)
        result = scale_current(process(items, o, trace_conditions=transforms), o.setdefault("paper", {}))
        for detail in transforms["details"]:
            offset, area = detail["shiftV"], detail["areaCm2"]
            parts = ([f"RHE 偏移 {offset:+.6g} V"] if offset is not None else []) + (
                [f"面积 {area:.6g} cm²"] if area is not None else []
            )
            if parts:
                checks.append(detail["trace"] + " · " + "；".join(parts))
    else:
        result = analyze(items, o, preview)
    if o.get("mode") in ("autopeak", "manual", "window") and hasattr(result[1], "metrics"):
        result[1].peak_outline = o.get("peakStyle") == "outline"
    if mixed_original:
        labels, rows, notes = result
        labels = tuple(
            "Potential (V, source scales)" if axis == "Potential (V, raw ref)" else axis
            for axis in labels
        )
        result = labels, rows, notes
    if resistor:
        labels, rows, notes = result
        labels, rows = bench.presentation(labels, rows, o)
        result = labels, rows, notes
    report = Prepared(result, checks)
    intervals = stages.statistics(items, o, preview=preview) or phase_report.statistics(
        items, o, preview=preview
    )
    if intervals:
        report.stages = intervals
    if resistor:
        report.bench = bench.statistics(items)
        if len(items) == 1 and report.bench.get("method") == "FTACV":
            fourier.update_bench(
                report.bench,
                items[0],
                fitted=getattr(result[1], "fitted", False),
                aligned=getattr(result[1], "aligned", False),
            )
            if report.bench.get("turn") and not report.bench.get("aligned"):
                report.checks.append(
                    "第 4,097 点与换向前一读数重复。当前保留原始顺序，可在傅里叶分析中切换到换向对齐。"
                )
                report[2].append(report.checks[-1])
    elif not o.get("recipe") and (
        o.get("mode", "raw") == "raw"
        or (o.get("mode") == "window" and getattr(result[1], "metrics", None))
    ):
        bounds = interval(o) if o.get("mode") == "window" else None
        drive = current_program.statistics(items, o, bounds)
        if drive:
            report.drive = drive
        summary = noise.statistics(items, bounds)
        if summary:
            report.noise = summary
    return report


def analyze(items, o, preview):
    if o.get("mode") in ("pulseCharge", "pulsePairs"):
        from voltlab.workflow.pulse_review import review

        o.pop("currentRule", None)
        result, _ = review(items, o)
        return scale_current(result, o.setdefault("paper", {}))
    if o.get("mode") == "fourier":
        o.pop("currentRule", None)
        return fourier.curves(items, o)
    if o.get("mode") in ("ssfSweep", "ssfHold"):
        o.pop("currentRule", None)
        return scale_current(bench.segment_curves(items, o), o.setdefault("paper", {}))
    if o.get("mode") == "netCharge":
        o.pop("currentRule", None)
        return scale_current(coulometry.background_curve(items, o), o.setdefault("paper", {}))
    if o.get("mode") in ("chargeTime", "currentRatio"):
        o.pop("currentRule", None)
        return scale_current(coulometry.curves(items, o), o.setdefault("paper", {}))
    if o.get("recipe"):
        items = derive(items, o)
    if items[0][1][0] == "E" and (
        o.get("mode") in ("autopeak", "special")
        or (o.get("r") and o.get("mode", "raw") in ("raw", "window", "tafel"))
    ):
        o["currentRule"] = convention.describe(items, o)
    else:
        o.pop("currentRule", None)
    if o.get("mode") == "cvmodel":
        return cv_results.calculate(items, o)
    if o.get("mode") == "special":
        return graph_studio.calculate(items, o)
    if o.get("mode") == "corrosion":
        return corrosion.calculate(items, o)
    if o.get("mode") == "report":
        return quant_report.calculate(items, o)
    if o.get("mode") == "circuit":
        return eis_results.evaluate(items, o["circuit"], preview)
    if o.get("mode") == "transform":
        return transform(items, o)
    if o.get("mode") == "autopeak":
        return automatic(items, o)
    if o.get("mode") == "manual":
        return manual_studio.calculate(items, o, preview)
    if o.get("mode") == "window":
        return measure(items, o, preview)
    return scale_current(process(items, o), o.setdefault("paper", {}))
