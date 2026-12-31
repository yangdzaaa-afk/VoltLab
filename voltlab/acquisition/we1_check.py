"""Finite external-load diagnostics for the photographed Corrtest WE1 network.

Only canonical low-amplitude programs are accepted. This is not a cell driver
or an accuracy certificate. The photographed component values are nominal.
Raw input, partial words and shutdown evidence survive a failed acquisition.
"""

from dataclasses import asdict, replace
from datetime import datetime
from time import perf_counter, sleep

from . import dummy, ocpt_run
from .checks import (
    be_endpoint,
    dac,
    electrolysis,
    galvanostatic,
    hmv_resistor,
    it_endpoint,
    stripping,
    we1_cp,
    we1_current,
    we1_range,
    we1_scan,
)
from .checks import chronopotentiometry as cp
from .checks import current_ramp as cr
from .checks.common import CHECK
from .chi660 import isolated
from .link660 import probe
from .requests import RDE_ZERO_EXTERNAL_ACK

METHODS = ("i-t", "CPCR", "ISTEP", "CP", "BE", "PSA", "HMV")
SCANS = ("CV", "LSV")
ADC_METHODS = ("i-t", *SCANS)
RECORDED_METHODS = (*METHODS, *SCANS)
SCAN_RATES = {"CV": (20, 50, 100), "LSV": (10, 20, 50, 100)}
IT_CLOCKS = ((20, 100), (50, 35), (100, 10), (200, 10), (500, 3))
PLAN_REVISION = 8
LOAD = {"series_ohm": 100, "parallel_ohm": 1000, "parallel_F": 100e-6, "counter_ohm": 1000}
LIMIT_V = 0.05
LIMIT_A = 100e-6
TRACE_SCHEMA = "voltlab.we1/1"
DRIVER_REVISION = 7
MAX_STRIP = 300


def cp_tags(plan):
    """Expected wire order including independently measured hold currents."""
    return [tag for _, tag, _ in we1_cp.phases(plan)]


def cp_channel(spec, plan, raw):
    if spec.method == "CP" and raw[0] in (2, 3) and plan is not None and plan.current_count:
        return replace(spec, channel="I", positive=plan.positive, codes=plan.codes[::-1])
    return spec


def program(method, *, reverse=False, ratio=1.0, cp_segments=2, profile=None):
    """Fixed values only. Do not accept a user-supplied plan or wire command."""
    if method not in RECORDED_METHODS or type(reverse) is not bool:
        raise ValueError("请选择已核对的 WE1 低幅检查")
    if method in we1_current.METHODS and type(profile) is dict and "sample_us" in profile:
        if method != "CP" and cp_segments != 2:
            raise ValueError("段数仅用于 CP")
        return we1_current.build(method, profile, reverse=reverse, segments=cp_segments)
    if type(cp_segments) is not int or cp_segments not in (1, 2, 3, 4):
        raise ValueError("CP 固定边界探针仅支持 1 至 4 段")
    if method != "CP" and cp_segments != 2:
        raise ValueError("段数探针仅用于 CP")
    sign = -1 if reverse else 1
    if profile is not None or method in SCANS:
        if type(profile) is not dict or not all(type(x) is int for x in profile.values()):
            raise ValueError("WE1 计划缺少有效的采样参数")
        if method == "HMV":
            return hmv_resistor.external(profile, reverse, ratio)
        if method == "PSA":
            return stripping.external(profile, reverse)
        if method in SCANS and we1_scan.extended(profile):
            return we1_scan.build(method, profile, up=not reverse)
        if method in SCANS and profile.keys() == {"rate"} and profile["rate"] in SCAN_RATES[method]:
            return dummy.sweep_check(method, 10, profile["rate"], not reverse)
        if method == "CP":
            return we1_cp.build(profile, reverse=reverse, segments=cp_segments)
        if method == "BE":
            be_endpoint.thresholds(profile)
            ms, budget = be_endpoint.settings(profile)
            mv = profile.get("mv", sign * 5)
            if reverse != (mv < 0):
                raise ValueError("BE 电位极性与采集方案不符")
            return electrolysis.continuous(mv, ms, budget, ratio=ratio, automatic="auto" in profile)
        if method == "i-t" and it_endpoint.extended(profile):
            it_endpoint.bounds(profile)
            if reverse is not (profile["mv"] < 0):
                raise ValueError("i-t 原始电位方向与方案不一致")
            return it_endpoint.program(profile)
        if method == "i-t" and profile.keys() == {"ms", "count"}:
            if (profile["ms"], profile["count"]) in IT_CLOCKS:
                return dummy.amperometry(sign * 5, profile["ms"] / 1000, profile["count"])
        raise ValueError("WE1 计划不在已核对的短时采样范围内")
    if method == "i-t":
        return dummy.amperometry(sign * 5, 0.02, 100)
    if method == "CPCR":
        # Unlike ISTEP, the factory CPCR field drives the opposite terminal
        # polarity for the same signed current. Translate the requested
        # anodic-positive diagnostic current at this external-driver boundary.
        return cr.ramp(0, sign * 0.01, 0.005, 20000, low=-LIMIT_V, high=LIMIT_V, anodic=False)
    if method == "ISTEP":
        return galvanostatic.istep(
            [(sign * 0.01, 500), (-sign * 0.01, 500), (0, 500)],
            20,
            1,
            low=-LIMIT_V,
            high=LIMIT_V,
        )
    if method == "CP":
        return cp.cp(
            0.01,
            -0.01,
            0.5,
            0.5,
            cp_segments,
            20000,
            first="a" if reverse else "c",
            low=-LIMIT_V,
            high=LIMIT_V,
        )
    if method == "BE":
        return electrolysis.build(sign * 5, 0.1, 20, ratio=ratio)
    if method == "HMV":
        return hmv_resistor.resolve(dict(method="HMV", up=not reverse, rde_disconnected=True), ratio)
    return stripping.psa(sign * 0.01, -sign * 0.01, 0.01, 0.5, 0, 20000)


