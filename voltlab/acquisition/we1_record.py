"""Recompute external WE1 evidence without opening a port or trusting completion labels."""

import json
import re
from dataclasses import asdict, dataclass
from math import isfinite

from . import dummy, ocpt_run, trailer, we1_check
from .calibration import checked_record
from .checks import (
    be_endpoint,
    current_ramp,
    dac,
    electrolysis,
    hmv_resistor,
    it_endpoint,
    stripping,
    we1_cp,
    we1_current,
    we1_range,
)
from .decoders.adc import single


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _number(value):
    return type(value) in (int, float) and isfinite(value)


def _same(left, right):
    # JSON roundtrips normalize tuples but must not equate true with 1.
    return json.dumps(left, sort_keys=True, allow_nan=False) == json.dumps(
        right, sort_keys=True, allow_nan=False
    )


@dataclass(frozen=True)
class Sample:
    index: int
    time: float
    arrival: float
    value: float
    voltage: float
    raw: bytes
    tag: int | None


@dataclass(frozen=True)
class Monitor:
    time: float
    value: float
    native_charge: float
    raw: bytes


@dataclass(frozen=True)
class Verified:
    trace: dict
    plan: object
    spec: object
    samples: tuple[Sample, ...]
    monitor: tuple[Monitor, ...]

    def summary(self):
        values = self.samples
        if self.plan.method == "CP" and self.plan.current_count:
            values = [s for s in self.samples if s.tag in (0, 1)]
        return dict(
            method=self.plan.method,
            reverse=self.trace["reverse"],
            points=len(self.samples),
            expected_points=None if we1_cp.variable(self.plan) or self.plan.method == "PSA" or (self.plan.method == "BE" and self.trace.get("configuration", {}).get("profile")) or (self.plan.method == "i-t" and it_endpoint.has_charge(self.trace.get("configuration", {}).get("profile"))) else self.spec.length,
            monitor_points=len(self.monitor),
            minimum=min(p.value for p in values),
            maximum=max(p.value for p in values),
            unit="A" if self.plan.method in (*we1_check.ADC_METHODS, "BE", "HMV") else "V",
            legacy="schema" not in self.trace,
            closed=True,
            exit_sent=True,
        )


def physical(method, reverse, segments, ratio, calibration, *, driver_revision=None, profile=None):
    _require(_number(ratio) and 0.98 <= ratio <= 1.02, "参考系数无效")
    calibration = checked_record(calibration)
    plan = we1_check.program(method, reverse=reverse, ratio=ratio, cp_segments=segments, profile=profile)
    if method == "CPCR" and driver_revision == 1:
        # Preserve the first revision's cathodic-positive drive fields.
        plan = current_ramp.ramp(
            0, (-1 if reverse else 1) * 0.01, 0.005, 20000, low=-we1_check.LIMIT_V, high=we1_check.LIMIT_V
        )
    coeff = dict(
        next(
            r for r in calibration["rows"] if r["channel"] == 1 and r["span"] == getattr(plan, "span", 10)
        ),
        hold_gain=dac.scale(ratio),
    )
    return plan, coeff, plan.channel(coeff)


