"""Dual ADC, live sample and independent VLT checks. Only memory transports."""

import numpy as np
import pytest

from tests.desktop import sample_impedance_peer as peer
from tests.desktop.test_device_sequence import api as api
from tests.desktop.test_device_sequence import finished, next_, ok
from tests.desktop.test_sample_sequence import sample as sample
from voltlab.acquisition.checks import spectral
from voltlab.desktop.controllers import capture
from voltlab.workflow import sessions, worklist


def launch(api, monkeypatch, row, fault=None):
    monkeypatch.setattr(capture, "candidates", lambda: ["COM8"])
    clock = [0.0]
    if row["tech"] == "impt":
        monkeypatch.setattr(spectral, "perf_counter", lambda: clock[0])
    instance = peer.transcript(row, fault, clock=clock)
    api._capture.sample_binding = instance
    review = ok(api, "instrumentPlanReview", dict(row=row, scope="sample"))
    assert not instance.wire.at
    payload = dict(
        port="COM8",
        token=review["token"],
        scope="sample",
        paper={},
        confirmed=True,
        acceptNativeFrequencyGrid=row["tech"] == "eis",
        acceptVariableEndpoint=row["tech"] == "impt",
    )
    result = ok(api, "instrumentPlanStart", payload)
    run = api._session
    run.thread.join(12)
    assert not run.thread.is_alive()
    status = ok(api, "end", dict(record=result["record"]))
    return run, instance.wire, status


@pytest.mark.parametrize(
    "tech,fields,n",
    [
        ("eis", {}, 6),
        ("eis", dict(auto="on"), 6),
        ("impe", {}, 5),
        ("impt", {}, 2),
        ("eis", dict(ei="0.30", high="100", low="0.1"), 16),
    ],
)
def test_sample_window_reopen(api, monkeypatch, tech, fields, n):
    row = peer.experiment(tech, **fields)
    run, wire, status = launch(api, monkeypatch, row)
    assert run.state == "complete", (run.error, wire.at, run.count)
    assert status["points"] == n and wire.at == len(wire.events)
    items, options, state = sessions.load(run.path)
    assert state == "complete" and options["conditionsFrom"] == row
    name, (kind, x, y, f) = items[0]
    assert kind == {"eis": "Z", "impt": "ZT", "impe": "ZE"}[tech]
    assert len(name.frames) == len(x) == n
    assert name.frames == tuple(run.spectrum.compound.frames)
    assert all(nm.frames == name.frames for nm, _ in items)
    assert name.metadata["样品采集核查"]["series"]["load"] == "sample"
    if tech == "eis":
        assert len(items) == 1 and np.array_equal(f, run.program["frequencyHz"])
        assert len(name.frames[0]) == (50 if "low" in fields else 6144)
    else:
        assert [nm.metadata["通道"] for nm, _ in items] == ["|Z|", "Re", "Im"]
        assert len(name.frames[0]) == 12296
        if tech == "impe":
            assert np.array_equal(name.source["方案折算电位 / V vs. RHE"], x + 0.3)
        else:
            assert x.tolist() == [2.5, 5.0]
            assert name.source["原厂逻辑时间 / s"].tolist() == [2, 4]
            assert sessions.describe(run.path)["integrity"]["plan"] == "variable"


def prepare(api, rows):
    g = ok(api, "deviceQueueReview", dict(title="spectrum", samples=rows))
    payload = dict(
        key=g["key"], port=g["port"], firstScope="sample", confirmed=True, recoveryConfirmed=False
    )
    if any(row["tech"] == "impt" for row in rows):
        assert not api.call("deviceQueueConfirm", payload)["ok"]
        payload["acceptTimedEndpoint"] = True
    return g, ok(api, "deviceQueueConfirm", payload)


def test_frequency_potential_time_queue(api, sample):
    calls, rows = sample
    rows[:] = [peer.experiment(auto="on"), peer.experiment("impe"), peer.experiment("impt")]
    g, p = prepare(api, rows)
    for i in range(3):
        r = next_(api, p)
        _, out = finished(api, p, r, timeout=15)
        assert out["state"] == ("running" if i < 2 else "complete"), (api._session.error, out)
        assert len(calls) == i + 1
    records = worklist.load(g["key"])["steps"]
    for s, k, n in zip(records, ("Z", "ZE", "ZT"), (6, 5, 2), strict=True):
        items, _, state = sessions.load(worklist.record_path(s))
        assert state == "complete" and items[0][1][0] == k and len(items[0][0].frames) == n
    events = items[0][0].metadata["样品采集核查"]["series"]["timed_windows"]
    assert len(events) == 4
    assert [len(bytes.fromhex(x.get("raw_hex", ""))) for x in events] == [12296, 0, 12296, 0]


