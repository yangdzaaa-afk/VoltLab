"""Native save picker for the committed prefix of this window's active stream."""

from voltlab.desktop import dialogs
from voltlab.desktop.controllers import capture
from voltlab.workflow import live_snapshot
from voltlab.workflow.streaming import Stream


def save(api, _cmd, payload):
    run = api._session
    if (
        not isinstance(payload, dict)
        or set(payload) != {"record"}
        or not isinstance(payload["record"], str)
        or not isinstance(run, Stream)
        or not api._capture.pending
    ):
        raise ValueError("没有可导出的当前采集记录")
    snapshot = live_snapshot.capture(
        run,
        payload["record"],
        source_kind="instrument" if isinstance(run, capture.DEVICE_STREAMS) else "capture",
    )
    # The prefix is already latched and no source DB or acquisition lock is
    # held while the user selects a path. Cancelling creates no file.
    target = dialogs.select_destination(run.path.stem + " 阶段快照.vlt")
    return snapshot.save(target) if target is not None else None


COMMANDS = {"snapshotLive": save}