def _sample(spec, row, index, prior, plan):
    tag_on_wire = spec.method in ("CP", "PSA")
    keys = {"raw_hex", "index", "elapsed_s", "value"} | ({"tag"} if tag_on_wire else set())
    _require(type(row) is dict and row.keys() == keys, "采样记录列与方法不符")
    data, arrival = row["raw_hex"], row["elapsed_s"]
    _require(type(data) is str and re.fullmatch(f"[0-9a-f]{{{2 * spec.size}}}", data), "采样原码长度异常")
    raw = bytes.fromhex(data)
    _require(type(row["index"]) is int and row["index"] == index, "采样序号不连续")
    latest = 9 if spec.method == "HMV" else 5
    if spec.method in ("i-t", "BE", *we1_current.METHODS) or we1_range.active(plan):
        latest = it_endpoint.receive_budget(spec.interval, spec.length) + 1
    _require(
        _number(arrival) and 0 <= arrival < latest and arrival > prior,
        "主机接收时间不连续",
    )
    value = we1_check._guard(spec, raw, index, plan=plan)
    _require(_number(row["value"]) and row["value"] == value, f"第 {index} 点数值与原码不符")
    packet = we1_check.cp_channel(spec, plan, raw).sample(raw, index, 0.0)
    voltage = packet.volts if spec.method in we1_check.ADC_METHODS else packet.volts[0]
    tag = raw[0] if tag_on_wire else raw[-1] if spec.method == "HMV" else None
    if tag_on_wire:
        _require(type(row["tag"]) is int and row["tag"] == tag, "状态字节与原码不符")
    return Sample(index, single(index * spec.interval), arrival, value, voltage, raw, tag)


def _monitor(monitor, row):
    _require(
        type(row) is dict and row.keys() == {"raw_hex", "elapsed_ms", "current_A", "native_charge_C"},
        "沉积记录列与方法不符",
    )
    data = row["raw_hex"]
    _require(type(data) is str and re.fullmatch("[0-9a-f]{8}", data), "沉积原码长度异常")
    raw = bytes.fromhex(data)
    point = monitor.append(row["elapsed_ms"], raw)
    _require(abs(point.current) <= we1_check.LIMIT_A, "沉积电流越限")
    _require(
        _number(row["current_A"])
        and _number(row["native_charge_C"])
        and row["current_A"] == point.current
        and row["native_charge_C"] == point.native_charge,
        "沉积阶段数值与原码不符",
    )
    return Monitor(point.elapsed_ms / 1000, point.current, point.native_charge, raw)


class LiveEvidence:
    """Decode before display, and compare live data against the final wire evidence."""

    def __init__(self, config, firmware, ratio, calibration, observed):
        self.config = we1_check.selection(**config)
        self.firmware, self.ratio, self.calibration = firmware, ratio, calibration
        _require(
            type(firmware) is dict
            and (firmware.get("version"), firmware.get("revision")) == ("22.02", "2022-10-11"),
            "固件不属于已验证的 WE1 台架",
        )
        method = config["method"]
        self.plan, coeff, self.spec = physical(
            method,
            config["reverse"],
            config["cp_segments"],
            ratio,
            calibration,
            profile=config.get("profile"),
        )
        _require(_same(observed, asdict(self.spec)), "采样设置与固定程序或标定不符")
        self.points, self.monitored = [], []
        self.decoder = stripping.DepositionMonitor(self.plan, coeff) if method == "PSA" else None
        self.switching = we1_cp.Switching(self.plan) if we1_cp.variable(self.plan) else None
        self.tags = we1_check.cp_tags(self.plan) if method == "CP" and not self.switching else None
        self.pre = None
        profile = config.get("profile") or {}
        if method == "BE" and "pre_ms" in profile:
            self.pre = electrolysis.preparation(self.plan, profile["pre_mv"], profile["pre_ms"], ratio)
            self.pre_spec = self.pre.channel(coeff)
        self.endpoint = be_endpoint.Endpoint(config["profile"]) if method == "BE" and "profile" in config else None
        self.it_stop = it_endpoint.Endpoint(config["profile"]) if method == "i-t" and it_endpoint.extended(config.get("profile")) else None
        self.limits = (
            (self.spec.length,)
            if self.decoder is None
            else (
                we1_check.MAX_STRIP - 1,
                int(self.plan.duration * 1000),
            )
        )

        if self.pre:
            self.limits = (self.spec.length,self.pre.count)

    def accept(self, channel, row):
        if channel == "point":
            _require(not self.pre or len(self.monitored)==self.pre.count,"预电解未收齐")
            index = len(self.points) + 1
            _require(index <= self.limits[0], "实收点数超过固定程序上限")
            sample = _sample(self.spec, row, index, self.points[-1].arrival if self.points else -1, self.plan)
            if self.switching:
                self.switching.accept(sample.tag, sample.value)
            _require(self.tags is None or sample.tag == self.tags[index - 1], "CP 各段极性状态不符")
            if self.endpoint is not None:
                self.endpoint.feed(sample.value)
            if self.it_stop is not None:
                prior = self.it_stop.charge
                if self.it_stop.feed(sample.value) != self.spec.sample(sample.raw, index - 1, prior).charge:
                    raise ValueError("i-t 实时累计电量与原始字节不符")
            self.points.append(sample)
        elif channel == "monitor" and self.pre and not self.points:
            index = len(self.monitored) + 1
            _require(index <= self.pre.count, "预电解点数超过计划")
            prior = self.monitored[-1].arrival if self.monitored else -1
            self.monitored.append(_sample(self.pre_spec, row, index, prior, self.pre))
        elif channel == "monitor" and self.decoder is not None and not self.points:
            self.monitored.append(_monitor(self.decoder, row))
        else:
            raise ValueError("采样阶段与固定程序不符")

    def verify(self, trace, *, stopped=False):
        record = verify_stopped(trace) if stopped else verify(trace)
        cfg = we1_check.configuration(self.config)
        _require(
            _same(trace["configuration"], cfg)
            and _same(trace["firmware"], self.firmware)
            and _same(trace["calibration"], self.calibration)
            and _same(trace["ratio"], self.ratio)
            and record.spec == self.spec
            and record.samples == tuple(self.points)
            and record.monitor == tuple(self.monitored),
            "实时数据、采样设置与最终原始记录不符",
        )
        return record


