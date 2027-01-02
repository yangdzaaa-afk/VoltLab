"""Verify BE stage order, handoff, timing, raw charge and endpoints before advancing."""

import json
from dataclasses import asdict

import numpy as np

from voltlab.acquisition import ocpt_run, trailer
from voltlab.acquisition import sample_be as driver
from voltlab.acquisition.checks import be_history
from voltlab.acquisition.checks.native_adc import timed_setpoint
from voltlab.acquisition.sample_route import LocalBinding, LocalProfile
from voltlab.acquisition.spot import reading
from voltlab.experiments import sample_be, sample_route
from voltlab.workflow import be_sample, record_quality, sample_bytes


def _packets(trace, stages, started):
    series = trace["series"]
    pre, main = stages.pre, stages.main
    packets = [
        ocpt_run._packet(k, *v)
        for k, v in ((1, ()), (93, (0,)), (94, (0,)), (95, (0,)), (92, (1,)), (91, (1,)))
    ]
    packets.extend(p for p, _ in (pre or main).setup)
    if pre:
        if series["pre_request_hex"] != pre.request.hex():
            raise ValueError("预电解请求不一致")
        packets.append(pre.request)
        if started or "pre_stop" in series:
            trailer.check_be_handoff(series["pre_stop"])
            # Cancellation in the short handoff may have sent only a prefix.
            n = len(pre.finish) if started else len(trace["steps"]) - 4 - len(packets) - len(main.finish)
            if not 1 <= n <= len(pre.finish):
                raise ValueError("预电解交接请求数异常")
            packets.extend(p for p, _ in pre.finish[:n])
    if started:
        if series["request_hex"] != main.request.hex():
            raise ValueError("正式电解请求不一致")
        packets.append(main.request)
    elif not pre or "request_hex" in series:
        raise ValueError("正式电解启动证据冲突")
    packets.extend(p for p, _ in main.finish)
    steps = trace["steps"]
    if (
        len(steps) != len(packets) + 4
        or [s["slot"] for s in steps[:4]] != [112, 112, 112, 63]
        or not all(s["complete"] is True for s in steps)
        or any(
            s["request_hex"] != p.hex() or s["slot"] != int.from_bytes(p[:2], "little")
            for s, p in zip(steps[4:], packets, strict=True)
        )
    ):
        raise ValueError("BE 启动、切换、测量或退出请求不一致")


