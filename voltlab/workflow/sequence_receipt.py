"""Read the committed VLT before a device queue may move to the next item."""

from copy import deepcopy

from voltlab.acquisition.we1_record import verify, verify_stopped
from voltlab.workflow import sessions


def tag(group, step):
    # Completed steps reused in a new recovery group retain the old key and index.
    return dict(
        key=step.get("origin", group["key"]),
        step=step["ordinal"],
        port=group["port"],
        scope=step["scope"],
        plan=deepcopy(step["frozen"]),
    )


def inspect(group, step, path):
    items, settings, state = sessions.load(path, single_input=True)
    summary = sessions.describe(path)
    if (
        settings.get("deviceSequence") != tag(group, step)
        or summary["source"] != "instrument"
        or not items
        or step["type"] != items[0][0].technique
    ):
        raise ValueError("原始记录与当前序列、方案、接线或方法不符")
    name, data = items[0]
    size = len(data[1])
    meta = name.metadata or {}
    if step["scope"] == "internal-resistor-only" and any(
        (x.metadata or {}).get("端口") != group["port"] for x, _ in items
    ):
        raise ValueError("VLT 未确认本段端口")
    if step["scope"] == "external-we1-only":
        if meta.get("连接位置") != "本机 USB":
            raise ValueError("外接 WE1 的 VLT 不是本机入口")
        audit = step["frozen"].get("coordinateAudit")
        expected_row = audit["operationalPlan"] if audit is not None else step["frozen"]["row"]
        if audit is not None and (
            settings.get("plannedDeviceCheck") != step["frozen"]
            or meta.get("输入方案标度审核（非样品校正）") != audit
            or meta.get("原始参比计划参数") != step["frozen"]["raw"]
        ):
            raise ValueError("输入坐标审核与实际原始参比计划不符")
        if meta.get("实验方案") != expected_row:
            raise ValueError("外接 WE1 原方案与冻结记录不符")
        evidence = meta.get("WE1 原始记录")
        if state == "complete":
            checked = verify(evidence)
            if len(checked.samples) != size:
                raise ValueError("外接 WE1 实收与证据不符")
        elif state == "stopped" and evidence and evidence.get("operator_stop") is True:
            verify_stopped(evidence)
    elif settings.get("plannedDeviceCheck") != step["frozen"]:
        raise ValueError("内阻程序与单项审核记录不符")
    if state == "complete":
        integrity = summary["integrity"]
        if (
            size != step["count"]
            or len(items) != 1
            or summary["points"] != size
            or summary["closed"] is not True
            or summary["exitSent"] is not True
            or integrity["storage"] != "contiguous"
            or integrity["metadata"] != "consistent"
            or integrity["plan"] != "matched"
            or meta.get("溢出点数", 0)
        ):
            raise ValueError("本段点数、退出、关闭、溢出或文件证据不符，不能运行下一项")
    return items, settings, state
