"""Export only a live recorder's published raw prefix without locking its database."""

import json
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from voltlab.workflow import sessions
from voltlab.workflow.pipeline import raw_view
from voltlab.workflow.storage.channels import encode, iter_blocks
from voltlab.workflow.storage.publish import publish, staging

STAGE = "阶段快照（采集未结束）"


@dataclass(frozen=True)
class Snapshot:
    source_path: Path
    source_kind: str
    items: tuple
    counts: tuple
    meta: tuple
    options: str
    stamp: str

    def save(self, destination):
        destination = Path(destination)
        if destination.suffix.lower() != ".vlt":
            raise ValueError("请选择 VLT 阶段快照")
        if destination.resolve() == self.source_path.resolve():
            raise ValueError("不能用阶段快照覆盖正在采集的原始记录")
        with staging(destination) as temp:
            # The original SQLite file is never opened. The writer holds no
            # lock from us, even while a large frozen prefix is being exported.
            recorder = sessions.Recorder(temp, self.meta, self.options, self.source_kind)
            try:
                recorder.write(iter_blocks(self.items, [0] * len(self.counts), self.counts))
            finally:
                recorder.close()
            summary = sessions.describe(temp)
            _, _, status = sessions.load(temp, single_input=True)
            sessions.timeline(temp)
            if status != "incomplete" or summary["finish"] != STAGE:
                raise ValueError("阶段快照状态回读不符")
            publish(temp, destination)
        return dict(
            file=destination.name,
            path=str(destination),
            record=self.source_path.name,
            counts=list(self.counts),
            points=sum(self.counts),
            stamp=self.stamp,
            state=status,
        )


def capture(run, record, *, source_kind):
    """Latch the committed raw prefix and visible channel; numerical drafts cannot leak in."""
    if source_kind not in ("capture", "instrument") or record != run.path.name:
        raise ValueError("当前采集记录已变化，请重新导出阶段快照")
    with run.lock:
        if run.state != "running" or not run.accepting or run.stop.is_set():
            raise ValueError("本次采集已经结束或正在停止，请从历史记录另存")
        counts = tuple(run.counts)
        if not counts or max(counts) < 2:
            raise ValueError("请等待至少两个完整采样点落盘后再导出阶段快照")
        # Stream publishes a new item collection only after Recorder.write()
        # commits. Its existing numeric prefixes are append-only and frame
        # bytes immutable. Hold references, not the acquisition lock, while
        # writing the independent file (including after a native save picker).
        items = tuple(run.items)
        meta = deepcopy(run.meta)
        initial = json.loads(run.initial)
        # Selecting a channel is a transient view choice. The explicitly
        # saved stage file should open the channel currently on screen, but
        # never inherit the draft's numerical transformations or conditions.
        context = deepcopy(run.settings["capture"])
        context["channel"] = run.channel
        stamp = datetime.now().astimezone().isoformat(timespec="milliseconds")
    # This is a deliberately saved raw prefix, not another revision of live
    # analysis. Use the initial measurement conditions, retaining the chosen
    # visible channel among the committed points, but omit transient analysis options.
    options = raw_view(initial)
    options["capture"] = context
    rows = []
    for row, count in zip(meta, counts, strict=True):
        details = dict(row[6] or {})
        details.update(
            阶段快照=True,
            快照来源记录=record,
            快照时间=stamp,
            快照已提交点数=count,
            源采集状态=details.get("接收状态"),
            接收状态=STAGE,
        )
        rows.append((*row[:6], details, *row[7:]))
    return Snapshot(run.path, source_kind, items, counts, tuple(rows), encode(options), stamp)
