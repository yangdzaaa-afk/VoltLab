"""Exercise signed sample input through the actual desktop controllers, without a port."""

import numpy as np
import pytest

from tests.desktop.sample_current_peer import experiment, transcript
from tests.desktop.test_device_sequence import api as api
from tests.desktop.test_device_sequence import confirmed, finished, next_, ok
from tests.desktop.test_sample_sequence import sample as sample
from voltlab.experiments import sample_route
from voltlab.workflow import sessions, worklist


def launch(api, row, fault=None):
    replay = transcript(row, fault)
    api._capture.sample_binding = replay
    check = ok(api, "instrumentPlanReview", dict(row=row, scope="sample"))
    assert replay.wire.at == 0
    body = dict(token=check["token"], port="COM3", scope="sample", confirmed=True, paper={})
    if check.get("ending") == "cp-potential":
        body["acceptVariableEndpoint"] = True
    return replay, check, body


@pytest.mark.parametrize(
    "tech,fields,n,factor,dt",
    [
        ("istep", dict(dt="1", currents="0.12:100000,-0.08:100000", cycles="1"), 100000, 2, 2.0),
        ("cp", dict(dt="1", cathTime="100000", anTime="20000", lowT="0", highT="0"), 60000, 2, 2.0),
        ("cpcr", dict(dt=".00001", rate=".005"), 62500, 256, 0.00256),
    ],
)
def test_clock_extension_requires_explicit_selection(tech, fields, n, factor, dt):
    from voltlab.experiments.native_program import describe

    row = experiment(tech, **fields)
    coeff = dict(channel=1, span=2.5, zero=0.0, gain=1.0)
    initial = describe(row, coeff=coeff)
    assert initial["clockPolicy"] == "exact" and initial["intervalFactor"] == factor
    assert any("不会启动" in note for note in initial["notes"])
    with pytest.raises(ValueError, match="延长采样间隔"):
        sample_route.resolve(row)
    del row["fields"]["clockPolicy"]
    # Legacy ISTEP's reduced buffer would have exceeded even a 32 s clock.
    with pytest.raises(ValueError, match="超过 32 s" if tech == "istep" else "延长采样间隔"):
        sample_route.resolve(row)
    row["fields"]["clockPolicy"] = "native"
    p, summary, _ = sample_route.resolve(row)
    assert summary["points"] == p.timing.count == n
    preview = describe(row, coeff=coeff)
    assert preview["clockPolicy"] == "native" and preview["intervalFactor"] == factor
    assert preview["requestedIntervalS"] == summary["requestedInterval"] == float(fields["dt"])
    assert preview["intervalS"] == summary["interval"]
    assert initial["bodySha256"] == preview["bodySha256"]
    assert summary["intervalFactor"] == factor and summary["interval"] == pytest.approx(dt)
    assert row["fields"]["dt"] == fields["dt"]


def test_clock_auto_retains_exposure_and_transfer_checks():
    with pytest.raises(ValueError, match="完整采样"):
        sample_route.resolve(experiment("istep", clockPolicy="native", currents="1:100000,1:1", dt="1"))
    with pytest.raises(ValueError, match="完整采样"):
        sample_route.resolve(experiment("cpcr", clockPolicy="native", dt=".00001", rate=".004"))
    # 21.02 returns 39999 points despite a mathematical count of 40000.
    with pytest.raises(ValueError, match="完整采样"):
        sample_route.resolve(experiment("cpcr", clockPolicy="native", dt=".00001", rate=".00390625"))
    for tech in ("cp", "cpcr"):
        row = experiment(tech, clockPolicy="native", dt=".00001")
        with pytest.raises(ValueError, match="快速缓存"):
            sample_route.resolve(row)


