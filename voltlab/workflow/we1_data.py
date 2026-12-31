"""Shared curve and raw column definitions for live and imported WE1 data."""

import hashlib
import json
from itertools import islice

import numpy as np

from voltlab.acquisition import dummy, we1_check
from voltlab.acquisition.checks import it_endpoint, we1_cp, we1_scan
from voltlab.acquisition.current_stream import Drive, drive_axis
from voltlab.acquisition.we1_check import LOAD, RECORDED_METHODS, SCANS
from voltlab.acquisition.we1_record import verify, verify_stopped
from voltlab.data import TraceName
from voltlab.experiments import we1_plan
from voltlab.experiments.operating_plan import compile_operating_plan

from . import it_columns

LIVE = "we1-live"


def items(record, *, digest=None, label="", status="已完成", live=False, retain=True, location=None):
    """Native voltage and current only. A passive dummy has no RHE reference."""
    spec = record.spec
    trace = record.trace
    finished = status == "已完成"
    method = record.plan.method
    endpoint_profile = trace.get("configuration", {}).get("profile") if method == "BE" else None
    it_profile = trace.get("configuration", {}).get("profile") if method == "i-t" else None
    it_extended = it_endpoint.extended(it_profile)
    it_variable = it_endpoint.has_charge(it_profile)
    info = {
        "格式": "VoltLab USB",
        "来源": "CHI660E · 外接 WE1 模拟电解池",
        "方法": record.plan.method,
        "内置电阻": False,
        "外接模拟电解池": "100 Ω 串联 (1 kΩ ∥ 100 µF)，CE–RE 另有 1 kΩ",
        "网络名义值": trace.get("series", {}).get("load", LOAD),
        "电位说明": "外接无源模拟电解池的 RE–WE1 电位，不应用 RHE 换算。元件名义值不代表精度标定。",
        "采样间隔 / s": spec.interval,
        "接收状态": status,
        "有效点数": len(record.samples),
        "计划点数": len(record.samples) if finished else spec.length if method != "PSA" and endpoint_profile is None and not it_variable else None,
        "结束方式": "累计电量或最长时长截止" if it_variable else "最长时长截止" if it_extended else "实测电流比/累计电量截止" if endpoint_profile is not None else "包边界终止标记" if record.plan.method == "PSA" else "固定程序点数",
        "固件": trace.get("firmware", {}).get("version", "未读取"),
        "退出序列": "已发送" if trace.get("exit_sequence") == "sent" else "未确认",
        "端口关闭": trace.get("closed") is True,
        "输入文件": label,
        "记录版本": trace.get("schema", "未标版本的诊断记录"),
        "每点字节数": spec.size,
        "ADC 电压列版本": 1,
        "ADC 满标度 / V": spec.full_scale,
        "ADC 零点 / V": spec.adc_zero,
        "ADC 增益": spec.adc_gain,
        "累积除数": spec.divider,
        "坐标来源": "原厂float32电位扫轴，主机收到时间另列。"
        if method in ("HMV", *SCANS)
        else "采样序号乘仪器间隔，按原厂 float32 保存。主机收到时间另列。",
    }
    if method == "PSA" and trace.get("driver_revision") == we1_check.PLAN_REVISION:
        info["保护点数"] = we1_check.MAX_STRIP - 1
    if endpoint_profile is not None:
        info["保护点数"] = spec.length
        if trace.get("series", {}).get("endpoint") is not None:
            info["截止证据"] = trace["series"]["endpoint"]
    if it_extended:
        info["最长采样点数"] = spec.length
        info["最长采集时长 / s"] = it_profile["ms"] * spec.length / 1000
        info["累计电量截止 / C"] = it_profile["charge_pc"] / it_endpoint.CHARGE_SCALE if it_variable else None
        info["电量说明"] = "有符号原始电流乘采样间隔逐点按 float32 累积；截止比较累计电量绝对值，含等于阈值。"
        if trace.get("series", {}).get("endpoint") is not None:
            info["截止证据"] = trace["series"]["endpoint"]
    if method in SCANS and (n := trace["series"].get("post_stop_bytes")):
        info["收尾说明"] = (
            f"计划点收齐后，首次停止到第二次停止之间另收到 {n} 字节，保留原码，未计入曲线。"
        )
        info["结束方式"] += f"（停止后排空 {n} 字节）"
    if method in SCANS and "window_prefix_hex" in trace.get("series", {}):
        series = trace["series"]
        n = len(series["window_prefix_hex"]) // (2 * (spec.size // spec.reads))
        partial=series.get("partial_bytes",0)
        info["收尾说明"]=f"最后采样窗未满，另存 {n} 次原始读数及 {partial} 字节片段，未计入曲线。"
    if retain:
        info["WE1 原始记录"] = trace
    if digest:
        info["原始 JSON SHA-256"] = digest
    if live:
        info.update(
            采集入口=LIVE,
            连接位置=location,
            通道="溶出电位" if method == "PSA" else "采集读数",
            分时总点数=len(record.samples) + len(record.monitor),
        )
        if trace.get("error"):
            info["恢复提示"] = trace["error"]
    if trace.get("started_at"):
        info["开始时间"] = trace["started_at"]
    reverse = trace.get("reverse", trace.get("configuration", {}).get("reverse")) is True
    name = TraceName(f"{record.plan.method} · WE1" + (" · 反向" if reverse else ""))
    if "design" in trace:
        config, review = we1_plan.resolve_record(trace["design"])
        if we1_check.configuration(config) != trace.get("configuration") or review["method"] != method:
            raise ValueError("WE1 保存方案与实际采集设置不符")
        info["实验方案"] = review["inputPlan"]
        info["原始参比计划参数"] = review["rawFields"]
        if "designCoordinates" in trace:
            coordinates = trace["designCoordinates"]
            if (compile_operating_plan(coordinates["inputPlan"]) != coordinates
                    or coordinates["operationalPlan"] != review["inputPlan"]):
                raise ValueError("WE1 保存的输入标度与原始参比计划不一致")
            info["输入方案标度审核（非样品校正）"] = coordinates
        name = TraceName(f"{review['inputPlan']['name']} · {method} · WE1")
    elif live and trace.get("driver_revision") == we1_check.PLAN_REVISION:
        raise ValueError("WE1 记录缺少实验方案")
    name.technique = record.plan.method
    name.metadata = info
    p = record.samples
    name.source = {
        "接收序号": np.array([s.index for s in p], dtype=float),
        "仪器采样时间 / s": np.array([s.index * spec.interval for s in p]),
        "主机收到时间 / s": np.array([s.arrival for s in p]),
        "溢出标志": np.zeros(len(p)),
    }
    if endpoint_profile is not None:
        from voltlab.acquisition.checks.be_history import Storage, clock
        store = Storage(clock(spec.interval, automatic=record.plan.automatic))
        if record.plan.automatic:
            info["量程"] = "自动，每个积分读数首字节为实际档位码"
            name.source["量程码"] = np.array([s.raw[0] for s in p], dtype=float)
            name.source["实际灵敏度 / (A/V)"] = np.array(
                [spec.sample(s.raw, s.index, 0).sensitivity for s in p], dtype=float
            )
        metrics = [store.feed(s.value) for s in p]
        name.source["接收累积电量 / C"] = np.array([m.charge for m in metrics])
        # A zero baseline has no finite ratio. Store an explicit validity
        # mask and leave the ratio column absent rather than inventing zero.
        name.source["电流比有效"] = np.array([m.ratio is not None for m in metrics], dtype=float)
    automatic = method in ("CV", "LSV") and spec.mode == 14
    if automatic:
        info["量程"] = "自动，每次转换带档位码，窗口末次读数为图点"
        name.source["量程码"] = np.array([s.raw[-3] for s in p], dtype=float)
        name.source["实际灵敏度 / (A/V)"] = np.array([spec.sample(s.raw, s.index, 0).sensitivity for s in p], dtype=float)
    if it_extended or automatic or getattr(spec,"reads",1)>1:
        charge = 0.0
        history = []
        for s in p:
            charge = spec.sample(s.raw, s.index - 1, charge).charge
            history.append(charge)
        name.source["接收累积电量 / C"] = np.array(history, dtype=float)
    if record.plan.method == "HMV":
        packets = [spec.sample(s.raw, s.index, 0.0) for s in p]
        for j in (0, 1):
            name.source[f"调制分量 {j + 1} / A"] = np.array([s.volts[j] * s.sensitivity for s in packets])
            a = 5 * j
            name.source[f"原码字节 {a + 1}–{a + 5} / LE"] = np.array(
                [int.from_bytes(s.raw[a : a + 5], "little") for s in p], dtype=float
            )
            name.source[f"调制分量 {j + 1} ADC / V"] = np.array([s.volts[j] for s in packets])
        info["电流说明"] = "两路调制电流的有符号半差，不是直流电流或转速反馈。"
    else:
        # Each integral word fits float64 exactly. Never concatenate the
        # entire multi-read window into a single lossy integer.
        reads = getattr(spec, "reads", 1)
        width = spec.size // reads
        for a in range(0, spec.size, width):
            name.source[f"原码字节 {a + 1}–{a + width} / LE"] = np.array(
                [int.from_bytes(s.raw[a : a + width], "little") for s in p], dtype=float
            )
        if reads>1:
            info["每点原始读数"]=reads
        name.source["ADC 校正电压 / V"] = np.array([s.voltage for s in p])
    if method in ("CP", "PSA", "HMV"):
        name.source["状态字节"] = np.array([s.tag for s in p], dtype=float)
    if record.plan.method == "CP":
        if we1_cp.variable(record.plan):
            switching = we1_cp.Switching(record.plan)
            phases = tuple(switching.accept(s.tag, s.value) for s in p)
            if finished:
                switching.finish()
            info.update(
                结束方式="实测到达电位限值换向及包边界终止",
                恒流段保护点数=record.plan.voltage_count,
                电位保护范围=f"±{we1_cp.GUARD_UV / 1000:g} mV",
                计划点数=len(p) if finished else None,
            )
            if switching.hold_transitions:
                info["结束方式"] = "电位优先，按电位读数或保持状态识别换向，包边界终止"
                info["已换向段实收点数"] = switching.lengths
                info["未采到限值的保持切换段"] = switching.hold_transitions
            else:
                info["已到限段实收点数"] = switching.lengths
        else:
            phases = tuple(islice(we1_cp.phases(record.plan), len(p)))
        name.source["恒流段号"] = np.array([phase for phase, _, _ in phases])
        if record.plan.current_count:
            return _hold_items(name, record, phases, finished)
        name.source["设定电流 / mA"] = np.array([ma for _, _, ma in phases])
        info["电流列说明"] = "按原厂驱动极性映射的设定电流，氧化为正；不是独立电流实测。"
        info["电位下限 / V vs. Ref."] = record.plan.low
        info["电位上限 / V vs. Ref."] = record.plan.high
        if trace.get("configuration", {}).get("profile"):
            info["验证范围"] = "原厂完整报文/坐标内存回放及合成USB，外接实机待验"
            info["恒流段数"] = record.plan.segments
            if not record.plan.timed:
                info["阴极保护时长 / s"], info["阳极保护时长 / s"] = record.plan.times[:2]
            else:
                info["阴极时长 / s"], info["阳极时长 / s"] = record.plan.times[:2]
    elif record.plan.method in ("CPCR", "ISTEP"):
        drive = Drive.from_axis(spec, drive_axis(record.plan))
        name.source.update(drive.columns(len(p)))
        info["电位下限 / V vs. Ref."] = drive.low
        info["电位上限 / V vs. Ref."] = drive.high
        info["电流列说明"] = "按采集方案计算的设定值，氧化为正，未独立测量输出电流。"
        if record.plan.method == "CPCR":
            if record.trace.get("driver_revision", 1) == 1:
                name.source["设定电流 / mA"] *= -1
            info["斜坡起点 / mA"] = record.plan.start_ma
            info["原厂电流方向映射"] = "CPCR 驱动字段转换为氧化正约定，与 ISTEP 保持一致。"
    k = "t" if method in ("i-t", "BE") else "E" if method in ("HMV", *SCANS) else "V"
    if method in SCANS or (method == "i-t" and trace.get("driver_revision") == we1_check.PLAN_REVISION):
        x = np.fromiter(islice(dummy.coordinates(record.plan, spec), len(p)), dtype=float)
        if method == "i-t":
            info["坐标来源"] = "仪器间隔按原厂 float32 逐点累加。主机收到时间另列。"
        elif isinstance(record.plan, we1_scan.Scan):
            plan = record.plan
            name.source["扫描段号"] = np.array([plan.segment(i) for i in range(len(p))], dtype=float)
            info.update(
                {
                    "扫描起点 / V vs. Ref.": plan.mv / 1000,
                    "扫描低限 / V vs. Ref.": plan.low_mv / 1000,
                    "扫描高限 / V vs. Ref.": plan.high_mv / 1000,
                    "扫描段数": plan.segments,
                    "扫速 / (mV/s)": plan.rate,
                    "电位步长 / V": plan.step_mv / 1000,
                    "验证范围": "无源 WE1 台架，原始设定和实收字节另存",
                }
            )
        else:
            name.source["扫描段号"] = (
                np.where(np.arange(len(p)) < record.plan.width, 1.0, 2.0)
                if method == "CV"
                else np.ones(len(p))
            )
    else:
        x = np.array([record.plan.native.coordinate(s.index) if method == "HMV" else s.time for s in p])
    y = np.array([s.value for s in p])
    if "time_axis" in trace:
        if not it_extended or trace["time_axis"] != it_columns.CLOCK or trace.get("driver_revision") != we1_check.PLAN_REVISION:
            raise ValueError("i-t 时间轴与采样程序不符")
        x = it_columns.clocks(name, it_profile["ms"], x, y)
    audit = trace.get("designCoordinates")
    if audit and audit.get("displayCurrentBasis") == "density":
        # Geometry is a design input. Keep measured V/A and all raw words
        # untouched. Label derived dummy quantities explicitly as previews.
        area = float(audit["inputPlan"]["area"])
        info["方案面积 / cm²"] = area
        info["方案标度说明"] = "按输入方案折算，仅用于模拟池演练"
        if k == "V":
            name.source["方案设定电流密度 / (mA/cm²)"] = name.source["设定电流 / mA"] / area
        else:
            name.source["方案折算电流密度 / (mA/cm²)"] = y * 1000 / area
        if audit.get("sourcePotentialBasis") == "rhe" and k in ("E", "V"):
            name.source["方案折算电位 / V vs. RHE"] = (x if k == "E" else y) + audit["referenceOffsetV"]
    result = [(name, (k, x, y, None))]
    if endpoint_profile and "pre_ms" in endpoint_profile:
        result.append(_background(record,endpoint_profile,name,x))
    elif record.monitor or (live and method == "PSA"):
        monitor = TraceName("PSA · WE1 · 沉积监测")
        monitor.technique = "PSA"
        monitor.metadata = dict(
            info,
            通道="沉积监测电流",
            有效点数=len(record.monitor),
            计划点数=len(record.monitor) if finished else None,
            坐标来源="实际沉积监测时刻，不与溶出段共用采样时钟。",
        )
        if trace.get("driver_revision") == we1_check.PLAN_REVISION:
            # Only stripping uses the requested sampling clock.
            monitor.metadata.pop("采样间隔 / s", None)
            monitor.metadata["保护点数"] = int(record.plan.duration * 1000)
        monitor.source = {
            "原码字节 1–4 / LE": np.array(
                [int.from_bytes(s.raw, "little") for s in record.monitor], dtype=float
            ),
            "原厂监测电量 / C": np.array([s.native_charge for s in record.monitor]),
        }
        result.append(
            (
                monitor,
                (
                    "t",
                    np.array([s.time for s in record.monitor]),
                    np.array([s.value for s in record.monitor]),
                    None,
                ),
            )
        )
    return result