def selection(method, *, reverse=False, cp_segments=2, rde_disconnected=False, profile=None):
    program(method, reverse=reverse, cp_segments=cp_segments, profile=profile)
    if rde_disconnected is not (method == "HMV"):
        raise ValueError("仅 HMV 需要额外确认背面两个 RDE 孔均空置")
    config = dict(
        method=method, reverse=reverse, cp_segments=cp_segments, rde_disconnected=rde_disconnected
    )
    if profile is not None:
        config["profile"] = profile.copy()
    return config


def configuration(config):
    return {k: config[k] for k in ("method", "reverse", "cp_segments", "profile") if k in config}


def check_zero_table(info):
    # The 22.02 unit returned 0x80 twice with this exact 400-byte table,
    # before switching to the external load. It is not motor feedback.
    if info != dict(bytes=400, level=32768, reply=RDE_ZERO_EXTERNAL_ACK):
        raise ValueError("HMV 零转速表回执和 WE1 台架记录不符")


def _read(port, size, deadline, record, cancel):
    part = bytearray()
    while len(part) < size:
        if cancel():
            record.update(partial_hex=part.hex(), expected_bytes=size)
            raise InterruptedError("外接检查已停止")
        if perf_counter() >= deadline:
            record.update(partial_hex=part.hex(), expected_bytes=size)
            raise TimeoutError("外接 WE1 检查收数超时，已请求停止")
        part.extend(port.read(size - len(part)))
        record["partial_hex"] = part.hex()
    record["partial_hex"] = ""
    return bytes(part)


def _subchannel(spec):
    return replace(spec, reads=1, step=0.001, interval=0.001 / spec.rate)


def _read_window(port, spec, index, plan, deadline, record, cancel):
    """Check and retain each conversion before waiting for the next one."""
    word = _subchannel(spec)
    buf = bytearray()
    for j in range(spec.reads):
        try:
            until = min(
                deadline, perf_counter() + it_endpoint.word_budget(word.interval, index * spec.reads + j)
            )
            data = _read(port, word.size, until, record, cancel)
            buf.extend(data)
            _guard(word, data, index + (j + 1) / spec.reads, plan=plan)
        except InterruptedError:
            # Preserve complete conversions separately from a split ADC
            # word. The transport duplicates only the latter in stop.
            record["window_prefix_hex"] = buf.hex()
            record["partial_bytes"] = len(bytes.fromhex(record["partial_hex"]))
            raise
        except BaseException:
            record["window_prefix_hex"] = buf.hex()
            raise
    return bytes(buf)


