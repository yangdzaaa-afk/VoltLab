"""Independently reconstruct dual ADC windows, electrode settings and command sequence."""

from dataclasses import asdict, replace
from types import SimpleNamespace

from voltlab.acquisition import sample_impedance as driver
from voltlab.acquisition.checks import (
    fixed_phase,
    frequency,
    imp_range,
    impedance_bias,
    lockin,
    quiet,
    spectral,
)
from voltlab.acquisition.checks.impt_buffer import Tail
from voltlab.acquisition.ocpt_run import _packet
from voltlab.acquisition.sample_route import LocalBinding, LocalProfile
from voltlab.acquisition.trailer import check_phase_stop
from voltlab.experiments import sample_route
from voltlab.workflow.impedance_clock import same, timed_audit
from voltlab.workflow.impedance_sample import ARRIVAL, Spectrum
from voltlab.workflow.incoming import measurement
from voltlab.workflow.storage import window_log


def _wave(plan, spec, trace, legacy):
    if not spectral.needs_wave(plan):
        return ()
    info = trace.get("wave")
    if legacy:
        frequency.validate_wave(info)
        return () if info["previous"] == lockin.WAVE_ID else lockin.tables()
    wave = lockin.bound_wave(
        plan.amplitude_mv, trace["calibration"], spec.limits.headroom, fixed=plan.method != "IMP"
    )
    if not isinstance(info, dict):
        raise ValueError("缺少低频输出波形核查")
    previous, replies = info.get("previous"), info.get("replies")
    key = wave.drive.identifier
    if (
        type(previous) is not int
        or not 0 <= previous <= 65535
        or not isinstance(replies, list)
        or len(replies) != len(wave.tables)
        or any(type(x) is not int or not 0 <= x < 256 for x in replies)
        or not same(
            info,
            dict(previous=previous, replies=replies, selected=key, verified=key, **wave.verification()),
        )
    ):
        raise ValueError("低频输出波形与本机标定不一致")
    # Even a stopped sweep with accepted points must have completed the
    # required upload and checked its ID before enabling the external relay.
    tx = [s for s in trace["steps"] if s["slot"] in (67, 23, 2)]
    expected = [lockin.WAVE_QUERY, *(header for header, _ in wave.tables), lockin.WAVE_QUERY, _packet(2)]
    if [s["request_hex"] for s in tx] != [x.hex() for x in expected] or [
        s.get("table_bytes") for s in tx[1:-2]
    ] != [len(data) for _, data in wave.tables]:
        raise ValueError("低频输出波形写入或回读顺序不符")
    return wave.tables


def _commands(plan, setup, ratio, trace, spec, codes, count, tables):
    for slot, values in ((1, ()), (93, (0,)), (94, (0,)), (95, (0,)), (92, (1,)), (91, (1,))):
        yield _packet(slot, *values)
    for packet, _ in setup:
        yield packet
        if packet == lockin.WAVE_QUERY and tables:
            for header, _ in tables:
                yield header
            yield lockin.WAVE_QUERY
    if plan.method != "IMP" and plan.phase:
        yield from _phase_commands(plan, ratio, trace["series"]["phase_changes"], codes)
        yield from (packet for packet, _ in plan.finish(count))
        return
    repeats = ()
    if plan.method == "IMP" and plan.automatic:
        evidence = trace["series"]["autorange"]
        repeats = evidence.get("repeats", ())
        feedback = imp_range.Feedback(spec, spec.current_limit, legacy="revision" not in evidence)
        for j, raw in enumerate(evidence["pilots"], 1):
            for packet, _ in imp_range.probe_steps(plan, feedback.code, ratio):
                yield packet
            feedback.probe(bytes.fromhex(raw), j)
        if plan.tones[0].integrated:
            for packet, _ in imp_range.probe_steps(plan, feedback.code, ratio):
                yield packet
        else:
            yield plan.tones[0].request(plan.amplitude_mv)
    shifts = iter(_fixed_changes(trace["series"])) if plan.method != "IMP" and codes else iter(())
    change = next(shifts, None)
    for j, x in enumerate(plan.positions()):
        if j == count:
            break
        repeated = False
        for retry in repeats:
            if retry["index"] == j + 1:
                for packet, _ in plan.steps(j, x, ratio, code=retry["code"], retry=repeated):
                    yield packet
                repeated = True
        if plan.method != "IMP" and codes:
            # Emit the DC step exactly once, even if the gain changes
            # repeatedly or finishes on the original code.
            if change and change["window"] == j + 1:
                if j and plan.method == "IMPE":
                    yield next(plan.steps(j, x, ratio))[0]
                while change and change["window"] == j + 1:
                    for packet, _ in plan.pilot_steps(x, ratio, change["initial"]):
                        yield packet
                    change = next(shifts, None)
                steps = replace(plan, range_code=codes[j]).steps(0, x, ratio)
            else:
                steps = replace(plan, range_code=codes[j]).steps(j, x, ratio)
        else:
            steps = (
                plan.steps(
                    j,
                    x,
                    ratio,
                    code=codes[j],
                    retry=repeated,
                    prior=codes[j - 1] if j else imp_range.FIRST,
                )
                if codes
                else plan.steps(j, x, ratio)
            )
        for packet, _ in steps:
            yield packet
    for packet, _ in plan.finish(count):
        yield packet