@pytest.mark.parametrize("tech", ["cp", "cpcr", "istep"])
def test_editor_signed_current(api, tech, monkeypatch):
    from voltlab.desktop.controllers import capture

    monkeypatch.setattr(capture, "candidates", lambda: ["COM8"])
    row = experiment(tech)
    binding, offer, body = launch(api, row)
    assert float(offer["raw"]["el"]) == -0.1
    assert float(offer["raw"]["eh"]) == 0.1
    plan, program, _ = sample_route.resolve(row)
    launch_result = ok(api, "instrumentPlanStart", dict(body, port="COM8"))
    run = api._session
    run.thread.join(7)
    assert not run.thread.is_alive()
    assert run.state == "complete", (run.error, run.trace.get("stop"), binding.wire.at)
    info = ok(api, "end", dict(record=launch_result["record"]))
    assert info["points"] == program["points"]
    assert binding.wire.at == len(binding.wire.events)
    items, settings, state = sessions.load(run.path)
    assert state == "complete" and settings["conditionsFrom"] == row
    name, (kind, _, y, _) = items[0]
    assert kind == "V" and name.technique == plan.method
    assert np.array_equal(name.source["方案折算电位 / V vs. RHE"], y + 0.3)
    assert np.array_equal(name.source["设定电流密度 / (mA/cm²)"], name.source["设定电流 / mA"] * 4)
    assert name.metadata["样品采集核查"]["series"]["request_hex"] == binding.wire.primary.hex()
    if tech == "cp":
        assert len(y) == 30 and name.source["设定电流 / mA"][0] == -0.05
        assert name.source["设定电流 / mA"][-1] == 0.04
        second, (other, _, i, _) = items[1]
        assert other == "t" and len(i) == 6 and i[0] < 0 < i[-1]
        assert np.array_equal(second.source["方案折算电流密度 / (mA/cm²)"], i * 4000)
        assert second.source["接收序号"].tolist() == [21, 22, 33, 34, 35, 36]
    else:
        assert len(items) == 1 and len(y) == program["points"]


def test_current_programs_in_sequence(api, sample):
    wires, rows = sample
    rows[:] = [experiment(k) for k in ("cp", "cpcr", "istep")]
    g = ok(api, "deviceQueueReview", dict(title="constant current", samples=rows))
    permit = confirmed(api, g)
    for j in range(3):
        started = next_(api, permit)
        _, result = finished(api, permit, started)
        assert result["state"] == ("complete" if j == 2 else "running"), (
            result,
            api._session.error if api._session else "",
            worklist.load(g["key"])["steps"][j].get("error"),
        )
    assert len(wires) == 3
    for s in worklist.load(g["key"])["steps"]:
        assert s["state"] == "complete" and s["kind"] == "V"
        items, _, state = sessions.load(worklist.record_path(s))
        assert state == "complete" and sum(len(d[1]) for _, d in items) == s["count"]


@pytest.mark.parametrize(
    "sample", ["stop", "exit", "overvoltage", "wrong-tag", "terminal", "partial"], indirect=True
)
def test_invalid_or_stopped_cp_never_launches_next(api, sample, request):
    from time import monotonic, sleep

    fault = request.node.callspec.params["sample"]
    wires, rows = sample
    rows[:] = [experiment(), experiment("cpcr")]
    g = ok(api, "deviceQueueReview", dict(title="stop", samples=rows))
    p = confirmed(api, g)
    started = next_(api, p)
    run = api._session
    if fault == "stop":
        deadline = monotonic() + 4
        while not wires and monotonic() < deadline:
            sleep(0.01)
        assert wires and wires[0].ready.wait(5)
        run.request_stop()
    _, result = finished(api, p, started)
    assert len(wires) == 1 and result["state"] != "running"
    assert not api.call("deviceQueueAdvance", p)["ok"]
    items, _, state = sessions.load(run.path)
    assert state == ("stopped" if fault == "stop" else "incomplete"), run.error
    series = items[0][0].metadata["样品采集核查"]["series"]
    if fault == "partial":
        assert len(series["partial_hex"]) == 4 and "超时" in run.error
        assert "超时" in series["failure"]["message"] and "收尾" in run.trace["exit_error"]
        assert "退出未确认" in run.error and run.trace["exit_sequence"] == "pending"
    if fault in ("overvoltage", "wrong-tag"):
        assert series["rejected"]["raw_hex"] == wires[0].words[4].hex()
    if fault == "terminal":
        assert series["terminal_hex"] == "63"
    assert len(items[0][1][1]) == (30 if fault == "exit" else 4)


