"""Freeze selected data then export outside the global desktop/acquisition lock."""

import copy
import os
from contextlib import nullcontext
from pathlib import Path
from tempfile import NamedTemporaryFile

from voltlab.desktop import dialogs
from voltlab.reporting.origin import runtime, specification
from voltlab.workflow.pipeline import prepare
from voltlab.workflow.storage.publish import publish


def freeze(api, payload):
    if api._retired or api._capture.pending:
        raise ValueError("请先完成采集，再从当前选中曲线导出 OPJU。")
    if not isinstance(payload, dict) or set(payload) != {"ids", "o"}:
        raise ValueError("OPJU 导出参数无效。")
    ids, options = payload["ids"], payload["o"]
    if (
        not isinstance(ids, list)
        or not ids
        or any(type(i) is not int or not 0 <= i < len(api._items) for i in ids)
        or len(set(ids)) != len(ids)
        or not isinstance(options, dict)
        or options.get("limit") not in (None, "", 100, "100")
    ):
        raise ValueError("请选择有效的完整记录；阶段数据请先保存为独立 VLT 快照。")
    return copy.deepcopy([api._items[i] for i in ids]), copy.deepcopy(options)


def _publish(path, payload):
    """A validated worker output is committed exclusively, never overwriting a file."""
    temp = None
    try:
        with NamedTemporaryFile(
            prefix=".voltlab-opju-", suffix=".tmp", dir=path.parent, delete=False
        ) as fp:
            temp = Path(fp.name)
            fp.write(payload)
            fp.flush()
            os.fsync(fp.fileno())
        # Python's Windows rename fails if the destination exists; it also
        # works on same-volume FAT/exFAT where hard links are unavailable.
        # POSIX rename would overwrite, so only publish by exclusive hard link
        # there. Never fall back to replace or create a partially visible file.
        try:
            publish(temp, path)
        except FileExistsError:
            raise
        except OSError as exc:
            raise ValueError("目标目录不支持安全的独占保存，请选择其他目录；未覆盖原件。") from exc
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


# The bridge transmits only a message string on errors. Keep a stable prefix
# for expected preflight incompatibilities (no picker or file was opened).
PREFLIGHT = "OPJU 导出前检查未通过："


def _partial(items):
    # Stage snapshots and portable CSV prefixes are legitimate independent
    # records, but exporting their complete saved length does not make them
    # a complete original acquisition.
    return any(
        (meta := getattr(name, "metadata", None) or {}).get("阶段快照") is True
        or meta.get("数据范围") == "导出片段"
        or meta.get("接收状态") in ("标记时刻", "已读片段")
        for name, _ in items
    )


def export(selection, render_lock=None):
    items, options = selection
    partial = _partial(items)
    # Saved prefixes are checked against the stage family, not ordinary
    # availability. Do not mistake a complete saved prefix for a full run.
    reason = runtime.stage_export_capability()[0] if partial else runtime.export_unavailable()
    if reason:
        raise ValueError(PREFLIGHT + reason)
    # Matplotlib's renderer changes process-wide rcParams. Share the desktop's
    # existing render lock for this preparation only; the picker, potentially
    # long COM subprocess and publication must not block acquisition/UI calls.
    try:
        with render_lock if render_lock is not None else nullcontext():
            result = prepare(items, options)
            spec, _png = specification.build(
                result, items, options, partial=partial, single_multicolumn=True
            )
        # Validate all resulting worksheet values, not just the plotted artists.
        # The same independently frozen spec is used after selection; do not
        # re-render or re-read mutable chart inputs while the picker is open.
        plan = runtime.prepare_export(spec)
    except ValueError as exc:
        raise ValueError(PREFLIGHT + str(exc)) from exc
    target = dialogs.select_destination("VoltLab.opju")
    if target is None:
        return "已取消"
    if target.exists() or target.is_symlink():
        raise FileExistsError(target)
    data = runtime.encode(spec) if plan is None else runtime.encode_prepared(plan)
    _publish(target, data)
    return "已保存到 " + str(target) + "（首次用 Origin 打开需允许工程事件生成原生图）"


def preview_pair(selection, render_lock=None):
    """Internal candidate: two real previews, no destination, template or COM.

    The same freeze contract as the verified single-graph export prevents
    another selection or edited analysis interval leaking into either view.
    """
    import base64

    from voltlab.reporting.origin import pair, pair_runtime

    items, options = selection
    with render_lock if render_lock is not None else nullcontext():
        specs, pngs = pair.prepare_views(items, options, partial=_partial(items))
    workbook = pair_runtime.validate(specs)  # validate both before returning preview
    # A global pair catalog does not guarantee this exact two-view schema.
    try:
        pair_runtime.prepare_workbook(workbook)
        reason = ""
    except ValueError as error:
        reason = str(error)
    return dict(
        nativeAvailable=not bool(reason),
        reason=reason,
        views=[
            dict(
                role=role,
                mode=spec["metadata"]["parameters"]["mode"],
                labels=spec["metadata"]["display_labels"],
                limits=[spec["native"][axis]["limits"] for axis in "xy"],
                curves=len(spec["native"]["lines"]),
                sources=spec["metadata"]["sources"],
                partial=spec["metadata"]["partial"],
                image=base64.b64encode(png).decode("ascii"),
            )
            for role, spec, png in zip(("source", "fit"), specs, pngs, strict=True)
        ],
    )


def export_pair(selection, render_lock=None):
    """Explicit related-view export; one verified project, never a fallback."""
    from voltlab.reporting.origin import pair, pair_runtime

    items, options = selection
    if options.get("mode") not in pair_runtime.MODES:
        raise ValueError(PREFLIGHT + "关联原图仅支持 Tafel 或 Cdl 拟合。")
    if reason := pair_runtime.export_capability()[0]:
        raise ValueError(PREFLIGHT + reason)
    try:
        with render_lock if render_lock is not None else nullcontext():
            specs, _ = pair.prepare_views(items, options, partial=_partial(items))
        workbook = pair_runtime.validate(specs)
        plan = pair_runtime.prepare_workbook(workbook)
    except ValueError as error:
        raise ValueError(PREFLIGHT + str(error)) from error
    target = dialogs.select_destination("VoltLab-related.opju")
    if target is None:
        return "已取消"
    if target.exists() or target.is_symlink():
        raise FileExistsError(target)
    data = pair_runtime.encode(workbook) if plan is None else runtime.encode_prepared(plan)
    _publish(target, data)
    return "已保存到 " + str(target) + "（原图和拟合图；首次打开需允许 Origin 工程事件）"