def _fixed_changes(series):
    if "fixed_downshift" in series:
        if "fixed_changes" in series:
            raise ValueError("定频阻抗存在两套换档记录")
        return [series["fixed_downshift"]]
    changes = series.get("fixed_changes", [])
    if type(changes) not in (list, window_log.Rows) or "fixed_changes" in series and not changes:
        raise ValueError("定频阻抗换档列表无效")
    return changes


def _fixed_codecs(plan, spec, series, count, state, frames):
    changes = _fixed_changes(series)
    if not plan.automatic:
        if changes or "range_code" in series:
            raise ValueError("固定灵敏度出现意外的换档记录")
        return [spec] * count
    active = spectral.FixedRange(spec)
    active.changes = Tail()
    codecs = []
    pending = iter(changes)
    change = next(pending, None)
    saved = iter(frames)
    for at in range(1, count + 1 + int(state == "stopped")):
        while change is not None:
            if type(change) is not dict or type(change.get("window")) is not int:
                raise ValueError("定频阻抗换档位置无效")
            if change["window"] != at:
                break
            pilot = change.get("pilot_hex")
            if (
                type(pilot) is not str
                or len(pilot) != 16
                or not active.changed(at, bytes.fromhex(pilot))
                or not same(change, active.change)
            ):
                raise ValueError("定频阻抗的换档试读与量程不符")
            change = next(pending, None)
        if at > count:
            break
        event = series["timed_windows"][at - 1] if plan.method == "IMPT" else None
        if event is not None and not event["stored"]:
            pilot = bytes.fromhex(event["raw_hex"][:16])
        else:
            pilot = next(saved, b"")[:8]
        if active.changed(at, pilot):
            raise ValueError("定频阻抗尚未完成本窗的换档试读")
        codecs.append(active.spec)
    if change is not None or len(changes) != len(active.changes) or not codecs:
        raise ValueError("定频阻抗换档次序无效")
    if series["range_code"] != codecs[-1].code:
        raise ValueError("定频阻抗末窗量程不符")
    return codecs


def _phase_codecs(plan, spec, series, count, state, frames):
    """Recompute every range decision from the actual, ordered phase replies."""
    changes = series.get("phase_changes")
    if (
        type(changes) not in (list, window_log.Rows)
        or "fixed_changes" in series
        or "fixed_downshift" in series
    ):
        raise ValueError("相位窗重测记录无效")
    selection = fixed_phase.Selection(plan, spec)
    selection.changes = Tail()
    gains = {}
    saved = iter(frames)
    codecs = []
    pending = series.get("phase_abort")
    for at in range(1, count + 1 + int(state == "stopped" and count < plan.count)):
        selection.begin(at)
        while len(selection.changes) < len(changes):
            item = changes[len(selection.changes)]
            if type(item) is not dict or type(item.get("window")) is not int:
                raise ValueError("相位窗重测位置无效")
            if item["window"] != at:
                break
            raw = item.get("raw_hex")
            if (
                type(raw) is not str
                or len(raw) != 2 * lockin.LENGTH
                or not selection.changed(bytes.fromhex(raw))
                or not same(item, selection.changes[-1])
            ):
                raise ValueError("相位积分重测与实际量程不符")
        if at > count:
            if pending is not None:
                if selection.spec.code != pending["code"]:
                    raise ValueError("等待中止时的相位量程不符")
                codecs.append(selection.spec)
            break
        event = series["timed_windows"][at - 1] if plan.method == "IMPT" else None
        raw = bytes.fromhex(event["raw_hex"]) if event and not event["stored"] else next(saved, b"")
        if selection.changed(raw):
            raise ValueError("相位窗尚需重测，不能作为最终结果")
        key = (selection.spec.prior, selection.spec.code)
        codecs.append(gains.setdefault(key, selection.spec))
    if (
        not count
        or len(selection.changes) != len(changes)
        or series.get("range_code") != codecs[count - 1].code
        or series.get("phase_prior") != codecs[count - 1].prior
    ):
        raise ValueError("相位接收时钟或末窗灵敏度与原码不符")
    return codecs