@pytest.mark.parametrize("sample", [None, "hold-tag"], indirect=True)
def test_variable_cp_requires_endpoint_and_actual_switches(api, sample):
    wires, rows = sample
    rows[:] = [experiment(switch="potential")]
    g = ok(api, "deviceQueueReview", dict(title="switch", samples=rows))
    payload = dict(
        key=g["key"], port=g["port"], firstScope="sample", confirmed=True, recoveryConfirmed=False
    )
    assert not api.call("deviceQueueConfirm", payload)["ok"] and not wires
    p = ok(api, "deviceQueueConfirm", dict(payload, acceptPotentialEndpoint=True))
    started = next_(api, p)
    run = api._session
    _, result = finished(api, p, started)
    assert result["state"] == "complete", (run.error, result)
    items, _, state = sessions.load(run.path)
    assert state == "complete" and [len(d[1]) for _, d in items] == [10, 6]
    ep = items[0][0].metadata["样品采集核查"]["series"]["endpoint"]
    assert ep["segments"] == [5, 5]
    assert ep["holdTransitions"] == ([1, 2] if wires[0].fault == "hold-tag" else [])
    quality = sessions.describe(run.path)
    assert quality["integrity"]["plan"] == "variable" and quality["points"] == 16
    assert quality["expected"] is None


def test_single_hold_is_one_reading_not_a_missing_or_doubled_curve(api, sample):
    _, rows = sample
    rows[:] = [experiment(lowT=".05", highT="0")]
    g = ok(api, "deviceQueueReview", dict(title="one", samples=rows))
    p = confirmed(api, g)
    started = next_(api, p)
    run = api._session
    _, result = finished(api, p, started)
    assert result["state"] == "complete", (run.error, result)
    step = worklist.load(g["key"])["steps"][0]
    assert step["points"] == 31
    raw, _, _ = sessions.load(run.path, raw_sample_channels=True)
    assert [len(d[1]) for _, d in raw] == [30, 1]
    items, _, _ = sessions.load(run.path)
    assert len(items) == 1 and len(items[0][1][1]) == 30
    point = items[0][0].metadata["单独读数"]
    assert point["接收序号"] == 21
    assert point["电流 / A"] == raw[1][1][2][0]
    assert point["原码字节 1–5 / LE"] == raw[1][0].source["原码字节 1–5 / LE"][0]


def test_current_limits_are_not_fixture_defaults(api):
    row = experiment(current="-6", anodic="4", el="-0.5", eh="1.2")
    _, program, _ = sample_route.resolve(row)
    assert program["levels"][0]["requestedMA"] == -1.5
    assert program["levels"][1]["requestedMA"] == 1
    # A rejected request must not consume a byte of this otherwise valid peer.
    replay = transcript(experiment())
    api._capture.sample_binding = replay
    answer = api.call("instrumentPlanReview", dict(scope="sample", row=row))
    assert not answer["ok"] and "电位" in answer["error"]
    assert replay.wire.at == 0 and api._capture.plan_offer is None
    row = experiment(current="-6", anodic="4")
    answer = api.call("instrumentPlanReview", dict(scope="sample", row=row))
    assert not answer["ok"] and "电流" in answer["error"]
    assert replay.wire.at == 0 and api._capture.plan_offer is None
    bad = experiment(current=".2", anodic="-.1")
    answer = api.call("instrumentPlanReview", dict(scope="sample", row=bad))
    assert not answer["ok"] and "阴极" in answer["error"]
    assert replay.wire.at == 0


