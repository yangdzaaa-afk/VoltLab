"""Candidate workbook for a source view and associated fit, not a production export.

Both independently rendered specs must already satisfy the established single
graph contract. Graphs have separate raw/results provenance and plotted columns;
the second graph never relies on the first graph's active worksheet or layer.
No candidate data is routed through the verified single-graph runtime.
"""

from voltlab.reporting.origin import sheets

SHEETS = sheets.SHEETS + tuple(name + "2" for name in sheets.SHEETS)


def workbook(source, fit):
    """Map exactly two frozen specs; reject an unsupported graph before any write."""
    result = sheets.sheets(source)
    result.update({name + "2": columns for name, columns in sheets.sheets(fit).items()})
    assert tuple(result) == SHEETS
    return result