def _phase_commands(plan, ratio, changes, codecs):
    changes = iter(changes)
    retry = next(changes, None)
    for j, (spec, x) in enumerate(zip(codecs, plan.positions())):
        yield from (packet for packet, _ in fixed_phase.prefix(plan, j, x, ratio))
        while retry is not None and retry["window"] == j + 1:
            code = retry["initial"] if plan.automatic else plan.range_code
            yield from (
                packet for packet, _ in fixed_phase.integrate(plan, x, ratio, spec.receiver, code)
            )
            retry = next(changes, None)
        yield from (
            packet for packet, _ in fixed_phase.integrate(plan, x, ratio, spec.receiver, spec.code)
        )
    if retry is not None:
        raise ValueError("相位重测次数超出结尾")


def _rebuild(plan, program, audit, spec, items, series, state):
    name = items[0][0]
    frames = name.frames
    out = Spectrum(plan, program, audit)
    codes = []
    if plan.method != "IMP":
        n = len(series["timed_windows"]) if out.timed else len(frames)
        if plan.phase:
            codes = _phase_codecs(plan, spec, series, n, state, frames)
            codecs = codes[:n]
        else:
            codecs = _fixed_codecs(plan, spec, series, n, state, frames)
            if plan.automatic:
                codes = [codec.code for codec in codecs]
    if out.timed:
        md = dict(name.metadata, 定时窗核查=series["timed_windows"], 定时结束=series.get("timed_end"))
        # The read-only input is hashed and decoded in the audit pass. Keep
        # that exact frame view; replaying through append() would accumulate a
        # second private copy of every ADC pair until the final point.
        out.compound.frames = frames
        timed_audit(md, plan, spec, frames, state, False, codecs=codecs, on_store=out.compound.reading)
        count = len(series["timed_windows"])
    else:
        elapsed = name.source[ARRIVAL]
        if plan.method == "IMP" and plan.automatic:
            spectra = imp_range.restore(
                spec,
                series["autorange"],
                frames,
                spec.current_limit,
                stopped=state == "stopped",
                pending_phase=series.get("phase_abort", {}).get("code"),
            )
            for j, (raw, pt) in enumerate(zip(frames, spectra, strict=True)):
                match = next(
                    (
                        c
                        for c in range(1, imp_range.MAX_CODE + 1)
                        if imp_range.sensitivity(c) == pt.auxiliary[3]
                    ),
                    None,
                )
                if match is None:
                    raise ValueError("原码复算未找到对应阻抗量程")
                tone = plan.clock(j, codes[-1] if codes else imp_range.FIRST)
                codes.append(match)
                out.compound.append(j, next(out.axis), (pt, ()), raw, elapsed[j], tone=tone)
            if (
                plan.adaptive
                and state == "complete"
                and series.get("last_frequency_Hz") != tone.frequency
            ):
                raise ValueError("结束频率和工频同步记录不符")
            if codes[-1] != series.get("range_code"):
                raise ValueError("末窗自动量程码与原始窗不符")
        elif plan.method != "IMP" and plan.phase:
            for i, raw in enumerate(frames):
                out.compound.append(i, next(out.axis), codes[i].sample(raw, i + 1), raw, elapsed[i])
        elif codes:
            for i, raw in enumerate(frames):
                out.append(spec, dict(range_code=codes[i]), raw, elapsed[i])
        else:
            for i, raw in enumerate(frames):
                out.append(spec, series, raw, elapsed[i])
        count = len(frames)
    if not out.matches(items):
        raise ValueError("原始窗复算与频点、时钟或复阻抗分量不符")
    return codes, count


