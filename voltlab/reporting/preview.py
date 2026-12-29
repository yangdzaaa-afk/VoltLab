"""Build SVG previews and return the same geometry used for cursor and export."""

import base64

import numpy as np

from voltlab.experiments.station import program
from voltlab.reporting.paper import chart, limits


def waveform(row):
    d = program(row)

    class PlanRows(list):
        pass

    rows = PlanRows([("plan", d.pop("x"), d.pop("y"), None)])
    rows.gaps = d.pop("gaps")
    rows.windows = d.pop("windows")
    data = ((d["unit"], d["axis"]), rows, [])
    d["geometry"] = {}
    d["img"] = base64.b64encode(chart(data, "svg", row.get("paper"), geometry=d["geometry"])).decode()
    return d


def stage_limits(rows, y):
    """Use displayed units for the segment zoom, independent of the table's µA and µC."""
    if y is None:
        return rows
    detail = []
    for row in rows:
        part = y[row["first"] - 1 : row["last"]]
        lo, hi = float(np.min(part)), float(np.max(part))
        pad = max((hi - lo) * 0.05, abs(lo) * 1e-8)
        if hi == lo:
            pad = max(abs(lo) * 0.05, 0.05)
        detail.append(dict(row, zoomY=limits(lo - pad, hi + pad)[:2]))
    return detail


def frame(result, o, bounds=None):
    geom = dict(currentRule=o.get("currentRule", ""), checks=getattr(result, "checks", []))
    if hasattr(result, "bench"):
        geom["bench"] = result.bench
    if hasattr(result, "noise"):
        geom["noise"] = result.noise
    if hasattr(result[1], "ft_view"):
        geom["ftView"] = result[1].ft_view
        if getattr(result[1], "fitted", False):
            geom["ftMethod"] = "joint"
        if hasattr(result[1], "harmonics"):
            geom["harmonics"] = result[1].harmonics
    if hasattr(result, "stages"):
        stages = result.stages
        y = (
            result[1][0][2]
            if o.get("mode", "raw") in ("raw", "chargeTime") and len(result[1]) == 1
            else None
        )
        geom["stages"] = dict(stages, rows=stage_limits(stages["rows"], y))
    if hasattr(result, "drive"):
        geom["drive"] = dict(result.drive, steps=result.drive["steps"][-6:])
    if hasattr(result[1], "cv"):
        geom["cvmodel"] = result[1].summary
    if hasattr(result[1], "special"):
        geom["special"] = result[1].special
    if hasattr(result[1], "corrosion"):
        geom["corrosion"] = result[1].corrosion
    if hasattr(result[1], "entries"):
        geom.update(report=result[1].entries)
    if hasattr(result[1], "spectra"):
        geom.update(circuits=result[1].details, fitted=result[1].fitted, styles=result[1].styles)
    if hasattr(result[1], "hand"):
        geom.update(hand=result[1].hand)
    if hasattr(result[1], "metrics"):
        geom["metrics"] = [
            {
                key: (float(value) if isinstance(value, np.number) else value)
                for key, value in stats.items()
            }
            for _, stats in result[1].metrics
        ]
    return [
        base64.b64encode(chart(result, "svg", o.get("paper"), bounds, geom)).decode(),
        result[2][: -len(geom["checks"])] if geom["checks"] else result[2],
        [row[0] for row in result[1]],
        [[float(row[1][-1]), float(row[2][-1])] for row in result[1]],
        result[0],
        geom,
    ]
