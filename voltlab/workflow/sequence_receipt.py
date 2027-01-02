"""Read the committed VLT before a device queue may move to the next item."""

from copy import deepcopy

import numpy as np

from voltlab.acquisition.checks import frequency, impt_clock, it_endpoint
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


def read_record(group, step, path):
    """Check file identity independently of evidence for continuing a queue."""
    items, settings, state = sessions.load(
        path, single_input=True, raw_sample_channels=step["scope"] == "sample"
    )
    summary = sessions.describe(path)
    check_identity(group, step, items, settings, state, summary)
    return items, settings, state, summary


def check_identity(group, step, items, settings, state, summary):
    if (
        settings.get("deviceSequence") != tag(group, step)
        or summary["source"] != "instrument"
        or summary["state"] != state
        or not items
        or step["type"] != items[0][0].technique
    ):
        raise ValueError("原始记录与当前序列、方案、接线或方法不符")
    if step["scope"] == "sample":
        row = {k: v for k, v in step["plan"].items() if k != "waitBefore"}
        if (
            settings.get("conditionsFrom") != row
            or step["frozen"]["row"] != row
            or summary.get("captureOrigin") != "sample-usb"
            or settings["capture"].get("method") != step["type"]
        ):
            raise ValueError("样品文件与序列的来源、方案或方法不符")