def verify(trace):
    """Reject malformed, early-ended, altered and unrecovered records.

    Legacy JSON may be checked numerically, but retains its legacy designation.
    Program, ADC coefficients and CP polarity order are rebuilt independently
    of the copied spec, received count and state strings.
    """
    return _checked(trace, stopped=False)


def verify_stopped(trace):
    """Require a real prefix, an explicit operator stop and the entire release sequence."""
    return _checked(trace, stopped=True)


def _checked(trace, *, stopped):
    try:
        return _verify(json.loads(json.dumps(trace, allow_nan=False)), stopped=stopped)
    except (
        TypeError,
        KeyError,
        IndexError,
        OverflowError,
        AttributeError,
        StopIteration,
        RecursionError,
    ) as exc:
        raise ValueError("WE1 记录缺项或结构无效") from exc


def _undelivered_window(series, plan, spec, received, stop, receipt):
    # One incomplete software average is admissible only on operator
    # cancellation. No extra byte after the first ESC is admissible here.
    width = spec.size // spec.reads
    prefix = series["window_prefix_hex"]
    partial = receipt.interrupted
    _require(
        type(prefix) is str
        and len(prefix) < 2 * spec.size
        and len(prefix) % (2 * width) == 0
        and re.fullmatch("[0-9a-f]*", prefix)
        and not series.get("pending_tag_hex")
        and len(partial) < width
        and series.get("partial_hex") == partial.hex()
        and series.get("partial_bytes") == len(partial)
        and series.get("expected_bytes") == width
        and not receipt.excess
        and stop.get("before_esc") == 0
        and stop.get("after_esc") == [0, len(trailer.MARKER)]
        and 400 <= stop.get("quiet_ms", 0) <= 3500
        and stop.get("replies") in (["55", "aa"], ["e0e0e0e0e055", "aa"]),
        "扫描采样窗片段或提前停止证据不一致",
    )
    block = bytes.fromhex(prefix)
    word = we1_check._subchannel(spec)
    for start in range(0, len(block), word.size):
        index = received + (start + word.size) / spec.size
        we1_check._guard(word, block[start : start + word.size], index, plan=plan)