def verify(program, audit, items, envelope, summary, state):
    stopped = state == "stopped"
    trace = items[0][0].metadata["样品采集核查"]
    s = trace["series"]
    row = audit["inputPlan"]
    b = LocalBinding(LocalProfile(**trace["sample_profile"]))
    started = s["main_started"]
    if (
        state not in ("complete", "stopped")
        or trace["source"] != "sample-usb"
        or trace["firmware"]["version"] != "22.02"
        or trace["firmware"]["revision"] != "2022-10-11"
        or trace["opened"] is not True
        or trace["closed"] is not True
        or trace["exit_sequence"] != "sent"
        or trace["envelope"] != envelope
        or sample_route.checked(b, row, program) != envelope
        or s.get("external") is not True
        or s["state"] != ("cancelled" if stopped else "complete")
        or s["load"] != "sample"
        or "beRunTime" in row["fields"]
        and s.get("arithmetic") != driver.ARITHMETIC
        or "failure" in s
        or "rejected" in s
        or summary["closed"] is not True
        or summary["exitSent"] is not True
        or summary["integrity"]["storage"] != "contiguous"
        or summary["integrity"]["metadata"] != "consistent"
        or type(started) is not bool
        or not started
        and not stopped
        or len(items) != program["channels"]
        or any(n.metadata.get("实验方案") != row or n.metadata["样品采集核查"] != trace for n, _ in items)
    ):
        raise ValueError("BE 记录或退出证据未确认")
    ratio = trace["ratio"]
    f = audit["operationalPlan"]["fields"]
    plans = sample_be.compile_stages(f, ratio, budget=program["guardPoints"] * program["group"])
    sample_be.checked(program, envelope, calibrated=plans, ratio=ratio)
    _packets(trace, plans, started)
    (coeff,) = [r for r in trace["calibration"]["rows"] if r["channel"] == 1 and r["span"] == 10.0]
    startup = sample_be.startup(plans, ratio)
    observed = reading(bytes.fromhex(s["startup_raw_hex"]), coeff)
    tolerance = envelope["startupToleranceV"]
    if (
        trace["connection_check"] != dict(observed, target_V=startup, tolerance_V=tolerance, passed=True)
        or not envelope["minPotentialV"] <= observed["potential_V"] <= envelope["maxPotentialV"]
        or abs(observed["potential_V"] - startup) > tolerance
    ):
        raise ValueError("电解启动电位与核准条件不符")
    area = float(row["area"]) if str(row.get("area", "")).strip() else None
    offset = audit["referenceOffsetV"]
    bg = 0.0
    taken = conversions = windows = 0
    hit = None
    active = None
    for j, (name, (_, x, y, _)) in enumerate(items):
        pre = j + 1 < len(items)
        plan = plans.pre if pre else plans.main
        spec = driver.channel(plan, coeff, s.get("arithmetic"))
        timing = be_history.PRE if pre else sample_be.requested_clock(f)
        calc = driver.Reduction(spec, timing, envelope["maxCurrentA"], pre, bg, taken)
        phase = "pre" if pre else "main"
        width = spec.size * timing.group
        if (
            s[phase + "_received"] != len(x)
            or s[phase + "_V"] != timed_setpoint(plan, ratio)
            or s["pre_spec" if pre else "spec"] != json.loads(json.dumps(asdict(spec)))
            or name.metadata["每点字节数"] != width
            or name.metadata["每组读数"] != timing.group
            or name.metadata.get("正式电解运行时间 / s") != program.get("timeLimitS")
            or name.metadata["记录间隔 / s"] != timing.spacing
            or name.metadata["累积除数"] != spec.divider
            or not pre
            and (
                name.metadata["保护点数"] != program["guardPoints"]
                or name.metadata.get("结束方式") != record_quality.be_ending(program)
            )
            or not pre
            and not started
            and len(x)
        ):
            raise ValueError("BE 电位、记录间隔或校准信息不一致")
        labels = be_sample.labels(timing, program["automatic"], bool(j), area, offset)
        data = (raw for block in sample_bytes.word_blocks(name, len(x), width) for raw in block)
        columns = [x, y, *[name.source[k] for k in labels]]
        for i, raw in enumerate(data):
            if hit:
                raise ValueError("BE 截止后仍有主段数据")
            for pos in range(0, width, spec.size):
                pt = calc.feed(raw[pos : pos + spec.size].tobytes())
            elapsed = float(name.source["主机收到时间 / s"][i])
            if (
                not np.isfinite(elapsed)
                or elapsed < 0
                or any(
                    col[i] != value
                    for col, value in zip(
                        columns, be_sample.row(pt, elapsed, program, timing, area, offset), strict=True
                    )
                )
            ):
                raise ValueError("BE 原码与电流、时间或电量不符")
            hit = driver.endpoint(program, pt)
        windows += len(x)
        conversions += len(x) * timing.group
        if pre == (not started):
            active = calc
        if pre and "pre_stop" in s:
            bg, taken = calc.storage.residual()
            if (
                len(x) != program["prePoints"]
                or s["background_A"] != bg
                or s["background_count"] != taken
            ):
                raise ValueError("预电解残余电流或主段启动点数不符")
    if (
        s["received"] != windows
        or s["windows"] != windows
        or s.get("endpoint") != hit
        or bool(hit) == stopped
        or (
            hit
            and (
                hit["reasons"] != name.metadata["截止原因"]
                or hit.get("elapsed_s") != name.metadata.get("截止累计时间 / s")
                or hit["charge_C"] != name.metadata["截止电量 / C"]
                or hit["ratio_pct"] != name.metadata["截止电流比 / %"]
            )
        )
    ):
        raise ValueError("BE 主段时间、电流比或电量不能证明截止")
    if not started and "pre_stop" in s:
        if "stop" in trace or s["conversions"] != conversions:
            raise ValueError("BE 段间中止依据冲突")
        return
    stop = trace["stop"]
    tail = trailer.inspect(stop)
    prefix = bytes.fromhex(s.get("window_prefix_hex", ""))
    size = active.spec.size
    if (
        tail.tail != trailer.MARKER
        or tail.marker != len(trailer.MARKER)
        or tail.excess
        or not stopped
        and (prefix or tail.interrupted)
        or s.get("partial_hex", "") != tail.interrupted.hex()
        or s.get("partial_bytes", 0) != len(tail.interrupted)
        or len(tail.interrupted) >= size
        or len(prefix) % size
        or len(prefix) >= size * active.storage.timing.group
        or s["conversions"] != conversions + len(prefix) // size
    ):
        raise ValueError("BE 中断片段、停止标记或转换计数不一致")
    trailer.check_be_handoff(stop, cancelled_fragment=tail.interrupted)
    for i in range(0, len(prefix), size):
        if active.feed(prefix[i : i + size]) is not None:
            raise ValueError("BE 半窗混入完整点")
