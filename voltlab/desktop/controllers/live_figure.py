"""Export the last displayed, committed stage, independently of the recording."""

import io
import json
import os
import re
from collections import deque
from copy import copy, deepcopy
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from uuid import uuid4
from xml.sax.saxutils import escape

from PIL import Image, PngImagePlugin

from voltlab.desktop import dialogs
from voltlab.desktop.controllers.origin_export import PREFLIGHT
from voltlab.formats.portable_csv import encode
from voltlab.reporting.origin import runtime, specification
from voltlab.reporting.paper import chart
from voltlab.reporting.workbook import book
from voltlab.workflow.live_snapshot import STAGE
from voltlab.workflow.pipeline import Prepared
from voltlab.workflow.storage.publish import publish, staging
from voltlab.workflow.streaming import Stream

FORMATS = {"opju", "png", "svg", "pdf", "csv", "xlsx"}


@dataclass(frozen=True)
class Figure:
    run: Stream
    record: str
    token: str
    revision: int
    channel: int
    stamp: str
    items: tuple
    result: Prepared
    options: dict
    bounds: object
    geometry: dict

    @property
    def counts(self):
        return [len(data[1]) for _, data in self.items]


def remember(api, run, info, items, result, options, bounds, frame):
    """Only cache an actual successful rendered frame from the current stream.

    Stream publishes new append-only arrays and metadata with every commit;
    selected slices remain immutable. Keep at most two frame references so an
    already-in-flight poll cannot replace the frame which the user clicked.
    """
    if api._retired or info["state"] != "running" or not api._capture.pending or not items:
        return
    if frame[-1].get("warning"):
        return
    cache = getattr(api, "_stage_figures", None)
    if cache is None or (cache and cache[-1].run is not run):
        api._stage_figures = cache = deque(maxlen=2)
    token = uuid4().hex
    cache.append(
        Figure(
            run,
            run.path.name,
            token,
            info["revision"],
            info["capture"]["channel"],
            datetime.now().astimezone().isoformat(timespec="milliseconds"),
            tuple(items),
            result,
            deepcopy(options),
            deepcopy(bounds),
            {key: deepcopy(frame[-1].get(key)) for key in ("x", "y", "timeAxis") if key in frame[-1]},
        )
    )
    info["stageFigure"] = dict(token=token, counts=cache[-1].counts)


def freeze(api, payload):
    """Resolve a rendered token while the desktop lock is held, not from latest samples."""
    if (
        not isinstance(payload, dict)
        or set(payload) != {"record", "frame", "format"}
        or not all(isinstance(v, str) for v in payload.values())
        or payload["format"] not in FORMATS
    ):
        raise ValueError("阶段图导出请求无效")
    run = api._session
    if (
        api._retired
        or not isinstance(run, Stream)
        or not api._capture.pending
        or payload["record"] != run.path.name
    ):
        raise ValueError("当前采集记录已变更，请重新选择阶段图")
    figure = next(
        (
            f
            for f in (getattr(api, "_stage_figures", None) or ())
            if f.run is run and f.token == payload["frame"]
        ),
        None,
    )
    with run.lock:
        if (
            not figure
            or run.state != "running"
            or not run.accepting
            or run.stop.is_set()
            or figure.revision != run.revision
            or figure.channel != run.channel
        ):
            raise ValueError("阶段图正在更新或采集已结束，请重新选择当前已显示的图")
    return figure, payload["format"]


def _raw_items(figure):
    rows = []
    for name, data in figure.items:
        title = copy(name)
        title.metadata = dict(getattr(name, "metadata", None) or {})
        title.metadata.update(
            阶段快照=True,
            快照来源记录=figure.record,
            快照时间=figure.stamp,
            快照已提交点数=len(data[1]),
            接收状态=STAGE,
        )
        rows.append((title, data))
    return rows


def _description(figure):
    return dict(
        state=STAGE,
        record=figure.record,
        channel=figure.channel,
        points=figure.counts,
        revision=figure.revision,
        time=figure.stamp,
        axes=dict(
            x=figure.geometry["x"], y=figure.geometry["y"], timeAxis=figure.geometry.get("timeAxis")
        ),
        description="仅导出已显示通道的已提交前缀；全部通道请保存阶段 VLT。未保存分析草稿不写入历史。",
    )


def _workbook(figure, items, options, description):
    options["stageExport"] = description
    # Display tables must follow the same time units as the actual frame,
    # even when a known planned duration locked the X axis to hours.
    if unit := figure.geometry.get("timeAxis", {}).get("unit"):
        options.setdefault("paper", {})["timeUnit"] = unit
    labels, rows, notes = figure.result
    checks = figure.result.checks
    note = STAGE + " · 记录 " + figure.record + " · 仅所选通道已显示前缀"
    result = Prepared((labels, rows, [note, *(notes[: -len(checks)] if checks else notes)]), checks)
    result.__dict__.update(figure.result.__dict__)
    return book(result, items, options)


