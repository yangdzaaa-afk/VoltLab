"""Recompute external WE1 evidence without opening a port or trusting completion labels."""

import json
from dataclasses import asdict, dataclass
from math import isfinite

from . import dummy, ocpt_run, we1_check
from .calibration import checked_record
from .checks import current_ramp, dac, hmv_resistor, stripping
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
        return dict(
            method=self.plan.method,
            reverse=self.trace["reverse"],
            points=len(self.samples),
            expected_points=None if self.plan.method == "PSA" else self.spec.length,
            monitor_points=len(self.monitor),
            minimum=min(p.value for p in self.samples),
            maximum=max(p.value for p in self.samples),
            unit="A" if self.plan.method in ("i-t", "BE", "HMV") else "V",
            legacy="schema" not in self.trace,
            closed=True,
            exit_sent=True,
        )


def verify(trace):
    """Reject malformed, early-ended, altered and unrecovered records.

    Legacy JSON may be checked numerically, but retains its legacy designation.
    Program, ADC coefficients and CP polarity order are rebuilt independently
    of the copied spec, received count and state strings.
    """
    try:
        return _verify(json.loads(json.dumps(trace, allow_nan=False)))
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


def _verify(trace):
    _require(type(trace) is dict, "WE1 记录必须是对象")
    method, reverse = trace["method"], trace["reverse"]
    _require(method in we1_check.METHODS and type(reverse) is bool, "WE1 方法或方向无效")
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
    _require(series.get("state") == "complete", "采集未完整结束")
    _require(not series.get("partial_hex") and not series.get("pending_tag_hex"), "留有不完整采样字节")
    steps = trace["steps"]
    _require(bool(steps) and all(s.get("complete") is True for s in steps), "有未确认的命令交换")
    stop = trace["stop"]
    tail = bytes.fromhex(stop.get("tail_hex", ""))
    _require(stop.get("excess_bytes") == 0, "停止后存在额外字节")
    _require(stop.get("trailing_bytes") == len(tail), "停止尾部字节数不符")
    _require(type(stop.get("sent")) is int, "停止状态未记录")
    _require(stop["sent"] == (2 if method in ("i-t", "CPCR", "BE") else 0), "停止方式与方法不符")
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
    if "schema" in trace:
        _require(trace["schema"] == we1_check.TRACE_SCHEMA, "未知 WE1 记录版本")
        _require(
            type(trace["driver_revision"]) is int and trace["driver_revision"] in (1, 2, 4, 5),
            "未知 WE1 驱动版本",
        )
        config = trace["configuration"]
        segments = config["cp_segments"]
        _require(
            _same(config, dict(method=method, reverse=reverse, cp_segments=segments)), "配置与记录不一致"
        )
        _require(series.get("baseline_slots") == [1, 93, 94, 95, 92, 91], "公共开关初始化不完整")
    calibration = checked_record(trace["calibration"])
    plan = we1_check.program(method, reverse=reverse, ratio=trace["ratio"], cp_segments=segments)
    if method == "CPCR" and trace.get("driver_revision", 1) == 1:
        # Revision 1 used factory cathodic-positive drive fields. Keep old
        # evidence reproducible after the external driver's sign translation.
        plan = current_ramp.ramp(
            0, (-1 if reverse else 1) * 0.01, 0.005, 20000, low=-we1_check.LIMIT_V, high=we1_check.LIMIT_V
        )
    _require(_number(trace["ratio"]) and 0.98 <= trace["ratio"] <= 1.02, "参考系数无效")
    coeff = dict(
        next(
            r for r in calibration["rows"] if r["channel"] == 1 and r["span"] == getattr(plan, "span", 10)
        ),
        hold_gain=dac.scale(trace["ratio"]),
    )
    spec = plan.channel(coeff)
    _require(_same(raw_spec, asdict(spec)), "采样设置与固定程序或标定不符")
    rows = series["readings"]
    _require(type(rows) is list and 2 <= len(rows) <= 300, "有效采样点数不符")
    _require(type(series["received"]) is int and len(rows) == series["received"], "点数与原码记录不符")
    expected = None if method == "PSA" else spec.length
    _require(series.get("expected_points") == expected, "计划点数记录不符")
    _require(expected is None or len(rows) == expected, "实收点数不足或超过完整计划段数")
    request = plan.request(coeff) if method in ("CP", "CPCR", "PSA") else plan.request
    if method == "CP":
        _require(series.get("factory_request_hex") == request.hex(), "CP 原厂请求证据不符")
        request = request[:34] + segments.to_bytes(2, "little") + request[36:]
        _require(series.get("cp_segment_field") == 15, "CP 段数字段修正未确认")
        _require([r["tag"] for r in rows] == we1_check.cp_tags(plan), "CP 各段极性状态不符")
    _require(series["request_hex"] == request.hex(), "采集请求与程序不符")
    if "schema" in trace:
        setup = plan.setup(coeff, 1) if method == "PSA" else plan.setup
        slots = [int.from_bytes(p[:2], "little") for p, _ in setup]
        if method == "i-t":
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
    if method in ("CP", "PSA"):
        _require(series.get("terminal_hex") == "63", "缺少包边界结束标记")
    if method == "HMV":
        _require(
            trace.get("driver_revision") in (4, 5)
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
    else:
        _require(method not in ("i-t", "BE", "HMV"), "缺少启动电位检查")
    points = []
    prior = -1
    for index, row in enumerate(rows, 1):
        raw, arrival = bytes.fromhex(row["raw_hex"]), row["elapsed_s"]
        _require(type(row["index"]) is int and row["index"] == index, "采样序号不连续")
        _require(
            _number(arrival) and 0 <= arrival < (9 if method == "HMV" else 5) and arrival > prior,
            "主机接收时间不连续",
        )
        prior = arrival
        value = we1_check._guard(spec, raw, index)
        _require(_number(row["value"]) and row["value"] == value, f"第 {index} 点数值与原码不符")
        packet = spec.sample(raw, index, 0.0)
        voltage = packet.volts if method == "i-t" else packet.volts[0]
        tag = raw[0] if method in ("CP", "PSA") else None
        if method == "HMV":
            tag = raw[-1]
        else:
            _require(tag is None or row["tag"] == tag, "状态字节与原码不符")
        axis = single(index * spec.interval)
        points.append(Sample(index, axis, arrival, value, voltage, raw, tag))
    monitored = []
    if method == "PSA":
        monitor = stripping.DepositionMonitor(plan, coeff)
        _require(bool(series["monitor"]), "缺少沉积阶段原码")
        for row in series["monitor"]:
            raw = bytes.fromhex(row["raw_hex"])
            point = monitor.append(row["elapsed_ms"], raw)
            _require(abs(point.current) <= we1_check.LIMIT_A, "沉积电流越限")
            _require(
                _number(row["current_A"])
                and _number(row["native_charge_C"])
                and row["current_A"] == point.current
                and row["native_charge_C"] == point.native_charge,
                "沉积阶段数值与原码不符",
            )
            monitored.append(Monitor(point.elapsed_ms / 1000, point.current, point.native_charge, raw))
    else:
        _require(series["monitor"] == [], "该方法不应含沉积监测")
    return Verified(trace, plan, spec, tuple(points), tuple(monitored))