def _guard(spec, raw, index, *, plan=None):
    # A Potential has tagged CP/PSA words, whose first byte must not be
    # treated as part of the unsigned accumulator.
    if spec.method == "HMV":
        if len(raw) != 11 or any(
            int.from_bytes(raw[j : j + 5], "little") > 65535 * spec.divider for j in (0, 5)
        ):
            raise ValueError("HMV 分量长度或累加值异常")
        point = spec.sample(raw, index, 0.0)
        if point.overflow or any(abs(v * point.sensitivity) > LIMIT_A for v in point.volts):
            raise IOError("HMV 状态异常或单路电流超出检查窗口")
        return point.values[0]
    if spec.method in SCANS and spec.reads>1:
        if len(raw)!=spec.size or not we1_range.active(plan):
            raise ValueError("扫描采样窗长度或量程异常")
        word=_subchannel(spec)
        for j in range(spec.reads):
            _guard(word,raw[j*word.size:(j+1)*word.size],index-1+(j+1)/spec.reads,plan=plan)
    width = 2 if spec.mode == 14 else max(2, spec.mode)
    if spec.method == "PSA" and raw[0] not in (0, 1):
        raise ValueError("PSA 状态与电位通道不一致")
    if int.from_bytes(raw[-width:], "little") > 65535 * spec.divider:
        raise ValueError("外接检查的 ADC 原码超出累加范围")
    source = cp_channel(spec, plan, raw)
    point = source.sample(raw, index, 0.0)
    if spec.method == "BE" and spec.fixed_code is None and abs(point.volts[0]) >= spec.overflow_at:
        # The legacy BE decoder does not flag overload. A small A/V scale
        # can mask ADC saturation even when the computed current is small.
        raise IOError("BE 自动量程采样饱和，已停止并保留原码")
    if source is not spec:
        if point.overflow or abs(point.volts[0]) >= 9.8 or abs(point.values[0]) > we1_current.MAX_NA * 1e-9:
            raise IOError("CP 保持电流溢出或超过 WE1 保护限值，保留原码")
        return point.values[0]
    limit = LIMIT_A if spec.method in (*ADC_METHODS, "BE") else LIMIT_V
    if we1_range.active(plan):
        limit = we1_range.current_limit(plan, index)
    value = point.value if spec.method in ADC_METHODS else point.values[0]
    if spec.method in we1_current.METHODS and plan is not None:
        low, high = (plan.low, plan.high)
        if we1_cp.variable(plan):
            high = we1_cp.GUARD_UV / 1e6
            low = -high
        if point.overflow or not low <= value <= high:
            raise IOError(f"WE1 第 {index} 点电位 {value:.6g} V 超出计划保护窗口，已保留异常原码")
        return value
    if point.overflow or abs(value) > limit:
        if we1_range.active(plan):
            raise IOError(f"WE1 第 {index} 点溢出或超出 ±{limit * 1000:.4g} mA，已保留异常原码")
        raise IOError("WE1 读数超出低幅检查窗口，已保留异常原码")
    return value


def _prepare_be(link, plan, coeff, report, cancel, on_monitor):
    spec = plan.channel(coeff)
    stage = report["preparation"] = dict(
        request_hex=plan.request.hex(), spec=asdict(spec), partial_hex=""
    )
    report["state"] = "preparing"
    link.request(plan.request, stream=True)
    try:
        link.port.timeout = 0.05
        start = perf_counter()
        deadline = start + it_endpoint.receive_budget(spec.interval, spec.length)
        for i in range(spec.length):
            if cancel():
                raise InterruptedError("预电解已停止")
            until = min(deadline, perf_counter() + it_endpoint.word_budget(spec.interval, i))
            data = _read(link.port, spec.size, until, stage, cancel)
            row = dict(index=i + 1, raw_hex=data.hex(), elapsed_s=perf_counter() - start)
            report["monitor"].append(row)
            row["value"] = _guard(spec, data, i + 1, plan=plan)
            if on_monitor is not None:
                on_monitor(row.copy())
    finally:
        # The ordinary stop routine records the drain and the next slot
        # records the echo. Keep both together before opening the main stream.
        ocpt_run._stop(link)
    packet, delay = plan.finish[0]
    link.request(packet, wait_ms=delay)
    stage["stop"] = link.trace["stop"]
    be_endpoint.check_handoff(stage["stop"])
    del link.trace["stop"]
    for packet, delay in plan.finish[1:]:
        if cancel():
            raise InterruptedError("预电解后已停止")
        link.request(packet, wait_ms=delay)


