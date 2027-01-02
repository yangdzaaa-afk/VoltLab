"""Workbook for a source view and associated fit.

Both independently rendered specs must already satisfy the established single
graph contract. Graphs have separate raw/results provenance and plotted columns;
the second graph never relies on the first graph's active worksheet or layer.
A separately gated pair template is required; never pass this workbook to the single-graph worker.
"""

from voltlab.reporting.origin import sheets

SHEETS = sheets.SHEETS + tuple(name + "2" for name in sheets.SHEETS)
MODES = ("tafel", "cap")


def _related_xy(tables):
    """The paired family supplies editable XY, but no approved auxiliary N columns."""
    return sheets.worksheet(
        [
            (name, (labels[0], key), (arrays[0], data), {})
            for name, labels, arrays, _ in tables
            for key, data in zip(labels[1:], arrays[1:], strict=True)
        ]
    )


def workbook(source, fit):
    """Map exactly two frozen specs; reject an unsupported graph before any write."""
    result = sheets.sheets(source)
    tables, fields = fit.get("extracted", ((), ()))
    second = sheets.sheets(dict(fit, extracted=((), fields)))
    # Results2 has one XY group. Use a named slope summary there for
    # multiple polarisation traces; keep every series separate in Results.
    # Plot2 and Fit2 remain bound to the original independent fit series.
    fits = fit["metadata"].get("tafel")
    if fits and len(fits) > 1:
        result["Results"].extend(_related_xy(fit["result"]))
        second["Results"] = [
            sheets.numeric("Source #", list(range(1, len(fits) + 1)), "X"),
            sheets.numeric("Slope (mV/dec)", [row["slope_mV_dec"] for row in fits]),
        ]
    result["Results"].extend(_related_xy(tables))
    for book, spec in ((result, source), (second, fit)):
        if any(c[2] == "N" for c in book["Raw"]):
            book["Raw"] = _related_xy(spec["raw"])
    result.update({name + "2": columns for name, columns in second.items()})
    assert tuple(result) == SHEETS
    return result


def prepare_views(items, options, *, partial=False):
    """Freeze associated source and currently selected fit, with real chart renders.

    The current fit is always rendered exactly as single-graph export would be.
    Its analysis-specific limits/annotations must not be applied to a different
    physical coordinate system. Source is the existing raw-view convention.
    """
    from copy import deepcopy

    from voltlab.reporting.origin import specification
    from voltlab.workflow.pipeline import prepare, raw_view

    if options.get("mode") not in MODES:
        raise ValueError("双图窗候选只支持有明确原始曲线关联的 Tafel 或 Cdl 拟合")
    fit_options = deepcopy(options)
    source_options = raw_view(deepcopy(options))
    # Fit-only iR correction / selected cycles or recipes remain in the
    # analysis parameters. The raw view intentionally preserves full sources.
    fit_result = prepare(items, fit_options)
    fit, fit_png = specification.build(fit_result, items, fit_options, partial=partial)
    source_result = prepare(items, source_options)
    source, source_png = specification.build(source_result, items, source_options, partial=partial)
    return (source, fit), (source_png, fit_png)