def inspect(group, step, path):
    items, settings, state, summary = read_record(group, step, path)
    if step["scope"] == "sample":
        from voltlab.workflow import sample_receipt

        sample_receipt.inspect(group, step, items, settings, state, summary)
        return items, settings, state
    name, data = items[0]
    size = len(data[1])
    meta = name.metadata or {}
    program = step["frozen"]["program"]
    context = settings.get("capture", {})
    be_endpoint = step["type"] == "BE" and program.get("ending") == "host-be-threshold"
    charge_endpoint = step["type"] == "i-t" and program.get("ending") == "host-it-charge-or-time"
    if charge_endpoint:
        evidence = meta.get("WE1 原始记录") or {}
        profile = evidence.get("configuration", {}).get("profile")
        it_endpoint.bounds(profile)
        if (
            step["scope"] != "external-we1-only" or program.get("points") is not None
            or not it_endpoint.has_charge(profile) or len(items) != 1
            or program.get("we1", {}).get("method") != "i-t"
            or context.get("origin") != "we1-live" or context.get("method") != "i-t"
            or step["count"] != profile["count"] or not 1 <= size <= step["count"]
            or program.get("maximumSamples") != profile["count"]
            or program.get("interval") != profile["ms"] / 1000
            or program.get("maximumDurationS") != (profile["ms"] / 1000) * profile["count"]
            or program.get("chargeLimitC") != profile["charge_pc"] / it_endpoint.CHARGE_SCALE
            or meta.get("结束方式") != "累计电量或最长时长截止"
            or meta.get("最长采样点数") != profile["count"]
            or meta.get("最长采集时长 / s") != profile["ms"] * profile["count"] / 1000
            or meta.get("累计电量截止 / C") != program["chargeLimitC"]
        ):
            raise ValueError("i-t 电量截止、原始程序与最长采集范围不符")
    timed_impedance = step["type"] == "IMPT"
    external_impedance = step["type"] in ("IMP", "IMPT") and "externalImpedance" in program
    pre_points = 0
    if be_endpoint:
        if (
            step["scope"] != "external-we1-only"
            or program.get("points") is not None
            or program.get("endpointGuardPoints") != step["count"]
            or meta.get("结束方式") != "实测电流比/累计电量截止"
            or meta.get("保护点数") != step["count"]
        ):
            raise ValueError("BE 截止与已审核的保护范围不符")
        pre_points = program.get("preElectrolysis", {}).get("points", 0)
        if (
            state == "complete"
            and pre_points
            and (
                len(items) != 2
                or len(items[1][1][1]) != pre_points
                or items[1][0].metadata.get("电解阶段") != "预电解"
                or meta.get("电解阶段") != "正式电解"
            )
        ):
            raise ValueError("BE 预电解与审核程序不符")
    if timed_impedance:
        config = program.get("externalImpedance", {})
        windows, elapsed = impt_clock.bounds(config.get("spacing_ms"), config.get("duration_ms"))
        events = meta.get("定时窗核查")
        if (
            not external_impedance or step["scope"] != "external-we1-only"
            or program.get("points") is not None or program.get("ending") != "native-timed-window"
            or step["count"] != windows
            or program.get("endpointGuardPoints") != step["count"]
            or program.get("endpointGuardSeconds") != elapsed / 1000
            or len(items) != 3 or type(events) is not list or not 1 <= len(events) <= step["count"]
            or sum(event.get("stored") is True for event in events) != size
            or any(
                n.metadata.get("计划点数") is not None
                or n.metadata.get("外接阻抗") is not True
                or n.metadata.get("内置电阻") is not False
                or n.metadata.get("端口") != group["port"]
                or n.metadata.get("连接位置") != "本机 USB"
                or n.metadata.get("检查设置") != config
                or n.metadata.get("保护窗数") != step["count"]
                or n.metadata.get("定时策略") != "native-timed-window"
                or n.metadata.get("设定逻辑时长 / s") != config["duration_ms"] / 1000
                or n.metadata.get("设定存点间隔 / s") != config["spacing_ms"] / 1000
                or n.metadata.get("定时窗核查") != events
                or d[0] != "ZT" or len(d[1]) != size
                for n, d in items
            )
        ):
            raise ValueError("IMPT 定时窗、同步记录或冻结保护范围不符")
        # sessions.load recomputes the actual original timing from every
        # retained selected and non-selected window (not the nominal grid).
        if state == "complete" and (
            meta.get("定时结束") != "native-stored-time"
            or events[-1].get("ending") is not True
            or any(n.metadata.get("定时结束") != "native-stored-time" for n, _ in items)
            or meta.get("定时未完成窗") or meta.get("定时异常原码")
            or not 2 <= size <= len(events)
        ):
            raise ValueError("IMPT 未达到已复算的原厂实际定时截止")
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
                raise ValueError("外接阻抗未核对本机接线、原始窗或方案")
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
                if charge_endpoint:
                    endpoint = checked.trace["series"].get("endpoint")
                    if (
                        not 2 <= size <= step["count"]
                        or not isinstance(endpoint, dict) or endpoint != meta.get("截止证据")
                        or endpoint.get("index") != size
                        or endpoint.get("reasons") not in (["charge"], ["time"], ["charge", "time"])
                        or ("time" in endpoint["reasons"]) != (size == step["count"])
                        or evidence.get("operator_stop") is True
                    ):
                        raise ValueError("i-t 未达到经原码复算的正常电量或时长截止")
            elif state == "stopped" and evidence and evidence.get("operator_stop") is True and size >= 2:
                verify_stopped(evidence)
    elif settings.get("plannedDeviceCheck") != step["frozen"]:
        raise ValueError("内阻程序与单项审核记录不符")
    elif step["type"] == "IMP" and state == "complete":
        _internal_impedance(name, data, program["internal"])
    if state == "complete":
        integrity = summary["integrity"]
        if (
            (not 2 <= size <= step["count"] if be_endpoint or timed_impedance or charge_endpoint else size != step["count"])
            or len(items) != (3 if timed_impedance else 2 if pre_points else 1)
            or summary["points"] != size+pre_points
            or summary["closed"] is not True
            or summary["exitSent"] is not True
            or integrity["storage"] != "contiguous"
            or integrity["metadata"] != "consistent"
            # Existing BE metadata records the final observed point count.
            # It is not a fixed acquisition count; normal endpoint above is
            # independently verified. Accept explicit future variable status
            # too, but never accept short/excess/unknown evidence.
            or integrity["plan"] not in (("variable",) if timed_impedance or charge_endpoint else
                ("matched", "variable") if be_endpoint else ("matched",))
            or (timed_impedance or charge_endpoint) and summary["expected"] is not None
            or any((n.metadata or {}).get("溢出点数", 0) for n, _ in items)
        ):
            raise ValueError("本段点数、退出、关闭、溢出或文件证据不符，不能运行下一项")
    return items, settings, state
