"""Sequence review, replay and export from the desktop."""

from voltlab.desktop import dialogs
from voltlab.reporting.paper import get_bounds
from voltlab.reporting.worklist_report import export
from voltlab.workflow.pipeline import prepare
from voltlab.workflow.worklist import allowed, details, index, load, propose, reopen


def dispatch(api, cmd, p):
    batch = api._batch
    if cmd == "batchSuggest":
        if not p.get("rows"):
            return dict(choices=[], modes=[allowed(item) for item in api._items])
        return propose(p["rows"], api._items, p.get("order"))
    if cmd == "batchReview":
        return batch.review(p, api._items, prepare)
    if cmd == "batchConfirm":
        return batch.start(p)
    if cmd == "batchNext":
        if api._session and api._session.thread.is_alive():
            raise ValueError("已有回放")
        reply, api._session, api._bounds = batch.begin(
            p["key"], api._items, p["seconds"], prepare, get_bounds
        )
        return reply
    if cmd in ("batchFinish", "batchStop"):
        return batch.finish(p["key"], prepare, cmd == "batchStop")
    if cmd == "batchHistory":
        return index()
    if cmd == "batchDetails":
        return details(load(p["key"]))
    if cmd == "batchResume":
        return reopen(p["key"], api._items)
    if cmd in ("batchExcel", "batchPdf"):
        kind = "xlsx" if cmd == "batchExcel" else "pdf"
        content = export(load(p["key"]), kind, prepare)
        return dialogs.save_as("VoltLab-Sequence." + kind, content)
    raise ValueError("未知序列操作")


COMMANDS = dict.fromkeys(
    (
        "batchSuggest",
        "batchReview",
        "batchConfirm",
        "batchNext",
        "batchFinish",
        "batchStop",
        "batchHistory",
        "batchDetails",
        "batchResume",
        "batchExcel",
        "batchPdf",
    ),
    dispatch,
)
