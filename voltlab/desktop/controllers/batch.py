"""Sequence review, replay and export from the desktop."""

from voltlab.desktop import dialogs
from voltlab.desktop.controllers import capture, trial_batch
from voltlab.reporting.paper import get_bounds
from voltlab.reporting.worklist_report import export
from voltlab.workflow.pipeline import prepare
from voltlab.workflow.worklist import allowed, details, index, load, propose, reopen


def dispatch(api, cmd, p):
    batch = api._batch
    if cmd == "trialReview":
        return trial_batch.review(api, p)
    if cmd == "trialNext":
        return trial_batch.begin(api, p)
    if cmd == "batchSuggest":
        if not p.get("rows"):
            return dict(choices=[], modes=[allowed(item) for item in api._items])
        return propose(p["rows"], api._items, p.get("order"))
    if cmd == "batchReview":
        return batch.review(p, api._items, prepare)
    if cmd == "batchConfirm":
        if batch.expect(p["key"]).get("trial"):
            api._capture.check("trialNext")
            capture._idle(api)
            return trial_batch.confirm(batch, p)
        return batch.start(p)
    if cmd == "batchNext":
        if api._session and api._session.thread.is_alive():
            raise ValueError("已有回放")
        reply, api._session, api._bounds = batch.begin(
            p["key"], api._items, p["seconds"], prepare, get_bounds
        )
        return reply
    if cmd in ("batchFinish", "batchStop"):
        if api._capture.pending and batch.run is api._session:
            raise ValueError("请先结束本项试读并接收最后一批数据")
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
        "trialReview",
        "trialNext",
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