def test_saved_raw_bytes_checked_before_advancing(api, sample):
    from copy import deepcopy

    from voltlab.workflow import sample_receipt

    _, rows = sample
    rows[:] = [experiment()]
    g = ok(api, "deviceQueueReview", dict(title="validation", samples=rows))
    p = confirmed(api, g)
    started = next_(api, p)
    _, result = finished(api, p, started)
    assert result["state"] == "complete"
    group = worklist.load(g["key"])
    s = group["steps"][0]
    file = worklist.record_path(s)
    original, options, state = sessions.load(file)
    summary = sessions.describe(file)
    for channel, column in [
        (0, "原码字节 1–5 / LE"),
        (1, "设定电位 / V"),
        (0, "接收序号"),
        (0, "设定电流密度 / (mA/cm²)"),
    ]:
        items = deepcopy(original)
        items[channel][0].source[column][0] += 1
        with pytest.raises(ValueError):
            sample_receipt.inspect(group, s, items, options, state, summary)
    for name, _ in original:
        name.metadata["样品采集核查"]["steps"][-1]["complete"] = False
    with pytest.raises(ValueError, match="标定"):
        sample_receipt.inspect(group, s, original, options, state, summary)


@pytest.mark.parametrize("sample", ["split-stop"], indirect=True)
def test_user_stop_between_cp_tag_and_adc_rechecked_on_disk(api, sample):
    from time import monotonic, sleep

    from voltlab.workflow import sample_receipt, sequence_receipt

    wires, rows = sample
    rows[:] = [experiment(), experiment("istep")]
    g = ok(api, "deviceQueueReview", dict(title="stop", samples=rows))
    p = confirmed(api, g)
    started = next_(api, p)
    run = api._session
    deadline = monotonic() + 5
    while not wires and monotonic() < deadline:
        sleep(0.01)
    assert wires and wires[0].ready.wait(5)
    run.request_stop()
    _, result = finished(api, p, started)
    assert result["state"] == "stopped", (run.error, result)
    group = worklist.load(g["key"])
    assert len(wires) == 1 and group["steps"][1]["state"] == "pending"
    s = group["steps"][0]
    file = worklist.record_path(s)
    items, opts, state = sequence_receipt.inspect(group, s, file)
    assert state == "stopped" and [len(d[1]) for _, d in items] == [4, 0]
    series = items[0][0].metadata["样品采集核查"]["series"]
    assert series["partial_hex"] == "00" and len(series["undelivered_hex"]) == 10
    for name, _ in items:
        name.metadata["样品采集核查"]["series"]["undelivered_hex"] = "00" * 5
    with pytest.raises(ValueError, match="未交付"):
        sample_receipt.inspect(group, s, items, opts, state, sessions.describe(file))


