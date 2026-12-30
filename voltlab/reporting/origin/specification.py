"""Freeze an already-prepared view and its complete raw inputs for OPJU."""

import json
from datetime import datetime, timezone

import numpy as np

from voltlab import __version__
from voltlab.data.tables import table_of
from voltlab.reporting import time_axis
from voltlab.reporting.origin import schema
from voltlab.reporting.paper import chart


def build(result, items, options, *, bounds=None, partial=False):
    """Return the current publication PNG and a data-only native project spec."""
    native = {}
    cfg = options.get("paper")
    preview = chart(result, "png", cfg, bounds=bounds, native=native)
    if len(native["lines"]) > 2000:
        raise ValueError("单个原生 OPJU 图最多支持 2000 条曲线")
    styles = [schema.curve_style(line, i) for i, line in enumerate(native["lines"])]
    metadata = dict(
        format="VoltLab native OPJU/1",
        application=__version__,
        created=datetime.now(timezone.utc).isoformat(),
        opening="首次用 Origin 打开时，固定的 ProjectEvents.ogs 从本工程工作表生成原生图；保存后重开保留编辑。",
        parameters=options,
        notes=result[2],
        labels=result[0],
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
    axis = time_axis.choose(result, cfg, extent=time_axis.planned_extent(result, bounds))
    return dict(
        native=native,
        styles=styles,
        raw=table_of(items),
        result=table_of(items, time_axis.display_table(result, cfg, axis=axis)),
        metadata=metadata,
    ), preview


def _json(value):
    if isinstance(value, np.generic):
        return value.item()
    raise TypeError("原生工程包含无法序列化的条件 " + type(value).__name__)


def as_text(value):
    return json.dumps(value, ensure_ascii=False, default=_json, allow_nan=False, separators=(",", ":"))