def execute(
    link,
    plan,
    coeff,
    *,
    cancel=lambda: False,
    rde_disconnected=False,
    on_ready=None,
    on_point=None,
    on_monitor=None,
):
    """Called only after the load-specific factory and live calibration."""
    method = plan.method
    spec = plan.channel(coeff)
    report = link.trace["series"] = dict(
        spec=asdict(spec),
        external=True,
        internal=False,
        load=LOAD.copy(),
        received=0,
        state="initializing",
        readings=[],
        monitor=[],
        partial_hex="",
        expected_points=spec.length if method != "PSA" else None,
    )
    switching = we1_cp.Switching(plan) if we1_cp.variable(plan) else None
    if switching:
        if link.trace.get("driver_revision") != PLAN_REVISION:
            raise ValueError("电位优先 CP 需要已审核的 WE1 计划")
        report.update(expected_points=None, endpoint_limit=spec.length, cp_guard_uv=we1_cp.GUARD_UV)
    be_profile = link.trace.get("configuration", {}).get("profile") if method == "BE" else None
    endpoint = be_endpoint.Endpoint(be_profile) if be_profile is not None else None
    if endpoint is not None:
        if (
            link.trace.get("driver_revision") != PLAN_REVISION
            or link.trace["configuration"] != configuration(selection(
                method, reverse=plan.mv < 0, profile=be_profile
            ))
            or plan != program(method, reverse=plan.mv < 0, profile=be_profile, ratio=link.trace["ratio"])
        ):
            raise ValueError("BE 截止方案与已核对程序不一致")
        report.update(expected_points=None, endpoint_limit=spec.length)
    it_profile = link.trace.get("configuration", {}).get("profile") if method == "i-t" else None
    it_stop = it_endpoint.Endpoint(it_profile) if it_endpoint.extended(it_profile) else None
    if it_stop is not None:
        if (
            link.trace.get("driver_revision") != PLAN_REVISION
            or link.trace["configuration"] != configuration(selection(method, reverse=plan.mv < 0, profile=it_profile))
            or plan != program(method, reverse=plan.mv < 0, profile=it_profile)
        ):
            raise ValueError("i-t 电量/时长截止方案与实际采集程序不符")
        report.update(expected_points=None if it_stop.limit else spec.length, endpoint_limit=spec.length)
    config = link.trace.get("configuration", {})
    variable_phase = method in ("HMV", "PSA") and "profile" in config
    if variable_phase and (
        link.trace.get("driver_revision") != PLAN_REVISION
        or config.get("method") != method
        or config.get("reverse") is not link.trace.get("reverse")
        or config != configuration(selection(**config, rde_disconnected=rde_disconnected))
        or plan != program(**config, ratio=link.trace["ratio"])
    ):
        raise ValueError("外接程序与审核的 HMV/PSA 设置不符")
    if (
        method == "PSA"
        and not variable_phase
        and plan not in (program("PSA"), program("PSA", reverse=True))
    ):
        raise ValueError("非默认 PSA 必须使用已审核的外接方案")
    setup = plan.setup(coeff, 1) if method == "PSA" else plan.setup
    pre = None
    if be_profile and "pre_ms" in be_profile:
        pre = electrolysis.preparation(
            plan, be_profile["pre_mv"], be_profile["pre_ms"], link.trace["ratio"]
        )
        setup = pre.setup
    request = plan.request(coeff) if method in ("CP", "CPCR", "PSA") else plan.request
    if method == "HMV":
        if (
            rde_disconnected is not True
            or not isinstance(plan, hmv_resistor.Program)
            or (not variable_phase and plan != hmv_resistor.canonical(plan))
        ):
            raise ValueError("HMV 要求背面两个 RDE 孔空置且使用固定零转速程序")
        report.update(rde_disconnected=True, rde=hmv_resistor.verification(plan))
        setup = (*setup[:18], (ocpt_run._packet(2), 17), *setup[18:])
    if method in we1_current.METHODS and link.trace.get("driver_revision") == PLAN_REVISION:
        config = link.trace["configuration"]
        if program(**config) != plan:
            raise ValueError("WE1 恒流方案与实际采集程序不符")
    if method == "CP":
        # The supplied 21.02 host hardcodes payload word 15 to one.
        # On the verified 22.02 bench that executes only the first segment,
        # even if word 24 is three. Word 15 equal to two returns both phases.
        # Keep the original request as evidence, and scope the correction to
        # the pinned firmware. Potential-priority operation needs a separate bench check.
        report["factory_request_hex"] = request.hex()
        request = we1_cp.wire_request(plan, request)
        report["cp_segment_field"] = 15
        if plan.current_count:
            report["cp_hold_fields"] = {"high": 13, "low": 14}
    report["request_hex"] = request.hex()
    # 21.02's external ADC branch inserts slot 2 after slot 34, before
    # the final filter pair. Current control and BE use their own routes.
    planned_adc = method in ADC_METHODS and link.trace.get("driver_revision") == PLAN_REVISION
    if we1_range.active(plan):
        if not planned_adc:
            raise ValueError("WE1 扩展量程仅允许本机已核对计划")
        report["load_limits"] = we1_range.limits(plan)
    if method in SCANS and not planned_adc:
        raise ValueError("外接扫描要求已核对的本机 WE1 计划")
    if planned_adc:
        config = link.trace["configuration"]
        if config.get("profile") is None or program(**config) != plan:
            raise ValueError("WE1 计划与实际采集程序不一致")
    if method in ADC_METHODS:
        if int.from_bytes(setup[16][0][:2], "little") != 34:
            raise ValueError("外接选择的原厂插入位置发生变化")
        setup = (*setup[:17], (ocpt_run._packet(2), 17), *setup[17:])
    elif method == "PSA":
        if int.from_bytes(setup[15][0][:2], "little") != 34:
            raise ValueError("沉积外接选择的原厂插入位置发生变化")
        setup = (*setup[:16], (ocpt_run._packet(2), 17), *setup[16:])
    if on_ready is not None and (cancel() or not on_ready(spec) or cancel()):
        report["state"] = "cancelled"
        raise InterruptedError("记录未就绪，未设置工作站输出")
    deferred_scan = []
    # Hold only notifications in the final 15 ms, at most four points.
    # Raw bytes, current guards, deadlines and cancellation stay synchronous.
    defer_from = spec.length
    if method in SCANS and spec.mode == 4 and we1_range.active(plan):
        defer_from = max(2, spec.length - min(3, int(0.015 / spec.interval)))
    launched = complete = False
    link.trace["exit_sequence"] = "pending"
    prepared = perf_counter()
    try:
        # 21.02's ordinary OCPT path explicitly establishes these five
        # switches. CP/BE's method body does not reset all of them, so it
        # cannot establish a deterministic starting state by itself.
        baseline = (
            ocpt_run._packet(1),
            ocpt_run._packet(93, 0),
            ocpt_run._packet(94, 0),
            ocpt_run._packet(95, 0),
            ocpt_run._packet(92, 1),
            ocpt_run._packet(91, 1),
        )
        report["baseline_slots"] = []
        for packet in baseline:
            if cancel():
                raise InterruptedError("外接检查在公共状态初始化前已停止")
            link.request(packet, wait_ms=17 if packet[:2] == b"\x01\x00" else 3)
            report["baseline_slots"].append(int.from_bytes(packet[:2], "little"))
        for packet, delay in setup:
            if cancel() or perf_counter() - prepared > 8:
                raise InterruptedError("外接检查在启动前已停止")
            if packet == CHECK:
                if method == "BE":
                    report["preflight_settle_ms"] = 500
                    sleep(0.5)
                raw = link.request(packet, size=4, timeout=0.55)
                report["startup_raw_hex"] = raw.hex()
                check = dummy.preflight(raw, coeff, getattr(plan, "mv", 0))
                report["startup_check"] = check
                if not check["passed"]:
                    raise IOError("外接检查启动前读数异常")
                if (planned_adc or endpoint is not None) and not we1_range.startup_ok(plan, check["potential_V"], LIMIT_V):
                    raise IOError("WE1 启动电位超出检查窗口")
                if method == "HMV":
                    if abs(check["potential_V"]) > LIMIT_V:
                        raise IOError("HMV 启动电位超出 WE1 窗口")
                    link.trace["connection_check"] = check
            elif method == "HMV" and packet == hmv_resistor.UPLOAD:
                reply = link.request(packet, table=hmv_resistor.IDLE, size=1, timeout=1.0)
                link.trace["wave"] = dict(bytes=len(hmv_resistor.IDLE), level=32768, reply=reply[0])
                check_zero_table(link.trace["wave"])
                sleep(0.001)
            elif method == "PSA" and int.from_bytes(packet[:2], "little") == 7:
                start = perf_counter()
                monitor = stripping.DepositionMonitor(plan, coeff)
                while (elapsed := perf_counter() - start) < plan.duration:
                    if cancel():
                        raise InterruptedError("沉积阶段已停止")
                    ms = max(1, int(elapsed * 1000))
                    if ms <= monitor.prior:
                        sleep(0.001)
                        continue
                    raw = link.request(packet, size=4, wait_ms=1, timeout=0.55)
                    row = dict(raw_hex=raw.hex(), elapsed_ms=ms)
                    report["monitor"].append(row)
                    point = monitor.append(ms, raw)
                    row.update(current_A=point.current, native_charge_C=point.native_charge)
                    if abs(point.current) > LIMIT_A:
                        raise IOError("沉积电流超出 WE1 检查窗口")
                    if on_monitor is not None:
                        on_monitor(row.copy())
            else:
                # The external 22.02 bench missed the first echo immediately
                # after slot 40. Keep packet bytes unchanged and let the
                # current-range switch settle before issuing a new handshake.
                if int.from_bytes(packet[:2], "little") == 40:
                    delay = max(delay, 200)
                    report["range_settle_ms"] = delay
                link.request(packet, wait_ms=delay)
                if planned_adc and int.from_bytes(packet[:2], "little") in (34, 2):
                    sleep(0.001)
                if method == "HMV" and packet == ocpt_run._packet(2):
                    sleep(0.001)
        if cancel():
            raise InterruptedError("外接检查在采集前已停止")
        if pre is not None:
            _prepare_be(link, pre, coeff, report, cancel, on_monitor)
            if cancel():
                raise InterruptedError("正式电解启动前已停止")
        report["state"] = "receiving"
        link.request(request, stream=True)
        launched = True
        link.port.timeout = 0.05
        started = perf_counter()
        deadline = started + (8 if method == "HMV" else 4)
        timed = endpoint is not None or it_stop is not None or we1_range.active(plan) or method in we1_current.METHODS
        if timed:
            deadline = started + it_endpoint.receive_budget(spec.interval, spec.length)
        tagged = method in ("CP", "PSA")
        count = MAX_STRIP if method == "PSA" else spec.length + int(method == "CP")
        tags = cp_tags(plan) if method == "CP" and not switching and link.trace.get("driver_revision") == PLAN_REVISION else None
        prior_charge = 0.0
        for i in range(count):
            if cancel():
                raise InterruptedError("外接检查已停止")
            until = deadline
            if timed:
                until = min(deadline, perf_counter() + it_endpoint.word_budget(spec.interval, i))
            if tagged:
                first = _read(link.port, 1, until, report, cancel)
                if first == b"\x63":
                    report["terminal_hex"] = "63"
                    if switching:
                        report["cp_segment_points"] = switching.finish()
                    complete = True
                    break
                # Preserve the tag even when the remaining word is short.
                report["pending_tag_hex"] = first.hex()
                raw = first + _read(link.port, spec.size - 1, until, report, cancel)
                report["pending_tag_hex"] = ""
            elif method in SCANS and spec.reads>1:
                raw = _read_window(link.port, spec, i, plan, until, report, cancel)
            else:
                raw = _read(link.port, spec.size, until, report, cancel)
            row = dict(index=i + 1, elapsed_s=perf_counter() - started, raw_hex=raw.hex())
            if tagged:
                row["tag"] = raw[0]
            report["readings"].append(row)
            report["received"] = i + 1
            row["value"] = _guard(spec, raw, i + 1, plan=plan)
            if switching:
                switching.accept(row["tag"], row["value"])
                if switching.hold_transitions:
                    report["cp_hold_transitions"] = switching.hold_transitions.copy()
            if tags is not None and (i >= len(tags) or row["tag"] != tags[i]):
                raise IOError("CP 各段极性状态字节或点数与计划不符")
            if endpoint is not None:
                endpoint.feed(row["value"])
            if it_stop is not None:
                charge = it_stop.feed(row["value"])
                # Compare the independently decoded native charge from the same
                # raw word and previous accumulator, never processed data.
                if charge != spec.sample(raw, i, prior_charge).charge:
                    raise IOError("i-t 累计原始电量复算不符")
                prior_charge = charge
            if on_point is not None:
                if method in SCANS and i + 1 >= defer_from:
                    deferred_scan.append(row.copy())
                else:
                    on_point(row.copy())
            if endpoint is not None and endpoint.result is not None:
                report["endpoint"] = endpoint.result
                complete = True
                break
            if it_stop is not None and it_stop.result is not None:
                report["endpoint"] = it_stop.result
                complete = True
                break
        else:
            complete = not tagged and endpoint is None and it_stop is None
        if endpoint is not None and not complete:
            raise IOError(f"BE 台架达到 {spec.length} 点保护上限但截止条件未满足；保留不完整记录")
        if not complete:
            raise IOError("WE1 检查未收到完整结束条件")
    except BaseException as exc:
        if isinstance(exc, InterruptedError) and pre is not None and report["state"] == "preparing":
            # This state ends *before* attempting to write the main request.
            # A cancellation waiting for its first reply is not a pre-stage stop.
            report["pre_stop_before_main"] = True
        report["state"] = "interrupted"
        raise
    finally:
        if link.aligned:
            try:
                if launched:
                    if complete and method in SCANS:
                        last = report["readings"][-1]["elapsed_s"]
                        report["last_read_to_stop_ms"] = round((perf_counter() - started - last) * 1000, 3)
                    ocpt_run._stop(link, abort=not complete or method in (*ADC_METHODS, "CPCR", "BE"))
                for packet, delay in plan.finish:
                    link.request(packet, wait_ms=delay)
                link.trace["exit_sequence"] = "sent"
            finally:
                for pending in deferred_scan:
                    on_point(pending)
    if link.trace.get("stop", {}).get("excess_bytes"):
        if complete and we1_scan.post_stop_fragment(link.trace,plan,spec):
            report["post_stop_bytes"]=link.trace["stop"]["excess_bytes"]
        else:
            report["state"] = "review"
            if complete and method in SCANS and report["received"] == spec.length:
                extra = link.trace["stop"]["excess_bytes"]
                width = spec.size // spec.reads
                words, remainder = divmod(extra, width)
                before = link.trace["stop"].get("before_esc")
                queued = ""
                if type(before) is int and before > 0:
                    queued = f"首次发出停止指令前，串口接收队列已有 {before} 字节。"
                shape = f"{words} 个完整转换" + (f"另余 {remainder} 字节" if remainder else "")
                raise IOError(
                    f"{method} 已收齐 {spec.length} 个计划点。停止时有 {extra} 个额外字节，"
                    f"长度相当于 {shape}。{queued}原码已保留，未计入曲线，记录需核对"
                )
            raise IOError("WE1 结束后有额外字节，需复核")
    if endpoint is not None or it_stop is not None:
        stop = link.trace.get("stop", {})
        if stop.get("marker_bytes") != len(ocpt_run.MARKER) or stop.get("format") != 1:
            report["state"] = "review"
            raise IOError(f"{method} 截止后未确认完整停止标记；保留不完整记录")
        if report["received"] < 2:
            report["state"] = "review"
            if endpoint is not None and endpoint.result and "charge" in endpoint.result["reasons"]:
                current = report["readings"][0]["value"]
                raise IOError(
                    f"BE 正式段首点采样窗平均电流 {current * 1e6:.6g} µA，"
                    f"累计电量绝对值 {abs(endpoint.result['charge_C']) * 1e6:.6g} µC "
                    f"已达截止值 {endpoint.charge * 1e6:.6g} µC。已保留原码，单点不能作为完整曲线"
                )
            raise IOError(f"{method} 首点已经达到截止，保留单点记录但不能作为完整曲线")
    if method == "CP" and not switching and report["received"] != spec.length:
        report["state"] = "review"
        raise IOError("CP 已结束，但实收点数与计划段数不一致，不能作为通过记录")
    if method == "CP" and not switching and [r["tag"] for r in report["readings"]] != cp_tags(plan):
        report["state"] = "review"
        raise IOError("CP 点数完整，但各段状态字节与计划极性不一致")
    report["state"] = "complete"