def pre_stopped(trace):
    series = trace.get("series", {})
    return (
        trace.get("method") == "BE"
        and trace.get("operator_stop") is True
        and trace.get("closed") is True
        and trace.get("exit_sequence") == "sent"
        and series.get("pre_stop_before_main") is True
        and series.get("readings") == []
        and sum(step.get("slot") == 27 for step in trace.get("steps", [])) == 1
    )


def _background(record, profile, main, x):
    """Preserve both measured time bases. Corrected charge never controls cutoff."""
    from voltlab.acquisition.checks import be_endpoint, be_history

    p = record.monitor
    n = be_endpoint.pre_points(profile)
    timing = be_history.PRE
    main.metadata.update(通道="正式电解电流", 电解阶段="正式电解", 预电解点数=n)
    if pre_stopped(record.trace):
        main.metadata["阶段结果"]="预电解已停止｜正式电解未启动"
    pre = TraceName(str(main) + " · 预电解")
    pre.technique = "BE"
    width = timing.width + int(record.plan.automatic)
    pre.metadata = dict(
        main.metadata,
        通道="预电解电流",
        电解阶段="预电解",
        有效点数=len(p),
        计划点数=n,
        每点字节数=width,
        累积除数=timing.divider,
        结束方式="首次累计采样时间大于预电解时长",
    )
    pre.metadata.update({"采样间隔 / s": timing.interval, "预电解电位 / V": profile["pre_mv"] / 1000})
    for k in ("截止证据", "保护点数"):
        pre.metadata.pop(k, None)
    times = np.array([s.time for s in p])
    currents = np.array([s.value for s in p])
    store = be_history.Storage(timing, capacity=4000)
    pre.source = {
        "接收序号": np.array([s.index for s in p], dtype=float),
        "仪器采样时间 / s": times,
        "主机收到时间 / s": np.array([s.arrival for s in p]),
        "ADC 校正电压 / V": np.array([s.voltage for s in p]),
        f"原码字节 1–{width} / LE": np.array([int.from_bytes(s.raw, "little") for s in p], dtype=float),
        "接收累积电量 / C": np.array([store.feed(s.value).charge for s in p]),
    }
    if record.plan.automatic:
        from voltlab.acquisition.decoders.adc import range_value

        pre.source["量程码"] = np.array([s.raw[0] for s in p], dtype=float)
        pre.source["实际灵敏度 / (A/V)"] = np.array([range_value(s.raw[0]) for s in p])
    # Allocate the column before the empty live recorder is opened. Never
    # provide a corrected point until all background conversions exist.
    for title, data in ((main, record.samples), (pre, p)):
        title.metadata["每组读数"] = 1
        title.source["首组电流和 / A"] = np.full(len(data), data[0].value if data else 0.0)
    for key in ("残余电流 / A", "背景取点数", "扣除电量 / C", "净电量 / C"):
        main.source[key] = np.empty(0)
    if len(p) == n:
        residual, used = be_history.residual(currents.tolist(), timing.interval)
        main.metadata.update(
            {
                "预电解背景电流 / A": residual,
                "背景平均点数": used,
                "扣除依据": "原始电量减去预电解末段平均电流乘以正式电解时间。截止仍按原始读数。",
            }
        )
        main.source["残余电流 / A"] = np.full(len(x), residual)
        main.source["背景取点数"] = np.full(len(x), used, dtype=float)
        main.source["扣除电量 / C"] = residual * x
        main.source["净电量 / C"] = main.source["接收累积电量 / C"] - residual * x
    elif len(x):
        raise ValueError("预电解不完整，不能发布正式电解数据")
    return pre, ("t", times, currents, None)