@pytest.mark.parametrize(
    "tech,points,hold",
    [
        ("cp", 0, True),
        ("cp", 1, True),
        ("cp", 1, False),
        ("cp", 2, True),
        ("cpcr", 1, False),
        ("istep", 1, False),
        ("long-istep", 1, False),
    ],
)
def test_early_current_stop(api, sample, monkeypatch, tech, points, hold):
    from threading import Event

    from tests.desktop import sample_current_peer as peer
    from voltlab.desktop.controllers import history
    from voltlab.workflow import sequence_receipt

    wires, rows = sample
    args = (
        dict(switch="potential", lowT=".1" if hold else "0", highT=".2" if hold else "0")
        if tech == "cp"
        else {}
    )
    row = (
        experiment("istep", clockPolicy="native", currents=".12:100000,-.08:100000", dt="1", cycles="1")
        if tech == "long-istep"
        else experiment(tech, **args)
    )
    rows[:] = [row, experiment("istep")]
    ready = Event()

    def stop(row, fault):
        replay = transcript(row, "stop")
        wire = replay.wire
        if points == 2:
            del wire.words[:4]  # The first observation reaches the reversal threshold.
        wire.ready = ready
        peer.stop_before(wire, points)
        return replay

    monkeypatch.setattr(peer, "transcript", stop)
    g = ok(api, "deviceQueueReview", dict(title="hold", samples=rows))
    if tech == "cp":
        p = ok(
            api,
            "deviceQueueConfirm",
            dict(
                key=g["key"],
                port=g["port"],
                firstScope="sample",
                confirmed=True,
                recoveryConfirmed=False,
                acceptPotentialEndpoint=True,
            ),
        )
    else:
        p = confirmed(api, g)
    started = next_(api, p)
    run = api._session
    assert ready.wait(4), run.error
    run.request_stop()
    view, result = finished(api, p, started, stop=True)
    assert result["state"] == "stopped" and not result["error"], result
    stored = worklist.load(g["key"])
    first, later = stored["steps"]
    assert first["points"] == points and first["state"] == "stopped" and later["state"] == "pending"
    assert len(wires) == 1 and wires[0].at == len(wires[0].events) and run.trace["closed"]
    assert not api.call("deviceQueueAdvance", p)["ok"]
    if not points:
        assert not first["file"] and view["capture"]["adcEmpty"]
        assert run.path.with_suffix(".sample-usb.json").is_file()
        return
    path = worklist.record_path(first)
    items, _, state = sequence_receipt.inspect(stored, first, path)
    assert state == "stopped" and [len(d[1]) for _, d in items] == ([1, points - 1] if hold else [1])
    assert not path.with_suffix(".sample-usb.json").exists()
    if tech == "long-istep":
        assert items[0][1][1][0] == 2.0
        assert sessions.load(path, single_input=True)[1]["conditionsFrom"] == row
        assert items[0][0].metadata["采样间隔 / s"] == 2.0
        assert items[0][0].metadata["输入间隔 / s"] == 1.0
    restored = history._read(api, path, {})
    values = dict(restored["single"])
    assert restored["closed"] and restored["points"] == points
    assert values["恒流电位 · 原始电位 / V"] == items[0][1][2][0]
    assert values["恒流电位 · 方案折算电位 / V vs. RHE"] == pytest.approx(
        values["恒流电位 · 原始电位 / V"] + 0.3
    )
    if points == 2:
        assert values["保持电流 · 电流 / A"] == items[1][1][2][0]
        assert values["保持电流 · 接收序号"] == 2
    else:
        assert "保持电流 · 电流 / A" not in values


def cp_pair(**kw):
    return experiment(aux="on", lowT="0", highT="0", **kw)


@pytest.mark.parametrize("dt,mode,nbytes", [(".000625", 11, 6), (".001", 13, 7), (".05", 14, 9)])
def test_cp_pair_uses_calibrated_potential_and_preserves_both_adc_words(api, sample, dt, mode, nbytes):
    from voltlab.acquisition.decoders.paired_adc import VOLTAGE
    from voltlab.workflow import sample_bytes, sequence_receipt
    from voltlab.workflow.live_readout import LiveReadout

    wires, rows = sample
    rows[:] = [cp_pair(dt=dt, cathTime=str(20 * float(dt)), anTime=str(10 * float(dt)))]
    g = ok(api, "deviceQueueReview", dict(title="Two voltages", samples=rows))
    p = confirmed(api, g)
    _, r = finished(api, p, next_(api, p))
    assert r["state"] == "complete", (r, api._session.error)
    (wire,) = wires
    group = worklist.load(g["key"])
    step = group["steps"][0]
    items, opts, state = sequence_receipt.inspect(group, step, worklist.record_path(step))
    assert opts["conditionsFrom"] == rows[0] and state == "complete"
    [(name, (kind, x, y, _))] = items
    assert kind == "V" and len(x) == len(y) == 30
    assert name.metadata["采样模式"] == mode and name.metadata["每点字节数"] == nbytes
    assert sample_bytes._words(name, len(x), nbytes).tobytes() == b"".join(wire.words[:-1])
    assert wire.words[-1] == b"\x63" and wire.at == len(wire.events)
    assert name.source[VOLTAGE][-1] == pytest.approx(-260 * 10 / 32768, abs=1e-6)
    assert list(name.source["恒流段号"]) == [1] * 20 + [2] * 10
    assert y[0] == pytest.approx(-0.04, abs=0.0002) and y[-1] == pytest.approx(0.04, abs=0.0002)
    reading = LiveReadout("check").values(items, dict(method="CP", channel=0))
    assert reading["potential"]["rhe"] == pytest.approx(y[-1] + 0.3)
    assert reading["auxiliaryVoltage"]["value"] == name.source[VOLTAGE][-1]
    assert name.source["设定电流 / mA"][0] == -0.05