def acquire(
    port,
    method,
    *,
    we1_connected,
    trace,
    reverse=False,
    cp_segments=2,
    profile=None,
    rde_disconnected=False,
    cancel=lambda: False,
    on_ready=None,
    on_point=None,
    on_monitor=None,
):
    """The real electrochemical cell must be disconnected, WE1 dummy attached."""
    config = selection(
        method,
        reverse=reverse,
        cp_segments=cp_segments,
        rde_disconnected=rde_disconnected,
        profile=profile,
    )
    params = configuration(config)
    if we1_connected is not True:
        raise ValueError("需确认只接照片中的 WE1 模拟电解池，黑色感测夹悬空")
    trace.update(
        opened=False,
        schema=TRACE_SCHEMA,
        driver_revision=PLAN_REVISION if "profile" in params else DRIVER_REVISION,
        started_at=datetime.now().astimezone().isoformat(timespec="milliseconds"),
        configuration=params,
    )
    if cancel():
        trace.update(closed=True, series=dict(state="cancelled"))
        return
    with isolated(port, confirmed=True, trace=trace) as link:
        trace["opened"] = True
        ratio, rows = link.read_calibration()
        trace["ratio"] = ratio
        if link.profile() != 0:
            raise ValueError("硬件配置与本次 WE1 检查不符")
        plan = program(**params, ratio=ratio)
        coeff = dict(
            next(r for r in rows if r["channel"] == 1 and r["span"] == getattr(plan, "span", 10)),
            hold_gain=dac.scale(ratio),
        )
        trace.update(calibration=link.calibration, method=method, reverse=reverse)
        execute(
            link,
            plan,
            coeff,
            rde_disconnected=rde_disconnected,
            cancel=cancel,
            on_ready=(lambda spec: on_ready(trace["firmware"], ratio, link.calibration, spec))
            if on_ready is not None
            else None,
            on_point=on_point,
            on_monitor=on_monitor,
        )