def _hold_items(template, record, phases, finished):
    """Keep V and A separate. The raw receive index spans both channels."""
    plan = record.plan
    source = template.source
    audit = record.trace.get("designCoordinates")
    area = float(audit["inputPlan"]["area"]) if audit and audit.get("displayCurrentBasis") == "density" else None
    results = []
    for held, kind, label, limit in (
        (False, "V", "恒流段电位", plan.voltage_count),
        (True, "t", "保持段电流", plan.current_count),
    ):
        indices = [i for i, s in enumerate(record.samples) if (s.tag >= 2) == held]
        selected = [record.samples[i] for i in indices]
        name = TraceName(f"{template} · {label}")
        name.technique = "CP"
        name.metadata = dict(template.metadata, 通道=label, 有效点数=len(selected),
            计划点数=len(selected) if finished else limit if plan.timed or held else None, 恒流段数=plan.segments,
            坐标来源="各通道独立采样时钟，接收序号和仪器采样时间跨通道连续")
        name.source = {key: values[indices] for key, values in source.items()}
        y = np.array([s.value for s in selected], dtype=float)
        if held:
            name.source["保持设定电位 / V vs. Ref."] = np.array(
                [plan.low if s.tag == 3 else plan.high for s in selected])
            name.source["量程码"] = np.array([plan.codes[3 - s.tag] for s in selected])
            if area:
                name.source["方案折算电流密度 / (mA/cm²)"] = y * 1000 / area
        else:
            ma = np.array([phases[i][2] for i in indices], dtype=float)
            name.source["设定电流 / mA"] = ma
            if area:
                name.source["方案设定电流密度 / (mA/cm²)"] = ma / area
        x = np.arange(1, len(selected) + 1) * record.spec.interval
        results.append((name, (kind, x.astype(np.float32).astype(float), y, None)))
    return results