@pytest.mark.parametrize("sample", ["primary-trip", "wrong-tag", "terminal", "split-stop"], indirect=True)
def test_cp_pair_bad_prefix_or_split_cannot_launch_another_step(api, sample, request):
    from time import monotonic, sleep

    from voltlab.workflow import sequence_receipt

    wires, rows = sample
    fault = request.node.callspec.params["sample"]
    rows[:] = [cp_pair(), experiment("istep")]
    offer = ok(api, "deviceQueueReview", dict(title="CP stop", samples=rows))
    p = confirmed(api, offer)
    started = next_(api, p)
    run = api._session
    if fault == "split-stop":
        deadline = monotonic() + 4
        while not wires and monotonic() < deadline:
            sleep(0.01)
        assert wires and wires[0].ready.wait(4)
        run.request_stop()
    _, r = finished(api, p, started)
    (wire,) = wires
    assert run.trace["closed"] and wire.at == len(wire.events)
    assert r["state"] == "stopped" and not api.call("deviceQueueAdvance", p)["ok"]
    assert run.count == 4
    group = worklist.load(offer["key"])
    step = group["steps"][0]
    assert group["steps"][1]["state"] == "pending"
    if fault == "split-stop":
        assert not r["error"], r
        items, _, state = sequence_receipt.inspect(group, step, worklist.record_path(step))
        assert state == "stopped" and len(items[0][1][1]) == 4
        series = items[0][0].metadata["样品采集核查"]["series"]
        assert series["partial_hex"] == "00" and len(series["undelivered_hex"]) == 18
    else:
        assert sessions.load(run.path)[2] == "incomplete"
        if fault == "primary-trip":
            rejected = run.trace["series"]["rejected"]
            assert rejected["primary"] and rejected["raw_hex"] == wire.words[4].hex()
            assert "超出方案限值" in run.error


def test_cp_pair_rejects_conflicting_settings_and_missing_calibration(api, sample):
    from voltlab.acquisition.sample_current import parameters

    calls, _ = sample
    for row, reason in [
        (experiment(aux="on"), "保持"),
        (cp_pair(dt="0.0004"), "0.5 ms"),
        (cp_pair(dt=".0005"), "带宽"),
    ]:
        denied = api.call("instrumentPlanReview", dict(row=row, scope="sample"))
        assert not denied["ok"] and reason in denied["error"], denied
    assert not calls
    plan, _, _ = sample_route.resolve(cp_pair())
    with pytest.raises(ValueError, match="标定"):
        parameters(plan, [dict(channel=1, span=10.0, zero=0, gain=1)], 1.0, {})