def recover(port, *, trace):
    """Verify firmware and apply the native idle sequence, without starting acquisition."""
    with isolated(port, confirmed=True, trace=trace, recover=True) as link:
        trace["opened"] = True
        trace["exit_sequence"] = "pending"
        for packet, delay in galvanostatic.finish():
            link.request(packet, wait_ms=delay)
        trace["exit_sequence"] = "sent"


def suite_cases(*, include_hmv=False):
    return [
        dict(method=m, reverse=r, cp_segments=2)
        for m in METHODS
        if m != "HMV" or include_hmv
        for r in (False, True)
    ]


def run_suite(port, *, we1_connected, rde_disconnected=False, emit):
    # One upload/process, one independently closed trace per fixed program.
    # Stop the batch on its first failure. Never replay a failed output.
    if we1_connected is not True or type(rde_disconnected) is not bool:
        raise ValueError("整组检查需确认 WE1 模拟电解池接线")
    for config in suite_cases(include_hmv=rde_disconnected):
        trace = {"opened": False}
        try:
            acquire(
                port,
                we1_connected=True,
                trace=trace,
                rde_disconnected=config["method"] == "HMV",
                **config,
            )
        except (OSError, ValueError, RuntimeError) as exc:
            trace["error"] = str(exc)
        emit(trace)
        if (
            trace.get("error")
            or trace.get("closed") is not True
            or trace.get("exit_sequence") != "sent"
            or trace.get("series", {}).get("state") != "complete"
        ):
            return 1
    return 0