def digest(trace):
    raw = json.dumps(trace, ensure_ascii=True, allow_nan=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("ascii")).hexdigest()


def independent(context, rows, source):
    """Only the two independent WE1 clocks may be restored this way."""
    if not isinstance(context, dict) or context.get("origin") != LIVE:
        if source == "instrument" and any(
            len(row) > 6
            and isinstance(row[6], dict)
            and (row[6].get("采集入口") == LIVE or "WE1 原始记录" in row[6] and "连接位置" in row[6])
            for row in rows
        ):
            raise ValueError("WE1 实时记录缺少采集来源")
        return False
    method = context.get("method")
    kinds = (
        ["V", "t"]
        if method == "PSA" or (method == "CP" and len(rows) == 2 and
            all(len(row) > 6 and isinstance(row[6], dict) and row[6].get("通道") == label
                for row, label in zip(rows, ("恒流段电位", "保持段电流"), strict=True)))
        else ["E" if method in ("HMV", *SCANS) else "t" if method in ("i-t", "BE") else "V"]
    )
    if (
        method == "BE"
        and len(rows) == 2
        and all(
            len(row) > 6 and isinstance(row[6], dict) and row[6].get("通道") == label
            for row, label in zip(rows, ("正式电解电流", "预电解电流"), strict=True)
        )
    ):
        kinds = ["t", "t"]
    if (
        source != "instrument"
        or method not in RECORDED_METHODS
        or len(rows) != len(kinds)
        or type(context.get("channel")) is not int
        or not 0 <= context["channel"] < len(rows)
        or type(context.get("followPhase")) is not bool
        or (context["followPhase"] and len(rows) != 2)
        or any(
            row[2] != kind
            or row[5] != method
            or not isinstance(row[6], dict)
            or row[6].get("采集入口") != LIVE
            or row[6].get("格式") != "VoltLab USB"
            or "外接模拟电解池" not in row[6]
            or row[6].get("内置电阻") is not False
            for row, kind in zip(rows, kinds, strict=True)
        )
    ):
        raise ValueError("WE1 实时记录的通道或采集条件不符")
    return True