def _phase_boundary(trace, plan, state, count):
    series = trace["series"]
    steps = trace["steps"]
    interrupted = [i for i, step in enumerate(steps) if "phase_interrupted" in step]
    if not interrupted and "phase_abort" not in series and "stop" not in trace:
        return None
    info = series.get("phase_abort")
    if (
        (plan.method != "IMP" and not plan.phase)
        or state != "stopped"
        or count >= plan.count
        or not isinstance(info, dict)
        or type(info.get("code")) is not int
        or info.get("index") != count + 1
        or info.get("probe") is not False
        or info.get("release_ms") != 100
        or plan.method == "IMP"
        and not plan.tones[count].integrated
        or (
            not plan.automatic
            and info["code"]
            != (plan.code_for(plan.tones[count]) if plan.method == "IMP" else plan.range_code)
        )
    ):
        raise ValueError("阻抗中止的频点、量程或退出等待不符")
    index = len(steps) - len(plan.finish(count + 1)) - 1
    if index < 4 or interrupted != [index]:
        raise ValueError("阻抗中止未紧接在等待的相位窗之后")
    step = steps[index]
    if (
        step.get("slot") != 53
        or step.get("phase_interrupted") is not True
        or step.get("body_started") is not True
        or step.get("bytes") != 0
        or step.get("chunks") != 0
        or any(k in step for k in ("first_ms", "partial_hex", "extra_bytes"))
    ):
        raise ValueError("中止的阻抗积分已收到原码或边界不符")
    check_phase_stop(trace.get("stop"))
    return info["code"]


