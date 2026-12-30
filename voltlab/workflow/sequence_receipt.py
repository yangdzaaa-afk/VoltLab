"""Read the committed VLT before a device queue may move to the next item."""

from copy import deepcopy

import numpy as np

from voltlab.acquisition.checks import frequency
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


def _internal_impedance(name, data, config):
    """A queued internal EIS step also must match its stored raw windows."""
    plan = frequency.resolve(config)
    md = name.metadata
    if md.get("内置电阻") is not True:
        raise ValueError("内阻 EIS 记录来源不符")
    pairs = [dict(zero=md[k + " 档零点 / V"], gain=md[k + " 档增益"])
             for k in ("第一通道 10 V", "第二通道 10 V", "第一通道 2.5 V", "第二通道 2.5 V")]
    spec = plan.channel(*pairs)
    if plan.low < 100:
        frequency.validate_wave(md.get("交流波形核对"))
    values = []
    for i, raw in enumerate(name.frames, 1):
        pkt, _ = spec.sample(raw, i)
        values.append((pkt.values[0], -pkt.values[1], pkt.auxiliary[0]))
    if not np.array_equal(np.asarray(data[1:]), np.asarray(values).T):
        raise ValueError("内阻 EIS 曲线与原码复算不符")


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
    program = step["frozen"]["program"]
    context = settings.get("capture", {})
    be_endpoint = step["type"] == "BE" and program.get("ending") == "host-be-threshold"
    external_impedance = step["type"] == "IMP" and "externalImpedance" in program
    if be_endpoint and (step["scope"] != "external-we1-only" or program.get("points") is not None
            or program.get("endpointGuardPoints") != 20 or step["count"] != 20
            or meta.get("结束方式") != "实测电流比/累计电量截止" or meta.get("保护点数") != 20):
        raise ValueError("BE 截止与已审核的保护范围不符")
    if step["type"] == "IMP":
        if (data[0] != "Z" or getattr(name, "frames", None) is None or len(name.frames) != size
                or data[3] is None or step["frozen"].get("frequencyHz", [])[:size] != data[3].tolist()
                or (meta.get("检查设置") != program.get("externalImpedance", program.get("internal")))):
            raise ValueError("EIS 原始窗口与审核的原厂频率格不符")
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
        if external_impedance:
            # sessions.load independently recalculates every impedance window
            # in the we1-impedance context. It is not a one-channel WE1 ADC
            # receipt and must not be handed to we1_record.verify.
            if (context.get("origin") != "we1-impedance" or meta.get("外接阻抗") is not True
                    or meta.get("内置电阻") is not False or meta.get("端口") != group["port"]
                    or meta.get("核对的实验方案") != step["frozen"]):
                raise ValueError("外接 EIS 未核对本机接线、原始窗或方案")
        else:
            evidence = meta.get("WE1 原始记录")
            if state == "complete":
                checked = verify(evidence)
                if len(checked.samples) != size:
                    raise ValueError("外接 WE1 实收与证据不符")
                if be_endpoint and (not 2 <= size <= step["count"]
                        or meta.get("截止证据") != checked.trace["series"].get("endpoint")
                        or not isinstance(meta.get("截止证据"), dict)
                        or meta["截止证据"].get("index") != size
                        or evidence.get("operator_stop") is True):
                    raise ValueError("BE 未达到经原码复算的正常截止")
            elif state == "stopped" and evidence and evidence.get("operator_stop") is True and size >= 2:
                verify_stopped(evidence)
    elif settings.get("plannedDeviceCheck") != step["frozen"]:
        raise ValueError("内阻程序与单项审核记录不符")
    elif step["type"] == "IMP" and state == "complete":
        _internal_impedance(name, data, program["internal"])
    if state == "complete":
        integrity = summary["integrity"]
        if (
            (not 2 <= size <= step["count"] if be_endpoint else size != step["count"])
            or len(items) != 1
            or summary["points"] != size
            or summary["closed"] is not True
            or summary["exitSent"] is not True
            or integrity["storage"] != "contiguous"
            or integrity["metadata"] != "consistent"
            # Existing BE metadata records the final observed point count.
            # It is not a fixed acquisition count; normal endpoint above is
            # independently verified. Accept explicit future variable status
            # too, but never accept short/excess/unknown evidence.
            or integrity["plan"] not in (("matched", "variable") if be_endpoint else ("matched",))
            or meta.get("溢出点数", 0)
        ):
            raise ValueError("本段点数、退出、关闭、溢出或文件证据不符，不能运行下一项")
    return items, settings, state
