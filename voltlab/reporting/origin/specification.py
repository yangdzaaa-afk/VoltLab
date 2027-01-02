"""Freeze an already-prepared view and its complete raw inputs for OPJU."""

import json
from copy import deepcopy
from datetime import datetime, timezone

import numpy as np

from voltlab import __version__
from voltlab.data.tables import table_of
from voltlab.reporting import time_axis
from voltlab.reporting.origin import analysis, schema
from voltlab.reporting.paper import chart


def build(result, items, options, *, bounds=None, partial=False, single_multicolumn=False):
    """Freeze a stable input/result snapshot, with no mutable aliases after return.

    The caller must keep the provided acquisition/result stable during this call.
    The later worker consumes only this independent data spec, not live arrays.
    """
    native = {}
    cfg = options.get("paper")
    preview = chart(
        result, "png", cfg, bounds=bounds, native=native, native_multicolumn=single_multicolumn
    )
    if len(native["lines"]) > 2000:
        raise ValueError("单个原生 OPJU 图最多支持 2000 条曲线")
    styles = [schema.curve_style(line, i) for i, line in enumerate(native["lines"])]
    axis = time_axis.choose(result, cfg, extent=time_axis.planned_extent(result, bounds))
    displayed = time_axis.display_table(result, cfg, axis=axis)
    results = table_of(items, displayed)
    if getattr(result[1], "spectra", None):
        # Circuit analysis uses a legacy " fit" suffix for both predictions
        # and unfit models. Match the renderer without rewriting source names.
        for i, (table, style) in enumerate(zip(results, result[1].styles, strict=True)):
            if style == "model":
                results[i] = (table[0].removesuffix(" fit") + " model", *table[1:])
    metadata = dict(
        format="VoltLab native OPJU/1",
        application=__version__,
        created=datetime.now(timezone.utc).isoformat(),
        opening="首次用 Origin 打开时，固定的 ProjectEvents.ogs 从本工程工作表生成原生图；保存后重开保留编辑。",
        parameters=deepcopy(options),
        notes=deepcopy(result[2]),
        labels=deepcopy(result[0]),
        display_labels=deepcopy(displayed[0]),
        partial=partial,
        sources=[
            dict(
                name=str(n),
                kind=d[0],
                technique=getattr(n, "technique", None),
                scan_mV_s=getattr(n, "scan", None),
                points=len(d[1]),
            )
            for n, d in items
        ],
    )
    if getattr(result[1], "tafel", None):
        metadata["tafel"] = [dict(slope_mV_dec=m, intercept_mV=b, r2=r2) for m, b, r2 in result[1].tafel]
    if getattr(result[1], "display_fit", None):
        m, b, r2 = result[1].display_fit
        suffix = " cm⁻²" if "area_cm2" in result[1].capacitance else ""
        metadata["linearFit"] = {f"Slope (F{suffix})": m, f"Intercept (mA{suffix})": b, "R²": r2}
    elif options.get("mode") == "window" and getattr(result[1], "fit", None):
        m, b, r2 = result[1].fit
        metadata["linearFit"] = {"Slope (Y/X)": m, "Intercept (Y)": b, "R²": r2}
    return dict(
        native=native,
        styles=styles,
        raw=deepcopy(table_of(items)),
        result=deepcopy(results),
        extracted=deepcopy(analysis.extracted(result)),
        metadata=metadata,
    ), preview


def _json(value):
    if isinstance(value, np.generic):
        return value.item()
    raise TypeError("原生工程包含无法序列化的条件 " + type(value).__name__)


def as_text(value):
    return json.dumps(value, ensure_ascii=False, default=_json, allow_nan=False, separators=(",", ":"))