def verify(plan, program, audit, items, envelope, summary, state):
    row = audit["inputPlan"]
    name = items[0][0]
    trace = window_log.expand(name.metadata, plan)
    series = trace["series"]
    binding = LocalBinding(LocalProfile(**trace["sample_profile"]))
    count = len(name.frames)
    complete = state == "complete"
    if (
        trace.get("source") != "sample-usb"
        or trace.get("envelope") != envelope
        or trace.get("opened") is not True
        or trace.get("closed") is not True
        or trace.get("exit_sequence") != "sent"
        or trace["firmware"]["version"] != "22.02"
        or trace["firmware"]["revision"] != "2022-10-11"
        or sample_route.checked(binding, row, program) != envelope
        or series.get("external") is not True
        or series.get("internal") is not False
        or series.get("load") != "sample"
        or series.get("external_route") != {"slot": 2, "wait_ms": 17}
        or series.get("state") != ("complete" if complete else "cancelled")
        or any(k in series for k in ("failed_transaction", "rejected", "timed_unaccepted"))
        or series.get("received") != count
        or count != summary["points"]
        or not (1 if state == "stopped" else 2) <= count <= plan.count
        or complete
        and not program["variable"]
        and not program.get("adaptiveGrid")
        and count != plan.count
        or summary["closed"] is not True
        or summary["exitSent"] is not True
        or summary["integrity"]["storage"] != "contiguous"
        or summary["integrity"]["metadata"] != "consistent"
    ):
        raise ValueError("阻抗原始记录的接线、点数或退出证据不全")
    for n, (_, x, _, _) in items:
        meta = n.metadata
        if (
            meta.get("实验方案") != row
            or meta.get("测量条件") != measurement(SimpleNamespace(design=row))
            or meta.get("输入方案标度审核") != audit
            or meta.get("原码来源") != "sample-usb"
            or meta.get("有效点数") != len(x)
            or len(x) != count
            or meta.get("交流有效值 / mV") != program["amplitudeMV"]
            or plan.method == "IMP"
            and plan.banded
            and (
                meta.get("分段灵敏度 / (A/V)") != [10.0**-c for c in plan.range_code]
                or "请求灵敏度 / (A/V)" in meta
            )
            or meta.get("低频积分工频 / Hz") != program.get("lineFrequencyHz")
            or meta.get("同步前计划频率 / Hz") != program.get("nominalFrequencyHz")
        ):
            raise ValueError("阻抗通道或输入方案不一致")
    rows, ratio = trace["calibration"]["rows"], trace["ratio"]
    spec, setup, applied = driver.parameters(plan, program, rows, ratio, envelope)
    seconds = program.get("quietSeconds", 0)
    quiet.verify(
        trace.get("quiet"),
        seconds,
        driver.Hold(plan.method, spec.adc_zero, spec.adc_gain),
        spec.current_limit,
    )
    reads = [s for s in trace["steps"] if s.get("slot") == 7 and not s.get("bias_read")]
    if seconds:
        if (
            trace.get("quiet_setpoint_V") != applied[0]
            or len(reads) != 1
            or reads[0].get("request_hex") != quiet.CURRENT.hex()
            or reads[0].get("repeat", 1) != trace["quiet"]["count"]
        ):
            raise ValueError("阻抗静置电位或电流监测次数不符")
    elif reads or "quiet_setpoint_V" in trace:
        raise ValueError("阻抗记录含有计划外的静置请求")
    check = driver.startup(bytes.fromhex(series["startup_raw_hex"]), rows[0], applied[0], envelope)
    expected = asdict(spec)
    if not expected.get("manual_codes"):
        expected.pop("manual_codes", None)
    if (
        plan.method == "IMP"
        and "averaging" not in series["spec"]
        and plan.averaging == frequency.Averaging()
    ):
        expected.pop("averaging")
    elif plan.method == "IMP":
        expected["averaging"] = plan.averaging.recorded(plan.low)
    legacy = plan.method == "IMP" and "excitationBands" not in program
    if legacy:
        if plan.amplitude_mv != 5 and not (plan.amplitude_mv == 2 and plan.low >= 100):
            raise ValueError("旧记录不支持该扫频幅值")
        expected.pop("amplitude_mv")
    elif plan.method == "IMP" and not same(program["excitationBands"], plan.excitation_bands()):
        raise ValueError("实际激励与扫频设置不符")
    tables = _wave(plan, spec, trace, legacy)
    if (
        plan.method == "IMP"
        and plan.range_code == 4
        and "lineHz" not in row["fields"]
        and "line_hz" not in series["spec"]
    ):
        # Historical fixed and pilot records have no synchronized windows.
        expected.pop("line_hz")
    if (
        not same(expected, series["spec"])
        or not same(plan.verification(ratio), trace["dac"])
        or applied != trace["dc_values_V"]
        or not check["passed"]
        or not same(trace["connection_check"], check)
    ):
        raise ValueError("阻抗标定、电位字或启动读数复算不符")
    previous = -1
    for t in name.source[ARRIVAL]:
        if t < 0 or t <= previous:
            raise ValueError("阻抗接收时间不连续")
        previous = t
    phase_count = len(series["timed_windows"]) if plan.method == "IMPT" else count
    phase_code = _phase_boundary(trace, plan, state, phase_count)
    codes, n = _rebuild(plan, program, audit, spec, items, series, state)
    if phase_code is not None:
        # The last request is real, but it produced no measurement.
        n += 1
        if plan.method == "IMP" and plan.automatic:
            codes.append(phase_code)
    steps = trace["steps"]
    if [s.get("slot") for s in steps[:4]] != [112, 112, 112, 63] or any(
        s.get("complete") is not True for s in steps
    ):
        raise ValueError("阻抗请求未完整退出")
    if complete or phase_code is not None:
        ordinary = impedance_bias.original_steps(plan, program, trace, spec.current_limit)
        for packet, step in zip(
            _commands(plan, setup, ratio, trace, spec, codes, n, tables), ordinary, strict=True
        ):
            if step.get("request_hex") != packet.hex() or step.get("slot") != packet[0]:
                raise ValueError("阻抗请求与实际频点或偏置参数不符")
    else:
        if plan.method == "IMP" and plan.automatic:
            for retry in series["autorange"].get("repeats", ()):
                n = max(n, retry["index"])
        suffix = [k.hex() for k, _ in plan.finish(n)]
        for _ in impedance_bias.original_steps(
            plan, program, trace, spec.current_limit, exit_at=len(steps) - len(suffix)
        ):
            pass
        if [s.get("request_hex") for s in steps[-len(suffix) :]] != suffix:
            raise ValueError("阻抗停止后缺少对应的退出序列")