@pytest.mark.parametrize("sample", ["raw", "short", "exit", "startup"], indirect=True)
def test_fault_does_not_advance(api, sample):
    calls, rows = sample
    rows[:] = [peer.experiment("impe"), peer.experiment()]
    g, p = prepare(api, rows)
    r = next_(api, p)
    _, out = finished(api, p, r, timeout=15)
    assert out["state"] == "stopped" and out["done"] == 0, out
    assert worklist.load(g["key"])["steps"][1]["state"] == "pending"
    assert not api.call("deviceQueueAdvance", p)["ok"] and len(calls) == 1


@pytest.mark.parametrize("sample", ["shift"], indirect=True)
def test_range_change_retries_pilot_and_preserves_time(api, sample):
    calls, rows = sample
    rows[:] = [peer.experiment("impe", auto="on"), peer.experiment("impt", auto="on")]
    g, p = prepare(api, rows)
    for i, expected in enumerate(([4, 4, 3, 3, 3], [4, 3])):
        r = next_(api, p)
        _, out = finished(api, p, r, timeout=15)
        assert out["state"] == ("complete" if i else "running"), (api._session.error, out)
        steps = worklist.load(g["key"])["steps"]
        items, _, state = sessions.load(worklist.record_path(steps[i]))
        assert state == "complete" and len(calls) == i + 1
        for name, _ in items:
            assert np.allclose(
                name.source["电流灵敏度 / (A V⁻¹)"], [10.0 ** (-k) for k in expected], rtol=1e-6
            )
        series = items[0][0].metadata["样品采集核查"]["series"]
        assert series["fixed_downshift"]["window"] == 3 and series["range_code"] == 3
        if i == 1:
            assert len(series["timed_windows"]) == 4 and not series["timed_windows"][2]["stored"]


@pytest.mark.parametrize("damage", ["omitted", "clock", "request", "channel"])
def test_no_successor_if_receipt_is_inconsistent(api, sample, monkeypatch, damage):
    calls, rows = sample
    rows[:] = [peer.experiment("impt"), peer.experiment()]
    _, p = prepare(api, rows)
    started = next_(api, p)
    api._session.thread.join(15)
    assert api._session.state == "complete"
    original = sessions.load

    def changed(*args, **kwargs):
        items, settings, state = original(*args, **kwargs)
        trace = items[0][0].metadata["样品采集核查"]
        events = trace["series"]["timed_windows"]
        if damage == "omitted":
            events[0]["raw_hex"] = "00" * 12296
        elif damage == "clock":
            events[-1]["decision_ms"] -= 1000
        elif damage == "request":
            trace["steps"][-1]["request_hex"] = "0100"
        else:
            items[-1][1][2][-1] += 1
        return items, settings, state

    monkeypatch.setattr(sessions, "load", changed)
    _, out = finished(api, p, started)
    assert out["state"] == "stopped" and out["error"], out
    assert len(calls) == 1 and not api.call("deviceQueueAdvance", p)["ok"]


@pytest.mark.parametrize("sample", ["stop"], indirect=True)
@pytest.mark.parametrize("tech", ["impe", "eis"])
def test_stop_between_header_and_body_finishes_current_frame(api, sample, tech):
    from time import monotonic, sleep

    calls, rows = sample
    rows[:] = [peer.experiment(tech), peer.experiment()]
    g, p = prepare(api, rows)
    first = next_(api, p)
    deadline = monotonic() + 4
    while not calls and monotonic() < deadline:
        sleep(0.01)
    assert len(calls) == 1 and calls[0].ready.wait(6)
    api._session.request_stop()
    calls[0].release.set()
    _, out = finished(api, p, first, stop=True, timeout=15)
    assert out["state"] == "stopped" and not out["error"], out
    step = worklist.load(g["key"])["steps"][0]
    assert len(calls) == 1 and calls[0].at == len(calls[0].events)
    items, _, state = sessions.load(worklist.record_path(step))
    assert state == "stopped" and len(items[0][0].frames) == 3


def test_current_trip_precedes_pilot_change_and_respects_ac_peaks():
    import struct

    from voltlab.acquisition import sample_impedance
    from voltlab.experiments import sample_route

    p, program, _ = sample_route.resolve(peer.experiment("impe", auto="on"))
    limits = dict(minPotentialV=-0.3, maxPotentialV=0.35, maxCurrentA=0.0002)
    with pytest.raises(ValueError, match="交流峰值"):
        sample_impedance.parameters(p, program, peer.ROWS, 1.0, dict(limits, maxPotentialV=0.115))
    spec, _, _ = sample_impedance.parameters(p, program, peer.ROWS, 1.0, limits)
    active = spectral.FixedRange(spec)
    raw = struct.pack("<HHI", 32768 + 7373, 32768 - 7373, 32768 * spectral.N)
    with pytest.raises(IOError, match="电流限值"):
        active.changed(1, raw)
    assert active.code == 4 and active.change is None