def main(argv=None):
    import argparse
    import json
    import re

    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--suite", action="store_true")
    parser.add_argument(
        "--firmware",
        action="store_true",
        help="Read firmware and close without selecting an output path.",
    )
    parser.add_argument("--port")
    parser.add_argument("--method", choices=METHODS)
    parser.add_argument("--we1-connected", action="store_true")
    parser.add_argument("--rde-disconnected", action="store_true")
    parser.add_argument("--reverse", action="store_true")
    parser.add_argument("--recover", action="store_true", dest="legacy_recover", help=argparse.SUPPRESS)
    parser.add_argument(
        "--recover-after-power-cycle",
        action="store_true",
        dest="recover",
        help="Confirm a physical power cycle and restore idle on a blocked WE1 port only.",
    )
    parser.add_argument("--cp-segments", type=int, choices=(1, 2, 3, 4))
    args = parser.parse_args(argv)
    trace = {"opened": False}
    if args.legacy_recover or (
        args.recover
        and (
            not args.we1_connected
            or not re.fullmatch(r"COM[1-9][0-9]{0,2}", args.port or "")
            or args.firmware
            or args.suite
            or args.method is not None
            or args.cp_segments is not None
            or args.reverse
            or args.rde_disconnected
        )
    ):
        print(
            json.dumps(
                dict(opened=False, error="恢复需明确确认工作站断电重启、WE1 接线和端口，且不带实验参数")
            )
        )
        return 1
    if args.port is None:
        args.port = "COM3"
    if args.cp_segments is None:
        args.cp_segments = 2
    if args.firmware:
        if (
            not args.we1_connected
            or args.suite
            or args.method is not None
            or args.reverse
            or args.rde_disconnected
            or args.cp_segments != 2
        ):
            print(json.dumps(dict(trace, error="只读固件检查需确认 WE1 接线，且不能搭配实验参数")))
            return 1
        trace["ok"] = False
        try:
            probe(dict(port=args.port, baud=115200, confirmed=True, firmware=True), trace=trace)
            trace["ok"] = True
        except (OSError, ValueError, RuntimeError) as exc:
            trace["error"] = str(exc)
        del trace["opened"]
        print(json.dumps(trace, allow_nan=False))
        return int(not trace["ok"])
    if args.suite:
        if not args.we1_connected or args.method is not None or args.reverse or args.cp_segments != 2:
            print(json.dumps(dict(opened=False, error="整组检查不接受单方法参数")))
            return 1
        try:
            return run_suite(
                args.port,
                we1_connected=args.we1_connected,
                rde_disconnected=args.rde_disconnected,
                emit=lambda trace: print(
                    json.dumps(trace, ensure_ascii=True, allow_nan=False), flush=True
                ),
            )
        except (OSError, ValueError, RuntimeError) as exc:
            print(json.dumps(dict(opened=False, error=str(exc)), ensure_ascii=True))
            return 1
    if args.method is None and not args.recover:
        print(json.dumps(trace))
        return 0
    code = 0
    try:
        if args.recover:
            recover(args.port, trace=trace)
        else:
            acquire(
                args.port,
                args.method,
                we1_connected=args.we1_connected,
                trace=trace,
                reverse=args.reverse,
                rde_disconnected=args.rde_disconnected,
                cp_segments=args.cp_segments,
            )
    except (OSError, ValueError, RuntimeError) as exc:
        trace["error"] = str(exc)
        code = 1
    print(json.dumps(trace, ensure_ascii=True, allow_nan=False))
    return code