@pytest.mark.parametrize("dt,mode,size", [(".000625", 16, 6), (".001", 18, 7), (".05", 19, 9)])
def test_cp_control_current_is_separate_from_setpoint(api, sample, dt, mode, size):
    from voltlab.acquisition.decoders.paired_adc import VOLTAGE
    from voltlab.acquisition.decoders.potential_adc import CONTROL_CURRENT
    from voltlab.experiments.native_program import describe
    from voltlab.workflow import sample_bytes, sequence_receipt
    from voltlab.workflow.live_readout import LiveReadout

    wires, rows = sample
    row = experiment(
        aux="current",
        lowT="0",
        highT="0",
        dt=dt,
        cathTime=str(20 * float(dt)),
        anTime=str(10 * float(dt)),
    )
    rows[:] = [row]
    preview = describe(row)
    assert preview["controlCurrent"] and "auxiliaryVoltage" not in preview
    g = ok(api, "deviceQueueReview", dict(title="Controller monitor", samples=rows))
    confirm = confirmed(api, g)
    _, out = finished(api, confirm, next_(api, confirm))
    assert out["state"] == "complete", (out, api._session.error)
    (wire,) = wires
    step = worklist.load(g["key"])["steps"][0]
    items, opts, state = sequence_receipt.inspect(g, step, worklist.record_path(step))
    assert opts["conditionsFrom"] == row and state == "complete"
    [(name, (kind, x, y, _))] = items
    assert kind == "V" and len(x) == len(y) == 30
    assert name.metadata["采样模式"] == mode and name.metadata["每点字节数"] == size
    assert "同步监视" in name.metadata["控制电流说明"] and "仅电位保持" not in name.metadata["控制电流说明"]
    assert int.from_bytes(wire.primary[42:44], "little") == mode
    assert sample_bytes._words(name, len(x), size).tobytes() == b"".join(wire.words[:-1])
    assert wire.words[-1] == b"\x63" and wire.at == len(wire.events)
    assert VOLTAGE not in name.source and "电流 / A" not in name.source
    assert name.source["设定电流 / mA"][0] == -0.05
    # The 4-byte accumulation passes through a native single before
    # midpoint subtraction (unlike the exact integer used by the guard).
    divider = 1 if mode == 16 else int.from_bytes(wire.primary[46:48], "little")

    def monitor(delta):
        adc = float(np.float32((32768 + delta) * divider))
        return float(np.float32((32768 * divider - adc) * 10 / (32768 * divider)))

    assert list(name.source[CONTROL_CURRENT]) == [monitor(1)] * 20 + [monitor(-1)] * 10
    readout = LiveReadout("check").values(items, dict(method="CP", channel=0))
    assert readout["controlCurrent"]["value"] == name.source[CONTROL_CURRENT][-1]
    assert "auxiliaryVoltage" not in readout and "charge" not in readout
    assert readout["potential"]["rhe"] == pytest.approx(y[-1] + 0.3)


@pytest.mark.parametrize("sample", ["monitor-trip"], indirect=True)
def test_monitor_limit_retains_raw_and_stops_queue(api, sample):
    wires, rows = sample
    rows[:] = [experiment(aux="current", lowT="0", highT="0"), experiment("istep")]
    g = ok(api, "deviceQueueReview", dict(title="Current limit", samples=rows))
    p = confirmed(api, g)
    _, out = finished(api, p, next_(api, p))
    assert out["state"] == "stopped" and out["error"] and not api.call("deviceQueueAdvance", p)["ok"]
    run = api._session
    (wire,) = wires
    assert run.count == 4 and run.trace["closed"] and wire.at == len(wire.events)
    rejected = run.trace["series"]["rejected"]
    assert rejected["raw_hex"] == wire.words[4].hex() and "控制电流监视" in rejected["error"]
    assert sessions.load(run.path)[2] == "incomplete"
    assert worklist.load(g["key"])["steps"][1]["state"] == "pending"


def test_control_current_mode_is_cp_only_and_respects_shared_input():
    from tests.desktop.test_sample_route import design

    row = design()
    row["fields"]["aux"] = "current"
    with pytest.raises(ValueError):
        sample_route.resolve(row)
    with pytest.raises(ValueError, match="保持"):
        sample_route.resolve(experiment(aux="current"))
    with pytest.raises(ValueError, match="0.5 ms"):
        sample_route.resolve(experiment(aux="current", lowT="0", highT="0", dt=".00049"))