def test_bookmarked_timed_record_keeps_no_predicted_count(api, monkeypatch):
    import sqlite3
    from contextlib import closing

    row = peer.experiment("impt", duration="8")
    run, _, _ = launch(api, monkeypatch, row)
    assert run.count >= 3 and run.state == "complete"
    with closing(sqlite3.connect(run.path)) as db, db:
        options = db.execute("select settings from run").fetchone()[0]
        db.execute(
            "insert into revisions values(?,?,?,?,?)", sessions.revision_row(1, [2] * 3, options, "early")
        )
    items, _, state = sessions.load(run.path, 1, cut=True)
    assert state == "bookmark"
    for name, _ in items:
        assert len(name.frames) == 2 and name.metadata["计划点数"] is None
        assert name.metadata["已记录点数"] == 2 and name.metadata["保护窗数"] > run.count


def queued_sweep(api, sample, row):
    calls, rows = sample
    rows[:] = [row]
    _, payload = prepare(api, rows)
    started = next_(api, payload)
    _, result = finished(api, payload, started, timeout=15)
    assert result["state"] == "complete", (api._session.error, result)
    assert len(calls) == 1
    return api._session


@pytest.mark.parametrize("hz,cycles,adjusted", [(50, 5, 4.1666669845581055), (60, 4, 3.749999761581421)])
def test_high_gain_reopens_with_native_clock(api, sample, hz, cycles, adjusted):
    from voltlab.experiments import sample_route
    from voltlab.experiments.native_program import compile_requests
    from voltlab.workflow import impedance_receipt

    row = peer.experiment(high="100", low="0.1", sens="1e-8", lineHz=str(hz))
    plan, p, audit = sample_route.resolve(row)
    preview = compile_requests(audit)
    assert preview["lineFrequencyHz"] == p["lineFrequencyHz"] == hz
    assert preview["frequencyHz"] == p["frequencyHz"]
    assert p["nominalFrequencyHz"][7] == pytest.approx(3.98107)
    assert p["frequencyHz"][7] == adjusted
    assert p["integrationCycles"][7] == cycles
    assert preview["rangeRequests"][10] == [
        "780001004700",
        "750001000100" if hz == 50 else "750001000200",
    ]
    run = queued_sweep(api, sample, row)
    assert run.count == 16
    items, opts, state = sessions.load(run.path)
    assert opts["conditionsFrom"] == row
    name, (_, _, _, freq) = items[0]
    assert np.array_equal(freq, p["frequencyHz"])
    assert np.array_equal(name.source["累加周期数"], p["integrationCycles"])
    assert np.all(name.source["电流灵敏度 / (A V⁻¹)"] == float(np.float32(1e-8)))
    assert name.frames == tuple(run.spectrum.compound.frames)
    md = name.metadata
    assert md["低频积分工频 / Hz"] == hz
    envelope = md["样品采集核查"]["envelope"]
    summary = sessions.describe(run.path)
    impedance_receipt.verify(plan, p, audit, items, envelope, summary, state)
    md["样品采集核查"]["series"]["spec"]["line_hz"] = 110 - hz
    with pytest.raises(ValueError, match="阻抗标定"):
        impedance_receipt.verify(plan, p, audit, items, envelope, summary, state)


def test_impedance_old_design_and_clockless_record(api, sample):
    from voltlab.experiments import sample_route
    from voltlab.workflow import impedance_receipt

    row = peer.experiment()
    del row["fields"]["lineHz"]
    plan, p, audit = sample_route.resolve(row)
    run = queued_sweep(api, sample, row)
    items, _, state = sessions.load(run.path)
    trace = items[0][0].metadata["样品采集核查"]
    assert trace["series"]["spec"].pop("line_hz") == 50
    impedance_receipt.verify(plan, p, audit, items, trace["envelope"], sessions.describe(run.path), state)


def test_impedance_manual_ranges_and_limits():
    from voltlab.acquisition import sample_impedance
    from voltlab.experiments import sample_route
    from voltlab.experiments.native_program import compile_requests

    for code in range(1, 13):
        p, program, audit = sample_route.resolve(peer.experiment(sens=f"1e-{code}"))
        assert compile_requests(audit)["fixedRangeCode"] == code
        assert p.range_code == code and program["sensitivityAV"] == 10.0**-code
    for bad in (dict(sens="2e-6"), dict(sens="1e-13"), dict(sens="1e-6", auto="on"), dict(lineHz="51")):
        with pytest.raises(ValueError):
            sample_route.resolve(peer.experiment(**bad))
    p, program, _ = sample_route.resolve(peer.experiment(sens="1e-1", low="0.1", high="100"))
    limits = dict(minPotentialV=-0.3, maxPotentialV=0.35, maxCurrentA=0.0002)
    spec, _, _ = sample_impedance.parameters(p, program, peer.ROWS, 1.0, limits)
    with pytest.raises(IOError, match="电流"):
        spec.sample(peer.waveform(spec, 1), 1)
