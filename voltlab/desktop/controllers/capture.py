"""VLRX input selection, acquisition and handing the durable channels to the curve library."""

from uuid import uuid4

from voltlab.acquisition.examples import demonstration
from voltlab.acquisition.source import Source
from voltlab.data.reference import reference
from voltlab.desktop import dialogs
from voltlab.reporting.appearance import preferences
from voltlab.workflow.incoming import can_find_peaks, profile
from voltlab.workflow.streaming import Stream

# Until the last poll, the browser uses provisional row numbers for incoming
# channels. Leaving the actual library unchanged makes even a zero-point abort safe.
MUTATIONS = {
    "captureInspect",
    "captureStart",
    "examples",
    "open",
    "retrieve",
    "receiveTest",
    "clear",
    "restore",
    "importRecord",
    "begin",
    "batchNext",
    "batchResume",
    "watch",
    "tick",
    "cvAdd",
    "eisGenerate",
}


class Workspace:
    def __init__(self):
        self.token = None
        self.source = None
        self.pending = False
        self.ids = []

    def check(self, command):
        if self.pending and command in MUTATIONS:
            raise ValueError("请先结束离线接收")

    def publish(self, api, items, channel, options):
        if self.pending:
            self.ids = api._add(items)[1] if items else []
            self.pending = False
        return dict(files=api._list(), ids=self.ids[channel : channel + 1], options=options)


def inspect(api, _cmd, p):
    work = api._capture
    if p["source"] == "file":
        path = dialogs.open_file("VoltLab 离线接收 (*.vlrx)")
        if not path:
            return None
        source = Source(path)
    else:
        raw, title = demonstration(p["source"])
        source = Source(data=raw, title=title)
    work.source, work.token = source, uuid4().hex
    return dict(
        token=work.token,
        file=source.path is not None,
        title=source.title,
        origin=source.origin,
        method=source.method,
        planned=source.planned,
        channels=[
            dict(label=name.metadata.get("通道", ""), kind=data[0], peaks=can_find_peaks((name, data)))
            for name, data in source.items
        ],
    )


def start(api, _cmd, p):
    if api._watch is not None:
        raise ValueError("请先停止目录监测")
    if api._session and api._session.thread.is_alive():
        raise ValueError("请先结束回放")
    work = api._capture
    source = work.source
    if not source or work.token != p.get("token"):
        raise ValueError("来源已变化，请重新选择离线接收文件")
    channel = p["channel"]
    if type(channel) is not int or not 0 <= channel < len(source.items):
        raise ValueError("请选择有效的显示通道")
    options = p["options"]
    item = source.items[channel]
    mode = p.get("mode", "raw")
    if mode not in ("raw", "autopeak") or (mode == "autopeak" and not can_find_peaks(item)):
        raise ValueError("此通道不支持所选的分析方式")
    # A new stream has its own original electrode scale and current convention.
    # Never inherit a previous sample's correction, interval, fitted curve or labels.
    has_potential = item[1][0] in ("E", "V", "ZE")
    settings = profile(dict(options, basis="raw", currentSign="record"), has_potential=has_potential)
    settings.update(mode=mode, paper=preferences(options.get("paper", {})))
    if has_potential:
        settings["shift"] = str(reference(settings["ref"]))
    run = Stream(
        source,
        settings,
        channel=channel,
        seconds=p["seconds"],
        follow=p.get("follow", False),
        idle=p.get("idle", 0),
    )
    offset = len(api._items)
    files = api._list() + api._list(source.items)
    run.start()
    api._session = run
    api._chart = api._editor = api._bounds = None
    work.pending, work.source, work.token = True, None, None
    work.ids = []
    return dict(
        record=run.path.name,
        files=files,
        ids=[offset + channel],
        options=run.settings,
        offset=offset,
    )


COMMANDS = {"captureInspect": inspect, "captureStart": start}