def _undelivered_cp(series, plan, spec, received, extra, switching=None):
    # An ESC may land between the tag and payload. This evidence is never
    # appended to the accepted points and has no host arrival timestamp.
    tag = series.get("pending_tag_hex", "")
    prefix = series.get("partial_hex", "")
    if not tag and not prefix and not extra:
        return
    _require(plan.method == "CP" and received < spec.length, "停止边界有无法解释的额外字节")
    if switching is None:
        _require(tag == f"{we1_check.cp_tags(plan)[received]:02x}", "停止时 CP 未交付点极性不符")
    else:
        _require(type(tag) is str and re.fullmatch("0[0-3]", tag), "停止时 CP 状态无效")
    _require(type(prefix) is str and re.fullmatch("[0-9a-f]*", prefix), "CP 片段编码不符")
    raw = bytes.fromhex(tag + prefix) + extra
    _require(extra and len(raw) == spec.size, "CP 停止片段与尾部无法对应一个完整读数")
    value = we1_check._guard(spec, raw, received + 1, plan=plan)
    if switching:
        switching.accept(raw[0], value)


def _verify(trace, *, stopped):
    _require(type(trace) is dict, "WE1 记录必须是对象")
    method, reverse = trace["method"], trace["reverse"]
    _require(method in we1_check.RECORDED_METHODS and type(reverse) is bool, "WE1 方法或方向无效")
    planned = trace.get("driver_revision") == we1_check.PLAN_REVISION
    _require(not planned or "schema" in trace, "WE1 计划缺少版本")
    be_planned = method == "BE" and planned
    phase_planned = planned and method in ("HMV", "PSA")
    config_profile = trace.get("configuration", {}).get("profile")
    it_extended = method == "i-t" and planned and it_endpoint.extended(config_profile)
    it_variable = it_extended and it_endpoint.has_charge(config_profile)
    _require(method not in we1_check.SCANS or planned, "外接扫描需要 WE1 计划记录")
    _require("error" not in trace, "记录包含采集错误")
    _require(trace.get("opened") is True and trace.get("closed") is True, "端口打开和关闭未确认")
    _require(trace.get("exit_sequence") == "sent", "退出序列未确认")
    fw = trace["firmware"]
    _require(
        (fw.get("version"), fw.get("revision")) == ("22.02", "2022-10-11"),
        "固件不属于已验证的 WE1 台架",
    )
    series = trace["series"]
    _require(series.get("external") is True and series.get("internal") is False, "外接负载标记不符")
    _require(_same(series["load"], we1_check.LOAD), "WE1 网络参数不符")
    if stopped:
        _require(
            (
                method in (*we1_check.ADC_METHODS, "CP")
                or planned and method in we1_current.METHODS
                or be_planned or phase_planned
            )
            and "schema" in trace
            and trace.get("operator_stop") is True
            and series.get("state") == "interrupted"
            and "terminal_hex" not in series,
            "缺少有效的操作员提前停止记录",
        )
    else:
        _require(series.get("state") == "complete" and not trace.get("operator_stop"), "采集未完整结束")
        _require(
            not series.get("partial_hex") and not series.get("pending_tag_hex"), "留有不完整采样字节"
        )
    steps = trace["steps"]
    _require(bool(steps) and all(s.get("complete") is True for s in steps), "有未确认的命令交换")
    stop = trace["stop"]
    tail = bytes.fromhex(stop.get("tail_hex", ""))
    _require(stop.get("trailing_bytes") == len(tail), "停止尾部字节数不符")
    if stopped or be_planned or it_extended:
        receipt = trailer.inspect(stop)
        _require(
            stop.get("format") == 1
            and receipt.marker == len(trailer.MARKER)
            and (
                not receipt.interrupted
                or stopped
                and method in we1_check.SCANS
                and "window_prefix_hex" in series
            )
            and not receipt.missing,
            "提前停止未确认完整结束标记",
        )
        if phase_planned:
            _require(
                not series.get("pending_tag_hex")
                and not series.get("partial_hex")
                and stop.get("replies") in (["55", "aa"], ["e0e0e0e0e055", "aa"])
                and 400 <= stop.get("quiet_ms", 0) <= 3500,
                "HMV/PSA 只接受完整帧边界的人工停止及明确退出回显",
            )
        if be_planned or it_extended or phase_planned:
            _require(receipt.excess == 0, "截止后仍有未归属字节")
        tail = tail[receipt.excess :]
    elif planned and method in we1_check.SCANS and stop.get("excess_bytes"):
        receipt = trailer.inspect(stop)
        tail = tail[receipt.excess:]
    else:
        _require(stop.get("excess_bytes") == 0, "停止后存在额外字节")
    _require(type(stop.get("sent")) is int, "停止状态未记录")
    _require(
        stop["sent"] == (2 if stopped or method in (*we1_check.ADC_METHODS, "CPCR", "BE") else 0),
        "停止方式与方法不符",
    )
    _require(tail in ((b"", ocpt_run.MARKER) if stop["sent"] else (b"",)), "停止尾部包含采样或异常数据")
    if tail:
        _require(stop.get("marker_bytes") == len(tail), "停止标记长度不符")
        replies = stop.get("replies", [])
        _require(
            len(replies) >= 2 and replies[-2].endswith("55") and replies[-1] == "aa",
            "停止后重新握手未确认",
        )
    raw_spec = series["spec"]
    segments = raw_spec["length"] // 25 if method == "CP" else 2
    profile = None
    if "schema" in trace:
        _require(trace["schema"] == we1_check.TRACE_SCHEMA, "未知 WE1 记录版本")
        _require(
            type(trace["driver_revision"]) is int
            and trace["driver_revision"] in (1, 2, 4, 5, 6, 7, we1_check.PLAN_REVISION),
            "未知 WE1 驱动版本",
        )
        config = trace["configuration"]
        segments = config["cp_segments"]
        expected_config = dict(method=method, reverse=reverse, cp_segments=segments)
        if planned:
            profile = config["profile"]
            _require(type(profile) is dict, "WE1 采样计划无效")
            expected_config["profile"] = profile
        _require(_same(config, expected_config), "配置与记录不一致")
        _require(series.get("baseline_slots") == [1, 93, 94, 95, 92, 91], "公共开关初始化不完整")
    plan, coeff, spec = physical(
        method,
        reverse,
        segments,
        trace["ratio"],
        trace["calibration"],
        driver_revision=trace.get("driver_revision", 1),
        profile=profile,
    )
    _require(_same(raw_spec, asdict(spec)), "采样设置与固定程序或标定不符")
    if "window_prefix_hex" in series:
        _require(stopped and method in we1_check.SCANS and spec.reads > 1, "无效的扫描采样窗片段")
    rows = series["readings"]
    if (
        not stopped and method == "PSA" and (planned or trace.get("driver_revision") == 7)
        and type(rows) is list
    ):
        _require(len(rows) < we1_check.MAX_STRIP, "PSA 结束标记也占一个读包预算；无法确认完整记录")
    if we1_range.active(plan):
        _require(_same(series.get("load_limits"), we1_range.limits(plan)), "WE1 负载保护与量程不符")
    else:
        _require("load_limits" not in series, "旧量程记录带有额外保护参数")
    if method in we1_check.SCANS and (stop.get("excess_bytes") or "post_stop_bytes" in series):
        _require(not stopped and planned and we1_check.we1_scan.post_stop_fragment(trace,plan,spec)
                 and series.get("post_stop_bytes")==stop.get("excess_bytes"),"无法核对外接扫描停止后的排空片段")
    row_limit = spec.length if it_extended or be_planned or we1_range.active(plan) or method in we1_current.METHODS else we1_check.MAX_STRIP
    _require(type(rows) is list and 2 <= len(rows) <= row_limit, "有效采样点数不符")
    _require(type(series["received"]) is int and len(rows) == series["received"], "点数与原码记录不符")
    switching = we1_cp.Switching(plan) if we1_cp.variable(plan) else None
    if switching:
        _require(planned and series.get("cp_guard_uv") == we1_cp.GUARD_UV, "CP 电位保护证据不符")
    elif method == "CP":
        _require(
            "cp_guard_uv" not in series
            and "cp_segment_points" not in series
            and "cp_hold_transitions" not in series,
            "定时 CP 不应带电位切换证据",
        )
    expected = None if method == "PSA" or be_planned or it_variable or switching else spec.length
    if be_planned or it_extended or switching:
        _require(series.get("endpoint_limit") == spec.length and len(rows) <= spec.length, "截止保护或最长点数不符")
    _require(series.get("expected_points") == expected, "计划点数记录不符")
    if stopped:
        _require(
            len(rows) < (we1_check.MAX_STRIP if method == "PSA" else spec.length),
            "操作员提前停止应只保留已收前缀",
        )
        if "window_prefix_hex" in series:
            _undelivered_window(series, plan, spec, len(rows), stop, receipt)
        elif not switching:
            _undelivered_cp(series, plan, spec, len(rows), receipt.tail[: receipt.excess])
    else:
        _require(expected is None or len(rows) == expected, "实收点数不足或超过完整计划段数")
    request = plan.request(coeff) if method in ("CP", "CPCR", "PSA") else plan.request
    if method == "CP":
        _require(series.get("factory_request_hex") == request.hex(), "CP 原厂请求证据不符")
        request = we1_check.we1_cp.wire_request(plan, request)
        if plan.current_count:
            _require(series.get("cp_hold_fields") == {"high": 13, "low": 14}, "CP 保持时长字段不符")
        _require(series.get("cp_segment_field") == 15, "CP 段数字段修正未确认")
        if not switching:
            _require([r["tag"] for r in rows] == we1_check.cp_tags(plan)[: len(rows)], "CP 各段极性状态不符")
    _require(series["request_hex"] == request.hex(), "采集请求与程序不符")
    pre = None
    if be_planned and "pre_ms" in profile:
        pre = electrolysis.preparation(plan, profile["pre_mv"], profile["pre_ms"], trace["ratio"])
    else:
        _require("preparation" not in series, "未计划的预电解")
    if "schema" in trace:
        setup = plan.setup(coeff, 1) if method == "PSA" else plan.setup
        if pre:
            setup=(*pre.setup,(pre.request,0),*pre.finish)
        slots = [int.from_bytes(p[:2], "little") for p, _ in setup]
        if method in we1_check.ADC_METHODS:
            slots.insert(17, 2)
        elif method == "HMV":
            slots.insert(18, 2)
        elif method == "PSA":
            slots.insert(16, 2)
            pos = slots.index(7)
            slots[pos : pos + 1] = [7] * len(series["monitor"])
        expected_slots = (
            [112, 112, 112, 63, 1, 93, 94, 95, 92, 91]
            + slots
            + [int.from_bytes(request[:2], "little")]
            + [int.from_bytes(p[:2], "little") for p, _ in plan.finish]
        )
        _require([s["slot"] for s in steps] == expected_slots, "完整命令序列与固定程序不符")
    if method in ("CP", "PSA") and not stopped:
        _require(series.get("terminal_hex") == "63", "缺少包边界结束标记")
    if method == "HMV":
        _require(
            trace.get("driver_revision") in (4, 5, 6, 7, we1_check.PLAN_REVISION)
            and "schema" in trace
            and series.get("rde_disconnected") is True,
            "HMV 缺少 RDE 空置确认",
        )
        _require(_same(series["rde"], hmv_resistor.verification(plan)), "HMV 转速或电位设置不符")
        we1_check.check_zero_table(trace["wave"])
        _require(
            trace["connection_check"] == series["startup_check"]
            and abs(series["startup_check"]["potential_V"]) <= we1_check.LIMIT_V,
            "HMV 启动检查不符",
        )
    if "startup_raw_hex" in series:
        check = dummy.preflight(bytes.fromhex(series["startup_raw_hex"]), coeff, getattr(plan, "mv", 0))
        _require(_same(check, series["startup_check"]) and check["passed"], "启动电位检查复算不符")
        if planned:
            _require(we1_range.startup_ok(plan, check["potential_V"], we1_check.LIMIT_V), "WE1 启动电位越界")
    else:
        _require(method not in (*we1_check.ADC_METHODS, "BE", "HMV"), "缺少启动电位检查")
    points = []
    prior = -1
    for index, row in enumerate(rows, 1):
        point = _sample(spec, row, index, prior, plan)
        prior = point.arrival
        if switching:
            switching.accept(point.tag, point.value)
        points.append(point)
    if switching:
        _require(
            _same(series.get("cp_hold_transitions", []), switching.hold_transitions),
            "CP 保持状态换段依据与实收帧不符",
        )
        if stopped:
            _require(
                "cp_segment_points" not in series and "terminal_hex" not in series,
                "提前停止记录不能含 CP 完成标记",
            )
            _undelivered_cp(series, plan, spec, len(rows), receipt.tail[: receipt.excess], switching)
        else:
            _require(_same(series.get("cp_segment_points"), switching.finish()), "CP 实际换向点数不符")
    if be_planned:
        endpoint = be_endpoint.Endpoint(profile)
        for point in points:
            endpoint.feed(point.value)
        if stopped:
            _require(endpoint.result is None and "endpoint" not in series, "BE 操作员停止不能冒充截止")
        else:
            _require(endpoint.result is not None and endpoint.result["index"] == len(points)
                     and _same(series.get("endpoint"), endpoint.result), "BE 未达到实测截止或截止证据不符")
    if it_extended:
        endpoint = it_endpoint.Endpoint(profile)
        for point in points:
            prior_charge = endpoint.charge
            current_q = spec.sample(point.raw, point.index - 1, prior_charge).charge
            _require(endpoint.feed(point.value) == current_q, "i-t 累计电量与原码不符")
        if stopped:
            _require(endpoint.result is None and "endpoint" not in series, "i-t 操作员停止不能冒充自动截止")
        else:
            _require(endpoint.result is not None and endpoint.result["index"] == len(points)
                     and _same(series.get("endpoint"), endpoint.result), "i-t 实测库仑量或时长截止证据不符")
    monitored = []
    if pre:
        pre_spec = pre.channel(coeff)
        stage = series["preparation"]
        _require(
            stage.get("request_hex") == pre.request.hex()
            and _same(stage["spec"], asdict(pre_spec))
            and not stage.get("partial_hex")
            and len(series["monitor"]) == pre.count,
            "预电解设置、采样点数或请求不符",
        )
        be_endpoint.check_handoff(stage["stop"])
        for i, row in enumerate(series["monitor"], 1):
            prior = monitored[-1].arrival if monitored else -1
            monitored.append(_sample(pre_spec, row, i, prior, pre))
    elif method == "PSA":
        monitor = stripping.DepositionMonitor(plan, coeff)
        _require(bool(series["monitor"]), "缺少沉积阶段原码")
        monitored = [_monitor(monitor, row) for row in series["monitor"]]
        if planned or trace.get("driver_revision") == 7:
            exchanges = [step for step in steps if step["slot"] == 7]
            _require(len(exchanges) == len(monitored), "沉积读数与传输条数不符")
            for step, row in zip(exchanges, series["monitor"], strict=True):
                echo = step.get("echo", [])
                _require(
                    step.get("bytes") == 4
                    and step.get("reply_hex") == row["raw_hex"]
                    and "extra_bytes" not in step
                    and "extra_prefix_hex" not in step
                    and [(r["tx"], r["rx"]) for r in echo] == [("55", "55"), ("AA", "AA")],
                    "沉积原码或回显与实际传输不符",
                )
    else:
        _require(series["monitor"] == [], "该方法不应含沉积监测")
    return Verified(trace, plan, spec, tuple(points), tuple(monitored))