def check_complete(result, *, stopped=False):
    meta = result[0][0].metadata
    trace = it_columns.restore_trace(result[0][0], result[0][1][2])
    hashed = digest(trace)
    restored = trace is not meta.get("WE1 原始记录")
    record = verify_stopped(trace) if stopped else verify(trace)
    location = meta.get("连接位置")
    if location not in ("本机 USB", "实验电脑 USB"):
        raise ValueError("WE1 连接位置缺失或异常")
    original = items(
        record, digest=hashed, live=True, location=location, status="已停止" if stopped else "已完成"
    )
    for (n, (kind, x, y, _)), (a, (k, ax, ay, _)) in zip(result, original, strict=True):
        if stopped:
            a.metadata["已记录点数"] = len(ax)
        stored = n.metadata
        # Before grouped scans (562e4b4) revision 8 used a different
        # human-readable status. Match only that literal and those profiles
        # in the comparison copy; never rewrite archived evidence.
        if (
            isinstance(record.plan, we1_scan.Scan)
            and trace.get("driver_revision") == 8
            and trace["configuration"]["profile"].keys() in (
                we1_scan.PROFILE_KEYS,
                we1_scan.PROFILE_KEYS | {"range_code"},
            )
            and stored.get("验证范围") == "原厂完整报文/坐标内存回放及合成USB，外接实机待验"
        ):
            stored = {**stored, "验证范围": a.metadata["验证范围"]}
        if restored and len(result) == 1:
            stored = {**stored, "WE1 原始记录": trace}
        if (
            stored != a.metadata
            or stored.get("原始 JSON SHA-256") != hashed
            or (stored.get("WE1 原始记录") is not trace and digest(stored.get("WE1 原始记录")) != hashed)
            or str(n) != str(a)
            or n.technique != a.technique
            or kind != k
            or not np.array_equal(x, ax)
            or not np.array_equal(y, ay)
            or n.source.keys() != a.source.keys()
            or any(not np.array_equal(n.source[key], a.source[key]) for key in a.source)
        ):
            raise ValueError("WE1 保存数据与独立原码复算不符")
    if restored:
        result[0][0].metadata = stored


def selected(counts, context):
    # The monitor is channel 1. Once two strip reads exist, the main trace
    # (channel 0) is the current stage. No point mixes the clocks.
    present = [i for i, c in enumerate(counts) if c >= 2]
    requested = context["channel"]
    if present and (context["followPhase"] or requested not in present):
        return present[0], present
    return requested, present