def _png(figure, options, description):
    # Use the exact prepared result and original bounds. The same high
    # resolution renderer, not a screen grab, preserves zoom and styling.
    geometry = {}
    pixels = chart(figure.result, "png", options.get("paper"), figure.bounds, geometry)
    # Refuse a mislabelled image rather than claiming a changed plot is the
    # old frame. Retain the PNG's pixel image, DPI and explicit phase metadata.
    if any(geometry[k] != figure.geometry[k] for k in ("x", "y")):
        raise ValueError("阶段图坐标与当前图不一致，请重新导出")
    with Image.open(io.BytesIO(pixels)) as im:
        meta = PngImagePlugin.PngInfo()
        meta.add_itxt("Description", json.dumps(description, ensure_ascii=False))
        buf = io.BytesIO()
        im.save(buf, format="PNG", pnginfo=meta, dpi=im.info.get("dpi", (300, 300)))
        return buf.getvalue()


def _vector(figure, options, description, fmt):
    # Preserve native vector artists and the exact view. Do not reassemble the
    # figure from an image or convert between formats. Stage identity travels
    # as standard document metadata, without a visible watermark on the plot.
    geometry = {}
    text = json.dumps(description, ensure_ascii=False)
    if fmt == "pdf":
        from matplotlib.backends.backend_pdf import PdfPages

        buf = io.BytesIO()
        with PdfPages(buf, metadata={"Title": "VoltLab 阶段当前图", "Subject": text}) as pages:
            chart(figure.result, "pdf", options.get("paper"), figure.bounds, geometry, pages=pages)
        data = buf.getvalue()
    else:
        data = chart(figure.result, "svg", options.get("paper"), figure.bounds, geometry)
        # Matplotlib's SVG has a standard root element. Insert a standard SVG
        # desc directly after its opening tag, leaving all vector/XML bytes
        # from the renderer unchanged. Escape the data-only provenance text.
        root = re.search(rb"<svg\b[^>]*>", data)
        if root is None:
            raise ValueError("无法识别 SVG 阶段图，未生成输出文件")
        end = root.end()
        desc = ("<desc>" + escape(text) + "</desc>").encode("utf-8")
        data = data[:end] + desc + data[end:]
    if any(geometry[k] != figure.geometry[k] for k in ("x", "y")):
        raise ValueError("阶段图坐标与当前图不一致，请重新导出")
    return data


def _opju(figure, items, options, description, render_lock):
    # Preflight must happen before the picker. Use the already prepared frame,
    # not a newly calculated view of a running acquisition. Native Plot and
    # Results coordinates use the displayed time unit; Raw retains seconds.
    if reason := runtime.stage_export_capability()[0]:
        raise ValueError(PREFLIGHT + reason)
    options["stageExport"] = description
    try:
        with render_lock:
            spec, _ = specification.build(
                figure.result, items, options, bounds=figure.bounds, partial=True
            )
        divisor = figure.geometry.get("timeAxis", {}).get("divisor", 1.0)
        if (
            list(spec["native"]["x"]["limits"]) != [value / divisor for value in figure.geometry["x"]]
            or list(spec["native"]["y"]["limits"]) != figure.geometry["y"]
        ):
            raise ValueError("阶段图坐标与当前图不一致，请重新导出")
        spec["metadata"]["notes"].insert(0, STAGE + " · 仅所选通道已显示前缀 · " + figure.record)
        plan = runtime.prepare_stage(spec)
    except ValueError as exc:
        raise ValueError(PREFLIGHT + str(exc)) from exc
    return spec, plan


def export(selection, *, render_lock):
    figure, fmt = selection
    items = _raw_items(figure)
    options = deepcopy(figure.options)
    description = _description(figure)
    spec, plan = (
        _opju(figure, items, options, description, render_lock) if fmt == "opju" else (None, None)
    )
    target = dialogs.select_destination(Path(figure.record).stem + f" 阶段当前图.{fmt}")
    if target is None:
        return None
    if target.suffix.lower() != "." + fmt:
        raise ValueError("请选择与阶段导出格式一致的文件名")
    if target.exists() or target.is_symlink():
        raise FileExistsError(target)
    if fmt == "opju":
        # The independently frozen/validated spec never changes during the
        # picker. The selected native writer and publication run without the
        # renderer/desktop lock; no live Origin instance or acquisition is used.
        data = runtime.encode(spec) if plan is None else runtime.encode_prepared(plan)
    elif fmt == "csv":
        # Single trace, untouched original coordinates and all auxiliary
        # columns; explicitly a prefix rather than a complete original run.
        if len(items) != 1:
            raise ValueError("请选择单一显示通道导出原始 CSV；全部通道请保存阶段 VLT")
        data = encode(items[0], partial=True)
    elif fmt in {"png", "svg", "pdf"}:
        with render_lock:
            data = (
                _png(figure, options, description)
                if fmt == "png"
                else _vector(figure, options, description, fmt)
            )
    else:
        # Workbook and disk output do not share Matplotlib's global state
        # or hold the desktop / acquisition lock.
        data = _workbook(figure, items, options, description)
    with staging(target) as temp:
        with temp.open("xb") as fp:
            fp.write(data)
            fp.flush()
            os.fsync(fp.fileno())
        publish(temp, target)
    return dict(
        path=str(target),
        record=figure.record,
        counts=figure.counts,
        state=STAGE,
        stamp=figure.stamp,
    )
