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


def launch(api, monkeypatch, row, fault=None, *, window_ms=1250):
    monkeypatch.setattr(capture, "candidates", lambda: ["COM8"])
    clock = [0.0]
    if row["tech"] == "impt":
        monkeypatch.setattr(spectral, "perf_counter", lambda: clock[0])
    instance = peer.transcript(row, fault, clock=clock, window_ms=window_ms)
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
        ("eis", dict(impedance="ft"), 6),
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
        assert name.metadata["高频测量方式"] == "单频（逐频 FFT）"
        assert ("原方案高频测量方式" in name.metadata) == (row["fields"]["impedance"] == "ft")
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


@pytest.mark.parametrize("damage", ["omitted", "clock", "request", "channel", "monitor", "bias", "reads"])
def test_no_successor_if_receipt_is_inconsistent(api, sample, monkeypatch, damage):
    calls, rows = sample
    hold = "0.08" if damage in ("monitor", "bias", "reads") else "0"
    rows[:] = [peer.experiment("impt", qt=hold), peer.experiment()]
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
        elif damage == "monitor":
            trace["quiet"]["readings_ms_adc_le"] = ""
        elif damage == "bias":
            trace["quiet_setpoint_V"] += 0.001
        elif damage == "reads":
            next(s for s in trace["steps"] if s["slot"] == 7)["repeat"] = 0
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
    name = _stop_window(api, sample, peer.experiment(tech))
    assert len(name.frames) == 3


def _interrupt_window(api, sample, row):
    from time import monotonic, sleep

    calls, rows = sample
    rows[:] = [row, peer.experiment()]
    g, p = prepare(api, rows)
    first = next_(api, p)
    deadline = monotonic() + 4
    while not calls and monotonic() < deadline:
        sleep(0.01)
    assert len(calls) == 1 and calls[0].ready.wait(6)
    api._session.request_stop()
    calls[0].release.set()
    _, out = finished(api, p, first, stop=True, timeout=15)
    assert len(calls) == 1 and not api.call("deviceQueueAdvance", p)["ok"]
    assert worklist.load(g["key"])["steps"][1]["state"] == "pending"
    return g, out


def _stop_window(api, sample, row):
    g, out = _interrupt_window(api, sample, row)
    calls, _ = sample
    assert out["state"] == "stopped" and not out["error"], out
    step = worklist.load(g["key"])["steps"][0]
    assert len(calls) == 1 and calls[0].at == len(calls[0].events)
    items, _, state = sessions.load(worklist.record_path(step))
    assert state == "stopped"
    return items[0][0]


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


@pytest.mark.parametrize("timed", [True, False])
def test_bookmarked_timed_record_keeps_no_predicted_count(api, monkeypatch, timed):
    import sqlite3
    from contextlib import closing

    row = (
        peer.experiment("impt", duration="8")
        if timed
        else peer.experiment(high="50", low="2.1", ppd="3", auto="on")
    )
    run, _, _ = launch(api, monkeypatch, row, None if timed else "phase_sync")
    assert run.count >= 3 and run.state == "complete"
    with closing(sqlite3.connect(run.path)) as db, db:
        options = db.execute("select settings from run").fetchone()[0]
        db.execute(
            "insert into revisions values(?,?,?,?,?)",
            sessions.revision_row(1, [2] * (3 if timed else 1), options, "early"),
        )
    items, _, state = sessions.load(run.path, 1, cut=True)
    assert state == "bookmark"
    for name, _ in items:
        assert len(name.frames) == 2 and name.metadata["计划点数"] is None
        assert (
            name.metadata["已记录点数"] == 2
            and name.metadata["保护窗数" if timed else "频点上限"] > run.count
        )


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


@pytest.mark.parametrize("mode", ["single", "ft"])
def test_impedance_old_design_and_clockless_record(api, sample, mode):
    from voltlab.experiments import sample_route
    from voltlab.workflow import impedance_receipt

    row = peer.experiment(impedance=mode)
    del row["fields"]["lineHz"]
    plan, p, audit = sample_route.resolve(row)
    run = queued_sweep(api, sample, row)
    items, _, state = sessions.load(run.path)
    trace = items[0][0].metadata["样品采集核查"]
    assert trace["series"]["spec"].pop("line_hz") == 50
    assert trace["series"]["spec"].pop("averaging") == [1.0, 1, 1]
    assert trace["series"]["spec"].pop("amplitude_mv") == 5
    p.pop("excitationBands")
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


@pytest.mark.parametrize(
    "amp,lo,hi,ppd,word,coarse,gain",
    [
        ("0.1", 100, 1000, 5, 5, 0, 100),
        ("7.5", 1200, 8000, 5, 434, 0, 100),
        ("25", 100, 1000, 5, 1447, 0, 10),
        ("25", 12000, 80000, 10, 144, 1, 1),
        ("700", 100, 1000, 5, 4053, 1, 1),
    ],
)
def test_sweep_amplitude_from_editor(amp, lo, hi, ppd, word, coarse, gain):
    import struct

    from voltlab.experiments import sample_route
    from voltlab.experiments.native_program import compile_requests

    row = peer.experiment(amp=amp, low=str(lo), high=str(hi), ppd=str(ppd))
    plan, program, audit = sample_route.resolve(row)
    native = compile_requests(audit)
    assert plan.amplitude_mv == program["amplitudeMV"] == float(amp)
    assert native["excitationBands"] == program["excitationBands"]
    assert program["excitationBands"][0]["voltageGain"] == gain
    spec = plan.from_adc(peer.ROWS, external=True)
    for i, x in enumerate(plan.positions()):
        request = list(plan.steps(i, x, 1.0))[-1][0]
        assert struct.unpack_from("<HH", request, 14) == (word, coarse)
        # 97.65625 Hz uses the low-frequency receiver for the last FFT.
        expected = 1000 if amp == "0.1" and x < 100 else gain
        assert spec.window(i + 1).settings[0][4] == expected


def test_sweep_amplitude_rejects_unrepresentable_drive():
    from voltlab.experiments import sample_route

    for options in (dict(amp="0.01"), dict(amp="0.1", low="12000", high="80000", ppd="10")):
        with pytest.raises(ValueError, match="激励字"):
            sample_route.resolve(peer.experiment(**options))


def test_multiband_user_amplitude_reopens(api, sample):
    run = queued_sweep(api, sample, peer.experiment(amp="7.5", high="80000", low="100"))
    assert run.program["amplitudeMV"] == 7.5
    assert [a["voltageGain"] for a in run.program["excitationBands"]] == [10, 100, 100]
    items, _, state = sessions.load(run.path)
    assert state == "complete" and len(items[0][0].frames) == run.program["points"]


@pytest.mark.parametrize("sample", ["calibration", "wave_id"], indirect=True)
def test_bad_sine_output_never_advances_or_connects(api, sample):
    calls, rows = sample
    rows[:] = [peer.experiment(amp="7.5", low="0.1", high="100"), peer.experiment()]
    group, payload = prepare(api, rows)
    result = next_(api, payload)
    _, out = finished(api, payload, result, timeout=15)
    assert out["state"] == "stopped" and out["done"] == 0
    trace = api._session.trace
    assert not {2, 53, 99, 100}.intersection(step["slot"] for step in trace["steps"])
    assert worklist.load(group["key"])["steps"][1]["state"] == "pending"
    assert not api.call("deviceQueueAdvance", payload)["ok"] and len(calls) == 1


def test_calibrated_wave_identity_and_reopen(api, sample):
    from voltlab.acquisition.checks import lockin
    from voltlab.experiments import sample_route
    from voltlab.workflow import impedance_receipt

    row = peer.experiment(amp="5.01", low="0.1", high="100")
    plan, program, audit = sample_route.resolve(row)
    run = queued_sweep(api, sample, row)
    items, _, state = sessions.load(run.path)
    md = items[0][0].metadata
    trace = md["样品采集核查"]
    wave = trace["wave"]
    assert wave["previous"] == wave["selected"] == wave["verified"] == 212
    assert wave["factor"] != 1.0
    assert wave["sha256"] not in (
        lockin.waveform(5, wave["factor"]).digest,
        lockin.waveform(5.01, 1.0).digest,
    )
    assert len(wave["replies"]) == 2
    with pytest.raises(ValueError, match="峰值"):
        lockin.bound_wave(5.01, trace["calibration"], wave["peak_V"])
    summary = sessions.describe(run.path)
    for k, v in (("sha256", "0" * 64), ("factor", 1.0), ("replies", []), ("selected", 213)):
        old = wave[k]
        wave[k] = v
        with pytest.raises(ValueError, match="低频输出波形"):
            impedance_receipt.verify(plan, program, audit, items, trace["envelope"], summary, state)
        wave[k] = old
    tx = next(s for s in trace["steps"] if s["slot"] == 23)
    tx["table_bytes"] -= 2
    with pytest.raises(ValueError, match="低频输出波形"):
        impedance_receipt.verify(plan, program, audit, items, trace["envelope"], summary, state)


def test_phase_extrema_use_sensitivity_and_protect_both_polarities():
    from voltlab.acquisition import sample_impedance as driver
    from voltlab.experiments import sample_route

    def sample_extrema(upper, lower, code=6, current=4e-6, zero=0.0, gain=1.0):
        p, program, _ = sample_route.resolve(peer.experiment(low="0.1", high="100", sens=f"1e-{code}"))
        rows = [dict(r) for r in peer.ROWS]
        rows[0].update(zero=zero, gain=gain)
        limits = dict(minPotentialV=-0.4, maxPotentialV=0.4, maxCurrentA=current)
        spec, _, _ = driver.parameters(p, program, rows, 1.0, limits)
        raw = peer.waveform(spec, 1)[:-2] + bytes([upper, lower])
        return spec.sample(raw, 1)

    # ADC high bytes 153 and 110 span about +2.03 to -1.41 V. Both
    # are in range at one gain, but not after increasing the A/V scale.
    assert sample_extrema(153, 110)
    with pytest.raises(IOError, match="电流"):
        sample_extrema(153, 110, code=5)
    for high, low in ((131, 101), (154, 120)):
        with pytest.raises(IOError, match="电流"):
            sample_extrema(high, low, current=2e-6)
    # The unreported low byte could put the true peak above the limit.
    with pytest.raises(IOError, match="电流"):
        sample_extrema(132, 126, current=0.35e-6)
    with pytest.raises(IOError, match="电流"):
        sample_extrema(131, 124, current=0.32e-6, zero=0.01, gain=0.99)
    with pytest.raises(IOError, match="极值"):
        sample_extrema(102, 165)
    with pytest.raises(IOError, match="ADC"):
        sample_extrema(251, 127, current=0.001)
    with pytest.raises(IOError, match="ADC"):
        sample_extrema(161, 117, code=1, current=0.3)


@pytest.mark.parametrize("sample", ["phase_spike"], indirect=True)
def test_coarse_phase_spike_stops_before_next_sample(api, sample):
    calls, rows = sample
    rows[:] = [peer.experiment(low="0.1", high="100", sens="1e-3"), peer.experiment()]
    group, payload = prepare(api, rows)
    result = next_(api, payload)
    _, out = finished(api, payload, result, timeout=15)
    assert out["state"] == "stopped" and out["done"] == 0
    run = api._session
    series = run.trace["series"]
    assert "电流上界" in run.error and run.trace["closed"] and run.trace["exit_sequence"] == "sent"
    assert series["received"] == 2 and series["rejected"]["index"] == 3
    assert bytes.fromhex(series["rejected"]["raw"])[48:] == bytes([153, 127])
    items, _, state = sessions.load(run.path, raw_sample_channels=True)
    assert state == "incomplete" and len(items[0][0].frames) == 2
    assert worklist.load(group["key"])["steps"][1]["state"] == "pending" and len(calls) == 1


@pytest.mark.parametrize("method,amp,code,n", [("impt", "0.1", 12, 2), ("impe", "1", 2, 5)])
def test_fixed_scale_editor_to_reopen(api, sample, method, amp, code, n):
    from voltlab.experiments import sample_route
    from voltlab.experiments.native_program import compile_requests

    row = peer.experiment(method, amp=amp, sens=f"1e-{code}")
    _, p, audit = sample_route.resolve(row)
    preview = compile_requests(audit)
    assert preview["initialRangeCode"] == code and preview["initialSensitivityAV"] == 10.0**-code
    assert preview["excitationWord"] == p["excitationWord"] == (5 if method == "impt" else 57)
    run = queued_sweep(api, sample, row)
    items, opts, state = sessions.load(run.path)
    assert state == "complete" and len(items) == 3 and opts["conditionsFrom"] == row
    for name, (_, x, y, _) in items:
        assert len(x) == n and np.isfinite(y).all()
        assert np.all(name.source["电流灵敏度 / (A V⁻¹)"] == float(np.float32(10.0**-code)))
        assert name.metadata["交流有效值 / mV"] == float(amp)
    series = items[0][0].metadata["样品采集核查"]["series"]
    assert series["spec"]["code"] == code
    if method == "impt":
        assert len(series["timed_windows"]) == 4
        assert sum(r["stored"] for r in series["timed_windows"]) == 2


def test_fixed_scale_selectors_and_distinct_ac_boundaries():
    from dataclasses import replace

    from voltlab.acquisition import external_impedance
    from voltlab.acquisition.ocpt_run import _packet
    from voltlab.experiments import sample_route
    from voltlab.experiments.native_program import compile_requests

    words = (1, 2, 3, 4, 68, 69, 101, 117, 118, 119, 120, 121)
    bands = (4, 3, 2, 1, 1, 0, 0, 0, 0, 0, 0, 0)
    for tech in ("impt", "impe"):
        for code, (word, band) in enumerate(zip(words, bands, strict=True), 1):
            p, meta, audit = sample_route.resolve(peer.experiment(tech, sens=f"1e-{code}"))
            preview = compile_requests(audit)
            assert p.range_code == code and meta["sensitivityAV"] == 10.0**-code
            assert preview["rangeRequests"] == [_packet(120, word).hex(), _packet(117, band).hex()]
            assert preview["filterRequest"] == _packet(6, 6, max(0, 4 - code), 0).hex()
        for invalid in (
            dict(sens="1e-13"),
            dict(sens="2e-9"),
            dict(auto="on", sens="1e-8"),
            dict(amp="0.09" if tech == "impt" else "0.9"),
        ):
            with pytest.raises(ValueError):
                sample_route.resolve(peer.experiment(tech, **invalid))
        with pytest.raises(ValueError, match="诊断"):
            external_impedance.check_fixed_load(replace(p, range_code=2))


@pytest.mark.parametrize("sample", ["range_retry", "pilot_fall"], indirect=True)
def test_sweep_auto_feedback_roundtrip(api, sample):
    from voltlab.acquisition.checks import imp_range

    run = queued_sweep(api, sample, peer.experiment(auto="on", amp="7.5"))
    items, _, state = sessions.load(run.path)
    name, (_, _, _, freq) = items[0]
    evidence = name.metadata["样品采集核查"]["series"]["autorange"]
    assert state == "complete" and len(name.frames) == len(freq) == 6
    assert len(set(freq)) == 6 and evidence["revision"] == 2
    assert imp_range.digest(evidence) == evidence["sha256"]
    if "repeats" in evidence:
        assert len(evidence["pilots"]) == 1
        [extra] = evidence["repeats"]
        assert (extra["index"], extra["code"]) == (3, 5)
        assert len(bytes.fromhex(extra["raw_hex"])) == 6144
        assert extra["raw_hex"] not in {raw.hex() for raw in name.frames}
        codes = [5, 5, 4, 4, 4, 4]
    else:
        assert len(evidence["pilots"]) == 3
        codes = [3] * 6
    assert np.array_equal(name.source["电流灵敏度 / (A V⁻¹)"], [imp_range.sensitivity(c) for c in codes])
    if "repeats" in evidence:
        from voltlab.experiments import sample_route
        from voltlab.workflow import impedance_receipt

        plan, program, audit = sample_route.resolve(peer.experiment(auto="on", amp="7.5"))
        trace = name.metadata["样品采集核查"]

        def verify():
            impedance_receipt.verify(
                plan, program, audit, items, trace["envelope"], sessions.describe(run.path), state
            )

        extra["code"] = 4
        with pytest.raises(ValueError, match="摘要"):
            verify()
        evidence["sha256"] = imp_range.digest(evidence)
        with pytest.raises(ValueError, match="重读档位"):
            verify()
        extra.update(code=5, raw_hex=name.frames[0].hex())
        evidence["sha256"] = imp_range.digest(evidence)
        with pytest.raises(IOError, match="主频"):
            verify()
        extra["raw_hex"] = name.frames[2].hex()
        evidence["sha256"] = imp_range.digest(evidence)
        with pytest.raises(ValueError, match="重读门限"):
            verify()


@pytest.mark.parametrize("sample", ["range_stop"], indirect=True)
def test_stop_during_sweep_range_change_keeps_raw_only(api, sample):
    name = _stop_window(api, sample, peer.experiment(auto="on", amp="7.5"))
    assert len(name.frames) == 2
    [repeat] = name.metadata["样品采集核查"]["series"]["autorange"]["repeats"]
    assert repeat["index"] == 3 and len(bytes.fromhex(repeat["raw_hex"])) == 6144


def test_current_trip_rejects_pilot_or_full_range_change():
    import struct
    from dataclasses import replace

    from tests.acquisition.test_frequency import waveform
    from voltlab.acquisition import sample_impedance
    from voltlab.acquisition.checks import imp_range
    from voltlab.experiments import sample_route

    row = peer.experiment(auto="on", amp="7.5")
    p, program, _ = sample_route.resolve(row)
    envelope = dict(minPotentialV=-0.3, maxPotentialV=0.3, maxCurrentA=60e-6)
    spec, _, _ = sample_impedance.parameters(p, program, peer.ROWS, 1.0, envelope)
    feedback = imp_range.Feedback(spec, spec.current_limit)
    with pytest.raises(IOError, match="越限"):
        feedback.probe(struct.pack("<HHI", 36045, 29491, 32768 * 1024), 1)
    assert feedback.code == 3
    active = replace(spec, code=5)
    over = peer._high_gain(waveform(active, 1), p.tones[0].divider)
    with pytest.raises(IOError, match="中止"):
        active.sample(over, 1)


@pytest.mark.parametrize(
    ("high", "low", "ppd", "points", "first", "last", "ticks"),
    [
        ("100000", "0.1", 12, 73, 99951.03125, 0.10000000149011612, 16276),
        ("620", "0.25", 7, 26, 717.7734375, 0.19306977093219757, 8430),
        ("5.8", "0.15", 11, 19, 5.33669900894165, 0.12328467518091202, 13202),
        ("50", "0.1", 38, 104, 51.34832763671875, 0.10000000149011612, 16276),
    ],
)
def test_sample_grid_uses_native_clocks_independently_of_fixture(
    high, low, ppd, points, first, last, ticks
):
    from voltlab.acquisition import external_impedance
    from voltlab.experiments import sample_route
    from voltlab.experiments.native_program import compile_requests

    row = peer.experiment(low=low, high=high, ppd=str(ppd))
    p, program, audit = sample_route.resolve(row)
    with pytest.raises(ValueError):
        external_impedance.resolve(dict(method="IMP", low=p.low, high=p.high, density=ppd))
    with pytest.raises(ValueError):
        p.check_fixture(True)
    preview = compile_requests(audit)
    assert preview["frequencyHz"] == program["frequencyHz"] == list(p.positions())
    assert len(p.tones) == program["points"] == preview["points"] == points
    assert p.tones[0].frequency == first and p.tones[-1].frequency == last
    assert p.tones[-1].ticks == ticks
    assert program["longestIntegrationS"] == p.tones[-1].cycles / p.tones[-1].synthesized
    assert audit["inputPlan"] == row


def test_custom_grid_synchronized_cutoff_and_reopen(api, sample):
    row = peer.experiment(high="8", low="0.25", ppd="10", lineHz="60", sens="1e-8")
    run = queued_sweep(api, sample, row)
    items, settings, state = sessions.load(run.path)
    name, (_, _, _, f) = items[0]
    assert state == "complete" and settings["conditionsFrom"] == row
    assert len(f) == len(name.frames) == 16
    assert f[0] == 7.943282127380371 and f[-1] == 0.2499999850988388
    assert f[0] == run.program["nominalFrequencyHz"][0]
    assert f[-1] != run.program["nominalFrequencyHz"][-1]
    assert len(run.program["nominalFrequencyHz"]) == len(f)
    assert f.tolist() == run.program["frequencyHz"]


def test_single_frequency_and_legacy_ft_keep_the_same_physical_schedule():
    from voltlab.experiments import sample_route
    from voltlab.experiments.methods import OPTIONS
    from voltlab.experiments.native_program import compile_requests

    row = peer.experiment(high="80000", low="0.1", ppd="3,2,0,4,0,3,2,0,0,0,0")
    assert row["fields"]["impedance"] == "single"
    assert set(dict(OPTIONS["impedance"])) == {"single", "multisine", "galv"}
    legacy = peer.experiment(**{**row["fields"], "impedance": "ft"})
    plan, p, audit = sample_route.resolve(row)
    old_plan, old, old_audit = sample_route.resolve(legacy)
    assert old_audit["operationalPlan"]["fields"]["impedance"] == "ft"
    assert audit["operationalPlan"]["fields"]["impedance"] == "single"
    assert plan == old_plan and p == old
    assert p["slots"] == [99] * 3 + [100] * 4 + [53] * 5
    assert compile_requests(audit)["rangeRequests"] == compile_requests(old_audit)["rangeRequests"]


@pytest.mark.parametrize(("mode", "message"), [("multisine", "多频"), ("galv", "恒流")])
def test_unavailable_modes_never_fall_through_to_single(api, mode, message):
    from voltlab.acquisition import impedance_trial
    from voltlab.experiments import station

    row = peer.experiment(impedance=mode)
    reply = api.call("instrumentPlanReview", dict(row=row, scope="sample"))
    assert not reply["ok"] and message in str(reply)
    if mode == "multisine":
        fields, count = station.resolve_trial(row, {"eis"})
        with pytest.raises(ValueError, match="多频"):
            impedance_trial.trial("eis", fields, count)


def test_sweep_grid_rejects_unencoded_receiver_paths():
    from voltlab.experiments import sample_route

    for params in (
        dict(low=".000009"),
        dict(high="1000001"),
        dict(high="2000000", auto="on"),
        dict(high="900000", low="100001"),
        dict(low=".00001", high=".0001", ppd="99", auto="on"),
    ):
        with pytest.raises(ValueError):
            sample_route.resolve(peer.experiment(**params))


@pytest.mark.parametrize("tech,n", [("eis", 6), ("impt", 2), ("impe", 5)])
def test_impedance_quiet_current_kept_separate(api, sample, tech, n):
    row = peer.experiment(tech, qt="0.09", sens="1e-5")
    run = queued_sweep(api, sample, row)
    wire = sample[0][0]
    items, _, state = sessions.load(run.path)
    assert state == "complete" and run.count == n
    meta = items[0][0].metadata
    trace = meta["样品采集核查"]
    phase = trace["quiet"]
    assert phase["state"] == "complete" and phase["count"] == wire.monitored > 0
    assert len(bytes.fromhex(phase["readings_ms_adc_le"])) == wire.monitored * 8
    assert trace["quiet_setpoint_V"] == trace["dc_values_V"][0]
    assert meta["静置时间 / s"] == 0.09 and meta["静置灵敏度 / (A/V)"] == 0.001
    adc = trace["calibration"]["rows"][0]
    # The host stores the accumulated ADC count as float32 before division.
    count = float(np.float32(32780 * 9999))
    expected = ((count / 9999 - 32768) * 10 / 32768 - adc["zero"]) * 0.001 / adc["gain"]
    assert phase["peak_abs_A"] == pytest.approx(expected)
    assert len(items[0][0].frames) == n and wire.at == len(wire.events)


def test_cancel_in_impedance_quiet_does_not_start_first_window(api, sample):
    from time import monotonic, sleep

    calls, rows = sample
    rows[:] = [peer.experiment("impe", qt="3"), peer.experiment()]
    g, p = prepare(api, rows)
    first = next_(api, p)
    end = monotonic() + 6
    while not calls and monotonic() < end:
        sleep(0.01)
    assert calls and calls[0].ready.wait(6)
    api._session.request_stop()
    view, result = finished(api, p, first, stop=True)
    assert api._session.trace["series"]["quiet_release_ms"] == 100
    assert view["capture"]["quietStopped"] is True, (result, api._session.error)
    assert result["state"] == "stopped" and not result["error"]
    assert len(calls) == 1 and calls[0].at == len(calls[0].events)
    steps = worklist.load(g["key"])["steps"]
    assert not steps[0]["points"] and steps[1]["state"] == "pending"
    assert not api.call("deviceQueueAdvance", p)["ok"]


@pytest.mark.parametrize("sample", ["current", "partial"], indirect=True)
def test_impedance_quiet_fault_blocks_first_window_and_successor(api, sample):
    calls, rows = sample
    rows[:] = [peer.experiment(qt="0.08"), peer.experiment()]
    _, p = prepare(api, rows)
    _, result = finished(api, p, next_(api, p), timeout=10)
    session = api._session
    assert result["state"] == "stopped" and result["error"]
    assert len(calls) == 1 and calls[0].monitored == 1 and session.count == 0
    assert session.trace["closed"] is True and session.trace["quiet"]["state"] == "error"
    if calls[0].quiet_fault == "current":
        assert "限值" in session.error and session.trace["exit_sequence"] == "sent"
    else:
        assert session.trace["quiet"]["partial_hex"] == "01"
    assert not api.call("deviceQueueAdvance", p)["ok"]


@pytest.mark.parametrize("sample", ["band_retry"], indirect=True)
def test_auto_fft_handoff_retries_once_and_reopens(api, sample):
    from voltlab.acquisition.checks import imp_range

    row = peer.experiment(auto="on", high="100000", ppd="2", amp="7.5")
    run = queued_sweep(api, sample, row)
    items, _, state = sessions.load(run.path)
    name, (_, _, _, frequency) = items[0]
    assert state == "complete" and len(set(frequency)) == 7
    assert [len(raw) for raw in name.frames] == [12288] * 5 + [6144] * 2
    trace = name.metadata["样品采集核查"]
    saved = trace["series"]["autorange"]
    assert len(bytes.fromhex(saved["scout"])) == 12288
    [retry] = saved["repeats"]
    assert retry["index"] == 6 and retry["code"] == 5 and len(bytes.fromhex(retry["raw_hex"])) == 6144
    assert np.array_equal(name.source["电流灵敏度 / (A V⁻¹)"], [imp_range.sensitivity(4)] * 7)
    assert [s["slot"] for s in trace["steps"] if s["slot"] in (99, 100)] == [99] * 7 + [100] * 3


@pytest.mark.parametrize("sample", ["stop"], indirect=True)
def test_auto_stop_at_end_of_high_fft_band(api, sample):
    name = _stop_window(api, sample, peer.experiment(auto="on", high="100000", ppd="2"))
    assert list(map(len, name.frames)) == [12288] * 3
    assert all(s["slot"] != 100 for s in name.metadata["样品采集核查"]["steps"])


def test_auto_high_frequency_pilot_uses_narrow_adc_and_current_limit():
    import struct

    from voltlab.acquisition import sample_impedance
    from voltlab.acquisition.checks import imp_range
    from voltlab.experiments import sample_route

    plan, program, _ = sample_route.resolve(peer.experiment(auto="on", high="100000", ppd="2"))
    limits = dict(minPotentialV=-0.3, maxPotentialV=0.3, maxCurrentA=0.0003)
    narrow = [dict(r) for r in peer.ROWS]
    narrow[1].update(zero=-0.01, gain=0.98)
    spec, _, _ = sample_impedance.parameters(plan, program, narrow, 1.0, limits)
    raw = struct.pack("<HHI", 32768 + 1500, 32768 - 1500, 32768 * 2048)
    assert not imp_range.Feedback(spec, 0.0003).probe(raw, 1)
    with pytest.raises(IOError, match="越限"):
        imp_range.Feedback(spec, 0.00023).probe(raw, 1)


@pytest.mark.parametrize(
    "sample,n,last", [(None, 6, 1.0), ("phase_sync", 5, 2.0833334922790527)], indirect=["sample"]
)
def test_phase_feedback_stops_at_measured_frequency(api, sample, n, last):
    row = peer.experiment(high="50", low="2.1", ppd="3", auto="on")
    run = queued_sweep(api, sample, row)
    items, _, state = sessions.load(run.path)
    name, (_, _, _, freq) = items[0]
    assert state == "complete" and len(freq) == n and freq[-1] == last
    meta = name.metadata
    assert meta["计划点数"] is None and meta["频点上限"] == 6
    info = sessions.describe(run.path)
    assert info["points"] == n and info["expected"] is None and info["integrity"]["plan"] == "variable"
    series = meta["样品采集核查"]["series"]
    assert series["last_frequency_Hz"] == last and series["received"] == n
    assert not series["autorange"]["pilots"]
    assert len(bytes.fromhex(series["autorange"]["scout"])) == 50
    assert name.source["累加周期数"].tolist() == ([46, 28, 10, 5, 3] if n == 5 else [46, 22, 10, 5, 2, 1])


def test_auto_fft_to_phase_keeps_all_three_raw_formats(api, sample):
    run = queued_sweep(api, sample, peer.experiment(high="100000", low=".1", auto="on", ppd="2"))
    name = sessions.load(run.path)[0][0][0]
    assert list(map(len, name.frames)) == [12288] * 5 + [6144] * 2 + [50] * 6
    assert name.source["接收指令"].tolist() == [99] * 5 + [100] * 2 + [53] * 6
    assert np.array_equal(
        name.source["电流灵敏度 / (A V⁻¹)"], [float(np.float32(1e-4))] * 5 + [float(np.float32(1e-5))] * 8
    )


@pytest.mark.parametrize("sample", ["phase_trip"], indirect=True)
def test_phase_pilot_trip_does_not_measure_or_advance(api, sample):
    calls, rows = sample
    rows[:] = [peer.experiment(high="50", low="2.1", ppd="3", auto="on"), peer.experiment()]
    _, p = prepare(api, rows)
    _, result = finished(api, p, next_(api, p), timeout=12)
    run = api._session
    assert result["state"] == "stopped" and len(calls) == 1 and not run.count
    assert "电流" in run.error and run.trace["exit_sequence"] == "sent"
    assert len(run.trace["series"]["autorange"]["pilots"]) == 1
    assert calls[0].at == len(calls[0].events)
    assert not api.call("deviceQueueAdvance", p)["ok"]


@pytest.mark.parametrize("sample", ["stop"], indirect=True)
def test_phase_feedback_stop_does_not_require_final_frequency(api, sample):
    name = _stop_window(api, sample, peer.experiment(high="50", low="2.1", ppd="3", auto="on"))
    assert list(map(len, name.frames)) == [50] * 3
    series = name.metadata["样品采集核查"]["series"]
    assert series["received"] == 3 and series["state"] == "cancelled"
    assert len(bytes.fromhex(series["autorange"]["scout"])) == 50
    assert name.source["累加周期数"].tolist() == [46, 22, 10]
    assert name.metadata["计划点数"] is None and "last_frequency_Hz" not in series
    info = sessions.describe(api._session.path)
    assert info["points"] == 3 and info["expected"] is None and info["integrity"]["plan"] == "variable"


@pytest.mark.parametrize("sample", ["phase_sync"], indirect=True)
def test_phase_feedback_reopen_rejects_truncation_overrun_and_wrong_clock(api, sample):
    from voltlab.acquisition.checks import imp_range
    from voltlab.workflow import impedance_receipt

    run = queued_sweep(api, sample, peer.experiment(high="50", low="2.1", ppd="3", auto="on"))
    items, _, state = sessions.load(run.path)
    name = items[0][0]
    trace = name.metadata["样品采集核查"]
    series = trace["series"]

    def restore(frames):
        return list(imp_range.restore(run.spec, series["autorange"], frames, run.spec.current_limit))

    with pytest.raises(ValueError, match="尚未达到"):
        restore(name.frames[:-1])
    with pytest.raises(ValueError, match="额外测量窗"):
        restore([*name.frames, name.frames[-1]])

    def verify():
        impedance_receipt.verify(
            run.native,
            run.program,
            run.audit,
            items,
            trace["envelope"],
            sessions.describe(run.path),
            state,
        )

    verify()
    end = series["last_frequency_Hz"]
    series["last_frequency_Hz"] = 2.1
    with pytest.raises(ValueError, match="结束频率"):
        verify()
    series["last_frequency_Hz"] = end
    name.source["累加周期数"] = name.source["累加周期数"].copy()
    name.source["累加周期数"][-1] = 2
    with pytest.raises(ValueError, match="原始窗复算"):
        verify()


@pytest.mark.parametrize("automatic", ["on", "off"])
def test_requested_averaging_and_executed_windows_survive_reopen(api, sample, automatic):
    from voltlab.experiments import sample_route
    from voltlab.experiments.native_program import compile_requests
    from voltlab.workflow import impedance_receipt

    row = peer.experiment(
        high="20000", low="0.1", ppd="2", avgHigh="0.5", avgLow="3", n1="4", auto=automatic
    )
    plan, p, audit = sample_route.resolve(row)
    preview = compile_requests(audit)
    assert preview["averaging"] == p["averaging"]
    assert p["averaging"]["splitCount"] == 32 and p["averaging"]["interleavedCount"] == 15
    assert 39.99 < p["longestIntegrationS"] <= 40
    run = queued_sweep(api, sample, row)
    items, settings, state = sessions.load(run.path)
    assert settings["conditionsFrom"] == row and state == "complete"
    name = items[0][0]
    assert name.source["累积除数"].tolist() == [32] * 3 + [15] * 2 + [3, 12, 38, 122, 25, 81]
    assert name.source["累加周期数"][-6:].tolist() == [96, 30, 9, 3, 4, 4]
    saved = name.metadata["样品采集核查"]
    saved["series"]["spec"].pop("averaging")
    with pytest.raises(ValueError, match="阻抗标定"):
        impedance_receipt.verify(
            plan, p, audit, items, saved["envelope"], sessions.describe(run.path), state
        )


def test_max_averaging_is_limited_by_the_correct_receiver():
    from voltlab.experiments import sample_route
    from voltlab.experiments.bench_impedance import impedance

    row = peer.experiment(
        high="100000", low=".1", ppd="2", avgHigh="4", avgLow="256", n1="25", lineHz="60", sens="1e-8"
    )
    p, program, audit = sample_route.resolve(row)
    for i, t in enumerate(p.tones):
        if t.integrated:
            assert t.cycles > 0 and t.cycles <= 65535
            assert t.timeout == pytest.approx(t.cycles / t.synthesized + 3.0)
            assert 65535 * t.cycles * t.divider * (t.n // 4) < 2**48
            assert int.from_bytes(t.request()[8:10], "little") == t.cycles
        elif t.interleaved:
            assert t.divider == 255 and t.timeout > 52.2
        else:
            assert t.divider == 63
    assert p.tones[-1].cycles == 25
    assert program["averaging"]["maxInterleavedSeconds"] == pytest.approx(52.224)
    with pytest.raises(ValueError):
        p.check_fixture(True)
    with pytest.raises(ValueError, match="台架 IMP"):
        impedance("eis", audit["operationalPlan"]["fields"], external=True)


@pytest.mark.parametrize(
    "changes",
    [
        dict(avgHigh=".099"),
        dict(avgHigh="4.01"),
        dict(avgLow="256.1"),
        dict(avgLow="1.5"),
        dict(n1="26"),
        dict(n1="0"),
        dict(n2="26"),
        dict(n3="1.5"),
        dict(n4="26"),
        dict(n5="5"),
    ],
)
def test_unrepresentable_averages_are_rejected(changes):
    from voltlab.experiments import sample_route

    with pytest.raises(ValueError):
        sample_route.resolve(peer.experiment(**changes))


@pytest.mark.parametrize("sample", ["stop"], indirect=True)
def test_stop_in_longer_phase_integration_keeps_completed_windows(api, sample):
    name = _stop_window(
        api, sample, peer.experiment(high="50", low=".2", ppd="3", auto="on", avgLow="7", n1="3")
    )
    assert name.source["累加周期数"].tolist() == [322, 154, 70]
    assert name.metadata["样品采集核查"]["series"]["state"] == "cancelled"


@pytest.mark.parametrize("sample", ["phase_wait"], indirect=True)
@pytest.mark.parametrize("automatic", ["off", "on"])
def test_stop_before_first_phase_byte_excludes_pending_window(api, sample, automatic):
    data = _stop_window(api, sample, peer.experiment(high="50", low=".2", ppd="3", auto=automatic))
    trace = data.metadata["样品采集核查"]
    assert len(data.source["累加周期数"]) == 3
    assert trace["series"]["phase_abort"]["index"] == 4
    assert trace["stop"]["replies"] == ["55", "aa"]
    assert trace["exit_sequence"] == "sent"

    from voltlab.workflow import impedance_receipt

    run = api._session
    items, _, state = sessions.load(run.path)
    trace = items[0][0].metadata["样品采集核查"]
    summary = sessions.describe(run.path)

    def check():
        impedance_receipt.verify(
            run.native, run.program, run.audit, items, trace["envelope"], summary, state
        )

    check()
    pending = next(s for s in trace["steps"] if s.get("phase_interrupted"))
    for target, key, wrong in (
        (trace["stop"], "tail_hex", "00" * 11),
        (trace["stop"], "replies", ["55", "e0"]),
        (trace["series"]["phase_abort"], "code", 1),
        (trace["series"]["phase_abort"], "index", 3),
        (trace["series"]["phase_abort"], "release_ms", 0),
        (pending, "request_hex", "3500"),
        (pending, "bytes", 1),
        (pending, "phase_interrupted", False),
    ):
        old, target[key] = target[key], wrong
        with pytest.raises(ValueError):
            check()
        target[key] = old


@pytest.mark.parametrize("sample", ["phase_extra", "phase_missing"], indirect=True)
def test_phase_stop_requires_exact_stop_boundary(api, sample):
    _, out = _interrupt_window(api, sample, peer.experiment(high="50", low=".2", ppd="3", auto="on"))
    assert out["state"] == "stopped" and out["error"]
    trace = api._session.trace
    assert api._session.count == 3 and trace["closed"]
    assert trace["stop"]["sent"] == 2 and trace["stop"]["tail_hex"]
    assert not trace["steps"][-1]["complete"] and trace["steps"][-1]["slot"] == 53
    assert trace["exit_sequence"] != "sent"


@pytest.mark.parametrize("sample", ["phase_first"], indirect=True)
def test_phase_abort_at_first_window_does_not_invent_a_point(api, sample):
    _, out = _interrupt_window(api, sample, peer.experiment(high="50", low=".2", ppd="3"))
    trace = api._session.trace
    assert out["state"] == "stopped" and not out["error"], out
    assert api._session.count == 0 and trace["exit_sequence"] == "sent"
    assert trace["series"]["phase_abort"]["index"] == 1

    assert api._session.view()[1]["capture"]["sweepEmpty"]
    assert not api._session.path.exists()


@pytest.mark.parametrize("sample", ["phase_second"], indirect=True)
def test_phase_abort_preserves_one_reading(api, sample):
    _, out = _interrupt_window(api, sample, peer.experiment(high="50", low=".2", ppd="3", auto="on"))
    assert out["state"] == "stopped" and not out["error"], out
    items, _, state = sessions.load(api._session.path, single_input=True)
    assert state == "stopped" and len(items[0][0].frames) == 1
    from voltlab.desktop.controllers import history

    reading = history._read(api, api._session.path, {})
    assert not reading.get("we1") and reading["closed"]
    assert [key for key, _ in reading["single"][:3]] == ["频率 / Hz", "Z′ / Ω", "−Z″ / Ω"]
    with pytest.raises(ValueError, match="记录尚不足两个点"):
        sessions.load(api._session.path)


def test_pending_phase_stop_does_not_discard_a_started_reply():
    from voltlab.acquisition.chi660 import _phase_reply

    class Charge:
        chunks = iter((1, 0, 49))

        @property
        def in_waiting(self):
            return next(self.chunks)

        def read(self, size):
            return b"x" * size

    step = {}

    def pending():
        pytest.fail("ESC may not split an incoming accumulation")

    assert _phase_reply(Charge(), step, 50, 1, pending) == b"x" * 50
    assert step["chunks"] == 2 and step["bytes"] == 50


@pytest.mark.parametrize("sample", ["phase_delayed"], indirect=True)
def test_imp_integrating_stop_requires_both_echoes_after_delayed_prefix(api, sample):
    name = _stop_window(api, sample, peer.experiment(high="50", low=".2", ppd="3", auto="on", avgLow="3"))
    trace = name.metadata["样品采集核查"]
    assert trace["stop"]["replies"] == ["e0" * 5 + "55", "aa"]
    assert trace["stop"]["excess_bytes"] == 0
    assert trace["series"]["phase_abort"]["index"] == len(name.frames) + 1
    assert [s["slot"] for s in trace["steps"][-16:-14]] == [11, 1]


@pytest.mark.parametrize("sample", ["phase_echo_mismatch"], indirect=True)
def test_imp_integrating_stop_never_guesses_an_unseen_echo(api, sample):
    _, out = _interrupt_window(api, sample, peer.experiment(high="50", low=".2", ppd="3", auto="on"))
    assert out["error"] and out["state"] == "stopped"
    trace = api._session.trace
    assert trace["closed"] and trace["exit_sequence"] != "sent"
    assert trace["steps"][-1]["slot"] == 11 and not trace["steps"][-1].get("body_started")


@pytest.mark.parametrize("automatic", ["off", "on"])
def test_sub_hz_bands_reopen_each_integrated_window(api, sample, automatic, monkeypatch):
    from voltlab.experiments import sample_route
    from voltlab.experiments.native_program import compile_requests

    row = peer.experiment(
        high="1", low="0.00001", ppd="2", n1="2", n2="3", n3="4", n4="5", n5="2", auto=automatic
    )
    plan, program, audit = sample_route.resolve(row)
    preview = compile_requests(audit)
    assert program["averaging"] == preview["averaging"]
    assert program["points"] == 11 and 199900 < program["longestIntegrationS"] <= 200100
    assert [t.cycles for t in plan.tones] == [2, 2, 2, 3, 3, 4, 4, 5, 5, 2, 2]
    assert [t.divider for t in plan.tones] == [
        8,
        25,
        81,
        257,
        813,
        2573,
        8138,
        12867,
        40690,
        12867,
        40690,
    ]
    assert [int.from_bytes(t.request()[-4:-2], "little") for t in plan.tones] == [65336] * 7 + [
        65136
    ] * 2 + [61536] * 2
    with pytest.raises(ValueError):
        plan.check_fixture(True)

    # Keep the synthetic serial transcript independent of wall time.
    from voltlab.acquisition import chi660

    monkeypatch.setattr(chi660, "sleep", lambda _: None)
    monkeypatch.setattr(spectral, "_settle_phase", lambda ms, cancel: None)
    run = queued_sweep(api, sample, row)
    items, _, state = sessions.load(run.path)
    name = items[0][0]
    assert state == "complete" and len(name.frames) == 11
    assert name.source["累加周期数"].tolist() == [t.cycles for t in plan.tones]
    assert all(len(frame) == 50 for frame in name.frames)


def test_phase_only_guard_uses_actual_counter_width():
    from voltlab.experiments import sample_route

    with pytest.raises(ValueError, match="48"):
        sample_route.resolve(peer.experiment(high=".001", low=".0001", ppd="3", n4="16"))
    # Same cycle input fits a shorter integration and must not be truncated.
    p, _, _ = sample_route.resolve(peer.experiment(high=".001", low=".0005", ppd="10", n4="16"))
    assert all(t.cycles == 16 for t in p.tones)
    within, _, _ = sample_route.resolve(peer.experiment(high=".001", low=".0008", ppd="30", n4="25"))
    assert all(t.cycles == 25 for t in within.tones)


def test_low_frequency_filter_stabilizes_without_blocking_stop(monkeypatch):
    from voltlab.experiments import sample_route

    p, _, _ = sample_route.resolve(peer.experiment(high=".0001", low=".00001", ppd="3", sens="1e-9"))
    sequence = list(p.steps(0, p.tones[0].frequency, 1.0))
    assert [(pkt[0], delay) for pkt, delay in sequence][-4:] == [
        (117, 30110),
        (5, 2),
        (123, 1005),
        (53, 0),
    ]
    clock = [0.0]
    monkeypatch.setattr(spectral, "perf_counter", lambda: clock[0])
    monkeypatch.setattr(spectral, "sleep", lambda s: clock.__setitem__(0, clock[0] + s))
    spectral._settle_phase(30010, lambda: clock[0] >= 0.2)
    assert 0.2 <= clock[0] < 0.23
    clock[0] = 0.0
    spectral._settle_phase(30010, lambda: False)
    assert clock[0] == pytest.approx(30.01)


@pytest.mark.parametrize("automatic", ["off", "on"])
def test_mhz_imp_keeps_native_transfer_range_and_restores_the_lower_receiver(api, sample, automatic):
    from voltlab.experiments import sample_route
    from voltlab.experiments.native_program import compile_requests

    row = peer.experiment(high="1000000", low="10000", auto=automatic, ppd="3")
    plan, program, audit = sample_route.resolve(row)
    preview = compile_requests(audit)
    assert program["requestedStartHz"] == preview["requestedStartHz"] == 1_000_000
    assert program["driveGuardV"] == preview["driveGuardV"] == pytest.approx(0.01357645)
    assert program["peakV"] == pytest.approx(0.005 * np.sqrt(2))
    assert (
        program["frequencyHz"]
        == preview["frequencyHz"]
        == [
            999023.375,
            463867.1875,
            215820.21875,
            99609.234375,
            46435.37109375,
            21533.109375,
            10009.6689453125,
        ]
    )
    assert [t.ticks for t in plan.tones] == [75, 50, 75, 75, 102, 161, 100]
    assert [b.get("dacBand") for b in program["excitationBands"]] == [4, 5, 5, 5, None]
    assert [t.excitation(5).word for t in plan.tones] == [28] * 7
    if automatic == "off":
        assert preview["rangeRequests"][0] == ["780001002300", "750001000000"]
        assert preview["rangeRequests"][3] == ["780001004300", "750001000100"]

    run = queued_sweep(api, sample, row)
    items, opts, state = sessions.load(run.path)
    name, (_, _, _, hz) = items[0]
    assert state == "complete" and opts["conditionsFrom"] == row
    assert hz.tolist() == program["frequencyHz"]
    assert list(map(len, name.frames)) == [12288] * 7
    trace = name.metadata["样品采集核查"]
    assert trace["exit_sequence"] == "sent" and trace["closed"]
    selected = [
        (step["slot"], int(step["request_hex"][8:10], 16))
        for step in trace["steps"]
        if step["slot"] in (43, 74)
    ]
    assert selected[-7:] == [(43, 1), (74, 4), (74, 5), (74, 5), (74, 5), (74, 5), (43, 0)]


def test_mhz_guard_is_checked_before_and_after_device_calibration():
    from voltlab.acquisition import sample_impedance
    from voltlab.experiments import sample_impedance as route
    from voltlab.experiments import sample_route

    plan, program, _ = sample_route.resolve(peer.experiment(high="1000000", low="100000"))
    bounds = dict(minPotentialV=-0.2, maxPotentialV=0.08, maxCurrentA=0.0002)
    with pytest.raises(ValueError, match="交流峰值"):
        route.checked(program, bounds)
    with pytest.raises(ValueError, match="交流峰值"):
        sample_impedance.parameters(plan, program, peer.ROWS, 1.0, bounds)
    with pytest.raises(ValueError, match="保护值"):
        sample_impedance.parameters(plan, dict(program, driveGuardV=0), peer.ROWS, 1.0, bounds)
    assert [p[0] for p, _ in plan.finish(0)][:3] == [11, 1, 43]
    assert [p[0] for p, _ in plan.finish()][:6] == [74, 43, 9, 98, 9, 11]


@pytest.mark.parametrize("sample", ["stop"], indirect=True)
def test_stop_mhz_before_lower_receiver_restores_carrier(api, sample):
    row = peer.experiment(auto="on", high="1000000", low="10000", ppd="5")
    name = _stop_window(api, sample, row)
    assert list(map(len, name.frames)) == [12288] * 3
    trace = name.metadata["样品采集核查"]
    assert [s["slot"] for s in trace["steps"]][-18:-14] == [74, 43, 11, 1]


@pytest.mark.parametrize(
    "method,frequency,size,span,word,gain",
    [
        ("impe", "120", 6152, 10, 289, 100),
        ("impt", "487.75", 6152, 10, 289, 100),
        ("impe", "1000", 6152, 10, 289, 100),
        ("impe", "10000", 12296, 10, 28, 100),
        ("impe", "10001", 12296, 2.5, 28, 10),
        ("impt", "100000", 12296, 2.5, 28, 10),
        ("impt", "1000000", 12296, 2.5, 28, 10),
    ],
)
def test_fixed_fft_receivers_reopen(api, sample, method, frequency, size, span, word, gain):
    from voltlab.experiments import sample_route
    from voltlab.experiments.native_program import compile_requests

    row = peer.experiment(method, freq=frequency)
    plan, program, audit = sample_route.resolve(row)
    preview = compile_requests(audit)
    assert preview["adcSpanV"] == program["adcSpanV"] == span
    assert preview["windowBytes"] == program["windowBytes"] == size
    assert preview["excitationWord"] == program["excitationWord"] == word
    assert preview["voltageGain"] == program["voltageGain"] == gain
    assert preview["analysisHz"] == program["analysisHz"] == plan.receiver.frequency
    if frequency == "120":
        assert program["analysisHz"] == 122.00325775146484
        assert program["synthesizedHz"][0] == 122.00325727462769
    run = queued_sweep(api, sample, row)
    items, settings, state = sessions.load(run.path)
    assert state == "complete" and settings["conditionsFrom"] == row
    assert len(items) == 3
    for name, (kind, x, y, _) in items:
        assert kind == ("ZT" if method == "impt" else "ZE")
        assert len(x) == len(y) == len(name.frames) == (2 if method == "impt" else 5)
        assert all(len(raw) == size for raw in name.frames)
    receipt = items[0][0].metadata["样品采集核查"]
    assert receipt["closed"] and receipt["exit_sequence"] == "sent"
    if method == "impt":
        unselected = [w for w in receipt["series"]["timed_windows"] if not w["stored"]]
        assert len(unselected) == 2
        assert all(len(bytes.fromhex(w["raw_hex"])) == size for w in unselected)


@pytest.mark.parametrize("sample", ["fixed_track"], indirect=True)
@pytest.mark.parametrize("method", ["impe", "impt"])
def test_fixed_fft_repeated_range_changes_keep_all_pilots(api, sample, method):
    from voltlab.experiments import sample_route
    from voltlab.workflow import impedance_receipt

    row = peer.experiment(method, freq="12345", auto="on")
    p, program, audit = sample_route.resolve(row)
    run = queued_sweep(api, sample, row)
    items, _, state = sessions.load(run.path)
    trace = items[0][0].metadata["样品采集核查"]
    shifts = trace["series"]["fixed_changes"]
    assert [(c["window"], c["initial"], c["selected"]) for c in shifts] == [
        (1, 4, 5),
        (1, 5, 6),
        (2, 6, 5),
        (3, 5, 6),
    ]
    expected = [5, 6] if method == "impt" else [6, 5, 6, 6, 6]
    for name, _ in items:
        assert np.allclose(name.source["电流灵敏度 / (A V⁻¹)"], [10.0**-k for k in expected], atol=0)
    if method == "impt":
        assert not trace["series"]["timed_windows"][2]["stored"]
    shifts[1]["pilot_hex"] = peer.fixed_pilot(p.receiver, 0.21).hex()
    with pytest.raises(ValueError, match="换档试读"):
        impedance_receipt.verify(
            p, program, audit, items, trace["envelope"], sessions.describe(run.path), state
        )


@pytest.mark.parametrize("sample", ["stop"], indirect=True)
def test_interleaved_impe_operator_stop_keeps_complete_pairs_and_blocks_restart(api, sample):
    name = _stop_window(api, sample, peer.experiment("impe", freq="500", auto="on"))
    assert list(map(len, name.frames)) == [6152] * 3
    trace = name.metadata["样品采集核查"]
    assert [s["slot"] for s in trace["steps"]].count(100) == 6
    assert trace["closed"] and trace["exit_sequence"] == "sent"


def test_timed_guard_respects_wire_sizes_not_the_stored_point_count():
    from voltlab.acquisition.checks import impt_clock
    from voltlab.experiments import sample_route

    pair = []
    for hz, size in (("487.75", 6152), ("10001", 12296)):
        p, g, _ = sample_route.resolve(peer.experiment("impt", freq=hz, duration="120", zdt="5"))
        clock = impt_clock.Clock(p.spacing_ms, p.duration_ms, interleaved=p.receiver.interleaved)
        assert clock.windows == p.count == g["endpointGuardPoints"]
        assert p.count == 131000 // (size * 10 * 1000 // 115200) + 1
        pair.append(p.count)
    assert pair[0] > pair[1]


@pytest.mark.parametrize("freq", ["400000", "750000", "1000001"])
def test_alias_and_out_of_domain_stop_before_usb(freq):
    from voltlab.experiments import sample_route

    with pytest.raises(ValueError):
        sample_route.resolve(peer.experiment("impt", freq=freq))


def test_fixed_fft_narrow_calibration_and_protection_before_switch():
    from voltlab.acquisition import sample_impedance
    from voltlab.experiments import sample_route

    p, g, _ = sample_route.resolve(peer.experiment("impe", auto="on", freq="12345"))
    limits = dict(minPotentialV=-0.3, maxPotentialV=0.35, maxCurrentA=0.00004)
    rows = [dict(row, zero=z) for row, z in zip(peer.ROWS, (0.01, -0.003, -0.005, 0.006), strict=True)]
    spec, _, _ = sample_impedance.parameters(p, g, rows, 1.0, limits)
    assert spec.calibration(1) == (2.5, -0.003, 1.0, 0.006, 1.0)
    selection = spectral.FixedRange(spec)
    with pytest.raises(IOError, match="电流限值"):
        selection.changed(1, peer.fixed_pilot(p.receiver, 0.5))
    assert not selection.changes and selection.code == 4


@pytest.mark.parametrize(
    "tech,hz,periods,expected",
    [
        ("impe", "50", "1", 50),
        ("impe", "7.3", "3", 10),
        ("impe", "0.0001", "1", 1),
        ("impt", "5", "2", 5),
    ],
)
def test_fixed_phase_complete_with_native_periods(api, monkeypatch, tech, hz, periods, expected):
    row = peer.experiment(tech, freq=hz, zcycles=periods)
    run, wire, status = launch(api, monkeypatch, row)
    assert run.state == "complete", (run.error, wire.at, run.count)
    items, options, state = sessions.load(run.path)
    assert wire.at == len(wire.events) and state == "complete" and options["conditionsFrom"] == row
    name = items[0][0]
    n = 2 if tech == "impt" else 5
    assert status["points"] == n and len(name.frames) == n
    assert {len(raw) for raw in name.frames} == {50}
    assert all(name.source["累加周期数"] == expected)
    assert np.allclose(items[0][1][2], 1000, atol=0.5)
    trace = name.metadata["样品采集核查"]
    assert [s["slot"] for s in trace["steps"]].count(53) == (4 if tech == "impt" else n)
    assert trace["wave"]["selected"] == trace["wave"]["verified"]
    assert not trace["series"]["phase_changes"]
    assert [s["table_bytes"] for s in trace["steps"] if s["slot"] == 23] == [8392]
    assert items[0][0].metadata["低频周期设置"] == int(periods)


@pytest.mark.parametrize("tech", ["impe", "impt"])
@pytest.mark.parametrize("auto", ["off", "on"])
@pytest.mark.parametrize("sample", ["phase_rise"], indirect=True)
def test_fixed_phase_retry_moves_the_next_clock_only(api, sample, tech, auto):
    from voltlab.workflow import impedance_receipt

    row = peer.experiment(tech, freq="23.3", auto=auto)
    calls, rows = sample
    rows[:] = [row]
    _, p = prepare(api, rows)
    result = next_(api, p)
    _, end = finished(api, p, result, timeout=15)
    run, wire = api._session, calls[0]
    assert end["state"] == "complete", (run.error, end, wire.at, run.count)
    items, _, state = sessions.load(run.path)
    name = items[0][0]
    trace = name.metadata["样品采集核查"]
    series = trace["series"]
    assert len(series["phase_changes"]) == 4 and series["phase_prior"] == 8
    assert series["range_code"] == (8 if auto == "on" else 4)
    periods = name.source["累加周期数"]
    assert periods[0] == 23 and np.all(periods[1:] == 41)
    assert all(len(x["raw_hex"]) == 100 for x in series["phase_changes"])
    assert wire.at == len(wire.events)
    series["phase_changes"][1]["selected"] = 7
    with pytest.raises(ValueError, match="相位积分重测"):
        impedance_receipt.verify(
            run.native,
            run.program,
            run.audit,
            items,
            trace["envelope"],
            sessions.describe(run.path),
            state,
        )


@pytest.mark.parametrize("sample", ["phase_wait", "phase_delayed"], indirect=True)
@pytest.mark.parametrize("tech", ["impe", "impt"])
def test_fixed_phase_exit_after_marker_does_not_launch_next_item(api, sample, tech):
    row = peer.experiment(tech, freq="7.3", zcycles="3", auto="on")
    _, out = _interrupt_window(api, sample, row)
    assert out["state"] == "stopped" and not out["error"], out
    items, _, state = sessions.load(api._session.path, single_input=True)
    name = items[0][0]
    trace = name.metadata["样品采集核查"]
    assert state == "stopped" and trace["exit_sequence"] == "sent"
    assert trace["series"]["phase_abort"]["index"] == 4
    assert len(name.frames) == (1 if tech == "impt" else 3)
    assert [x["slot"] for x in trace["steps"]][-17:-15] == [11, 1]
    assert trace["series"]["phase_abort"]["release_ms"] == 100
    if tech == "impt":
        from voltlab.desktop.controllers import history

        reading = history._read(api, api._session.path, {})
        assert reading["closed"] and not reading.get("we1")
        assert [s for s, _ in reading["single"][:4]] == ["采样时间 / s", "|Z| / Ω", "Re / Ω", "Im / Ω"]


@pytest.mark.parametrize("fault", ["raw", "short", "phase_spike", "wave_id"])
def test_fixed_phase_guard_keeps_only_complete_verified_points(api, monkeypatch, fault):
    row = peer.experiment("impe", freq="3.65", zcycles="4", sens="1e-3")
    run, wire, _ = launch(api, monkeypatch, row, fault)
    assert run.state == "error" and run.count == (0 if fault == "wave_id" else 2), (run.error, wire.at)


@pytest.mark.parametrize("hz,slot", [("100.009", 53), ("100.01", 100), ("1000.1", 99)])
def test_fixed_phase_uses_native_binary32_boundary(hz, slot):
    from voltlab.experiments import sample_route
    from voltlab.experiments.native_program import compile_requests

    row = peer.experiment("impe", freq=hz)
    row["fields"].pop("lineHz")
    p, program, audit = sample_route.resolve(row)
    request = compile_requests(audit)
    assert request["primarySlots"] == [slot]
    assert request["windowBytes"] == program["windowBytes"] == p.receiver.size
    if slot == 53:
        assert program["lineHz"] == 50 and program["mode"] == p.mode
        assert request["integrationCycles"] == 100


def test_fixed_phase_divider_words_and_guard_limits():
    import struct

    from voltlab.acquisition.checks import fixed_phase

    rx = fixed_phase.tone(0.001, 1, 4)
    assert rx.divider == 122070
    assert struct.unpack_from("<HH", rx.request(), 10) == (56534, 1)
    assert rx.synthesized == pytest.approx(0.001, rel=0.00002)
    with pytest.raises(ValueError, match="48 位"):
        fixed_phase.tone(0.0001, 100, 8)


@pytest.mark.parametrize(
    ("freq", "duration", "spacing", "elapsed_ms"),
    [
        ("0.001", "86400", "20000", 1_001_000),
        ("0.0001", "500000", "1", 10_001_000),
    ],
)
def test_long_phase_storage_and_real_elapsed(api, monkeypatch, freq, duration, spacing, elapsed_ms):
    row = peer.experiment("impt", freq=freq, duration=duration, zdt=spacing)
    run, wire, status = launch(api, monkeypatch, row, window_ms=elapsed_ms)
    assert run.state == "complete", (run.error, wire.at, len(wire.events), run.count)
    items, options, state = sessions.load(run.path)
    assert state == "complete" and options["conditionsFrom"] == row
    assert run.count == status["points"] == len(items[0][0].frames)
    assert items[0][1][1][-1] >= float(duration)
    logical = items[0][0].source["原厂逻辑时间 / s"]
    assert logical[-2] < float(duration) <= logical[-1]
    assert logical[0] == int(spacing)
    assert items[0][1][1][0] == pytest.approx(
        np.ceil(int(spacing) * 1000 / elapsed_ms) * elapsed_ms / 1000
    )
    assert all(n.frames == items[0][0].frames for n, _ in items)
    assert wire.at == len(wire.events)


@pytest.mark.parametrize(
    ("freq", "auto", "interval", "duration", "elapsed_ms", "fault"),
    [
        ("0.01", "on", "211", "4800", 101_000, "phase_rise"),
        ("2361", "off", "1800", "7200", 600_000, None),
        ("487.75", "on", "10800", "86400", 5_400_000, None),
        ("12345", "on", "1800", "7200", 600_000, "fixed_track"),
    ],
)
def test_long_timed_queue_storage(
    api, sample, monkeypatch, tmp_path, freq, auto, interval, duration, elapsed_ms, fault
):
    import sqlite3

    from voltlab.workflow.storage import project, window_log

    original = peer.transcript

    def fast(row, _, *, clock):
        def advance(seconds):
            clock[0] += seconds

        monkeypatch.setattr(spectral, "sleep", advance)
        return original(row, fault, clock=clock, window_ms=elapsed_ms)

    monkeypatch.setattr(peer, "transcript", fast)
    calls, rows = sample
    rows[:] = [peer.experiment("impt", freq=freq, auto=auto, zdt=interval, duration=duration)]
    g, p = prepare(api, rows)
    started = next_(api, p)
    _, out = finished(api, p, started, timeout=25)
    run = api._session
    assert out["state"] == "complete", (run.error, out)
    assert len(calls) == 1 and calls[0].at == len(calls[0].events)
    step = worklist.load(g["key"])["steps"][0]
    path = worklist.record_path(step)
    items, options, status = sessions.load(path)
    assert status == "complete" and options["conditionsFrom"] == rows[0]

    def verify(items):
        name = items[0][0]
        assert all(n.frames is name.frames for n, _ in items)
        trace = window_log.expand(name.metadata, run.native)
        events = trace["series"]["timed_windows"]
        assert len(name.frames) == sum(x["stored"] for x in events)
        assert all(
            len(bytes.fromhex(x["raw_hex"])) == run.native.receiver.size
            for x in events
            if not x["stored"]
        )
        assert events[-1]["ending"] and len(events) > len(name.frames)
        assert trace["steps"][-1]["complete"]
        if fault:
            assert (
                len(trace["series"]["phase_changes" if fault == "phase_rise" else "fixed_changes"]) >= 2
            )

    verify(items)
    copy = tmp_path / "window-project.vlt"
    project.write(copy, items, {})
    verify(project.read(copy)[0])
    with sqlite3.connect(path) as db:
        db.execute("delete from impt_log where lane=1 and pos=0")
    db.close()
    with pytest.raises(ValueError, match="定时"):
        sessions.load(path)


def _interrupt_timed_record(folder):
    """Run only in a dedicated subprocess, with an injected byte transcript."""
    import os
    from pathlib import Path
    from threading import Event

    import serial

    from voltlab.desktop.app import Api
    from voltlab.workflow.storage import window_log

    destination = Path(folder)
    if destination.name != "private-impt" or any(destination.iterdir()):
        raise ValueError("unexpected test location")

    def forbidden(*args, **kwargs):
        raise AssertionError("no port or station in this test")

    serial.Serial = forbidden
    capture.station.configured = forbidden
    capture.candidates = lambda: ["COM8"]
    capture.device_gate.blocked = lambda port: False
    sessions.home = lambda: destination
    clock = [0.0]
    spectral.perf_counter = lambda: clock[0]
    row = peer.experiment("impt", duration="7200", zdt="1800", freq="2361")
    app = Api()
    binding = peer.transcript(row, clock=clock, window_ms=600000)
    app._capture.sample_binding = binding
    read = binding.wire.read
    writer = window_log.write
    ready = Event()

    def step(size):
        # Hold the next pilot until both unselected windows after the second point are durable.
        if clock[0] == 4800:
            assert ready.wait(4)
        return read(size)

    binding.wire.read = step

    def interrupt(db, meta):
        writer(db, meta)
        stamp = meta[0][6][window_log.FIELD]
        n = stamp["windows"][1]
        if n == 8:
            ready.set()
        if n >= 9:
            assert db.in_transaction
            # Flush dirty pages before simulating abrupt process loss.
            db.execute("pragma cache_size=1")
            db.execute("pragma shrink_memory")
            os._exit(73)

    window_log.write = interrupt
    review = ok(app, "instrumentPlanReview", dict(row=row, scope="sample"))
    ok(
        app,
        "instrumentPlanStart",
        dict(
            port="COM8",
            token=review["token"],
            scope="sample",
            paper={},
            confirmed=True,
            acceptVariableEndpoint=True,
        ),
    )
    app._session.thread.join(15)
    raise AssertionError((app._session.state, app._session.error))


def test_long_capture_recovers_only_committed_windows(tmp_path):
    import subprocess
    import sys
    from hashlib import sha256
    from pathlib import Path

    from voltlab.workflow.storage import window_log

    folder = tmp_path / "private-impt"
    folder.mkdir()
    child = subprocess.run(
        [
            sys.executable,
            "-B",
            "-c",
            "import sys; from tests.desktop.test_sample_impedance import _interrupt_timed_record as run;run(sys.argv[1])",
            str(folder),
        ],
        cwd=Path(__file__).resolve().parents[2],
        timeout=30,
        capture_output=True,
    )
    assert child.returncode == 73, child.stderr.decode(errors="replace")[-500:]
    (path,) = folder.glob("*.vlt")
    before = {f: sha256(f.read_bytes()).digest() for f in folder.iterdir() if f.is_file()}
    items, _, state = sessions.load(path)
    assert state == "incomplete"
    name = items[0][0]
    trace = name.metadata["样品采集核查"]
    assert trace["series"]["spec"]["method"] == "IMPT" and trace["calibration"]["words"]
    assert trace.get("exit_sequence") != "sent"
    receipt = name.metadata[window_log.FIELD]
    windows = receipt.rows("windows")
    assert len(windows) == 8 and [w["stored"] for w in windows] == [
        False,
        False,
        True,
        False,
        False,
        True,
        False,
        False,
    ]
    assert len(name.frames) == 2 and items[0][1][1].tolist() == [1800.0, 3600.0]
    assert all(n.frames is name.frames for n, _ in items)
    saved = iter(name.frames)
    for w in windows:
        raw = next(saved) if w["stored"] else bytes.fromhex(w["raw_hex"])
        assert len(raw) == 12296 and sha256(raw).hexdigest() == w["sha256"]
    assert all(sha256(f.read_bytes()).digest() == digest for f, digest in before.items())


def test_long_timed_clock_validates_late_window_without_materializing_series():
    from voltlab.acquisition import sample_impedance
    from voltlab.workflow.components import SpectralComponents

    row = peer.experiment("impt", freq="487.75", auto="on", duration="500000", zdt="20000")
    plan, _, _ = peer.sample_route.resolve(row)
    receiver = sample_impedance.TimedInput(
        plan.method,
        plan.count,
        plan.frequency,
        0.0,
        1.0,
        0.0,
        1.0,
        external=True,
        code=plan.range_code,
        voltage_gain=plan.ac.gain,
        limits=sample_impedance.Limits(0.001, 0.2),
    )
    pair = peer.fixed_point(plan, 1)
    assert plan.count > 500000
    assert receiver.sample(pair, plan.count)[0].index == plan.count
    with pytest.raises(ValueError, match="点号"):
        receiver.sample(pair, plan.count + 1)
    assert len(SpectralComponents(plan, "elapsed").values) == 26


def test_long_timed_failure_preserves_first_fault_and_separate_shutdown(api, monkeypatch):
    transcript = peer.transcript

    def with_failed_exit(*a, **kw):
        instance = transcript(*a, **kw)
        wire = instance.wire
        wire.events[wire.finish_at] = (b"\x55", b"\x00")
        return instance

    monkeypatch.setattr(peer, "transcript", with_failed_exit)
    row = peer.experiment("impt", freq="487.75", auto="on", duration="86400", zdt="10800")
    run, wire, _ = launch(api, monkeypatch, row, "raw", window_ms=1_800_000)
    assert run.state == "error" and run.count == 0
    assert "原码超出累加范围" in run.error and "退出未确认" in run.error, run.error
    assert run.trace["exit_error"] != run.trace["series"]["failure"]["message"]
    assert run.trace["closed"] and run.trace["exit_sequence"] == "pending"
    assert wire.at == wire.finish_at + 1
    import sqlite3
    from contextlib import closing

    with closing(sqlite3.connect(run.path)) as db:
        assert db.execute("select count(*) from impt_log where lane=1").fetchone()[0] >= 1


@pytest.mark.parametrize(
    "tech,opts,n,first,reads",
    [
        ("impe", dict(freq="25", bias="on", lineHz="60", qt="0.08"), 5, 1, 5),
        ("impt", dict(freq="487.75", bias="on", auto="on"), 2, 1, 4),
        ("impe", dict(freq="100.1", bias="below100"), 5, None, 0),
        ("impe", dict(freq="100", bias="below100"), 5, 1, 5),
        ("eis", dict(high="1000", low="1", ppd="2", bias="below100"), 7, 4, 4),
        ("eis", dict(high="1000", low="1", ppd="2", auto="on", bias="below100"), 7, 4, 4),
        ("eis", dict(auto="on", bias="on"), 6, 1, 7),
        (
            "eis",
            dict(
                high="1000",
                low="1",
                ppd="2",
                sens="1e-4,1e-4,1e-3,1e-4,1e-5,1e-4,1e-5,1e-4,1e-4,1e-4,1e-4",
                bias="on",
            ),
            7,
            1,
            7,
        ),
    ],
)
def test_current_bias_does_not_create_extra_points(api, sample, tech, opts, n, first, reads):
    run = queued_sweep(api, sample, peer.experiment(tech, **opts))
    items, _, state = sessions.load(run.path)
    name = items[0][0]
    trace = name.metadata["样品采集核查"]
    assert state == "complete" and all(len(x.frames) == n for x, _ in items)
    assert run.program["firstBiasPoint"] == first
    monitors = [s for s in trace["steps"] if s.get("bias_read")]
    outputs = [s for s in trace["steps"] if s.get("bias_write")]
    assert len(monitors) == len(outputs) == reads
    if reads:
        assert all(len(s["reply_hex"]) == 8 for s in monitors)
        assert trace["series"]["current_bias"]["count"] == reads
    else:
        assert "current_bias" not in trace["series"]
    if "qt" in opts:
        assert trace["quiet"]["count"] > 0
        assert [int.from_bytes(bytes.fromhex(s["request_hex"])[4:], "little") for s in outputs] == [
            32518,
            32768,
            32518,
            32768,
            32518,
        ]


@pytest.mark.parametrize("sample", ["dc_stop"], indirect=True)
@pytest.mark.parametrize(
    "tech,params",
    [
        ("impe", {}),
        ("eis", {}),
        ("eis", dict(high="1000000", low="1000", ppd="2")),
        ("eis", dict(high="100", low="1", ppd="2")),
    ],
)
def test_current_bias_cancel_between_read_and_write(api, sample, tech, params):
    name = _stop_window(api, sample, peer.experiment(tech, bias="on", **params))
    trace = name.metadata["样品采集核查"]
    assert len(name.frames) == 2 and trace["series"]["current_bias"]["count"] == 3
    assert sum(s.get("bias_write", False) for s in trace["steps"]) == 2
    assert any(s.get("bias_cancelled") for s in trace["steps"])


@pytest.mark.parametrize("sample", ["dc_trip"], indirect=True)
def test_current_bias_trip_blocks_dac_and_next_experiment(api, sample):
    calls, rows = sample
    rows[:] = [peer.experiment("impe", bias="on", freq="25"), peer.experiment()]
    g, p = prepare(api, rows)
    _, out = finished(api, p, next_(api, p), timeout=15)
    assert out["state"] == "stopped" and out["done"] == 0 and "偏置读数" in api._session.error, (
        api._session.error,
        out,
    )
    assert worklist.load(g["key"])["steps"][1]["state"] == "pending"
    assert not api.call("deviceQueueAdvance", p)["ok"] and len(calls) == 1
    assert calls[0].at == len(calls[0].events)
    assert api._session.count == 2


@pytest.mark.parametrize("damage", ["dc_raw", "dc_word", "dc_gap", "dc_count"])
def test_current_bias_queue_blocks_damaged_records(api, sample, monkeypatch, damage):
    calls, rows = sample
    rows[:] = [peer.experiment("impe", freq="25", bias="on"), peer.experiment()]
    _, p = prepare(api, rows)
    start = next_(api, p)
    api._session.thread.join(15)
    assert api._session.state == "complete", api._session.error
    original = sessions.load

    def damaged(*args, **kwargs):
        items, settings, state = original(*args, **kwargs)
        trace = items[0][0].metadata["样品采集核查"]
        steps = trace["steps"]
        j = next(i for i, s in enumerate(steps) if s.get("bias_read"))
        if damage == "dc_raw":
            steps[j]["reply_hex"] = (
                (1 + int.from_bytes(bytes.fromhex(steps[j]["reply_hex"]), "little"))
                .to_bytes(4, "little")
                .hex()
            )
        elif damage == "dc_word":
            steps[j + 1]["request_hex"] = "0b0001000080"
        elif damage == "dc_gap":
            del steps[j : j + 2]
        else:
            trace["series"]["current_bias"]["count"] -= 1
        return items, settings, state

    monkeypatch.setattr(sessions, "load", damaged)
    _, out = finished(api, p, start)
    assert out["state"] == "stopped" and out["error"], out
    assert len(calls) == 1 and not api.call("deviceQueueAdvance", p)["ok"]


def test_current_bias_bound_includes_held_offset_and_gain():
    from voltlab.acquisition.checks import impedance_bias as dc
    from voltlab.acquisition.checks.current_bias import Compensation

    request = dc.measure_request(50)
    zero = (9999 * 32768).to_bytes(4, "little")
    span = (10.0, 0.0, 1.0)
    for sign in (1, -1):
        held = Compensation(4, 0.5 * sign, 32768 + sign * 1600)
        assert dc.adjustment(zero, request, 1.0, span, held, 4, 60e-6).level == sign * 0.5
        with pytest.raises(IOError, match="样品电流限值"):
            dc.adjustment(zero, request, 1.0, span, held, 4, 40e-6)
        with pytest.raises(IOError, match="样品电流限值"):
            dc.adjustment(zero, request, 1.0, span, held, 0x23, 60e-6)
    with pytest.raises(ValueError, match="累加原码"):
        dc.adjustment(bytes(4), request, 1.0, span, Compensation(4), 4, 60e-6)


def test_current_bias_simulation_uses_requested_band():
    from voltlab.acquisition.impedance_trial import _model

    f = np.array([200.0, 100.0, 1.0, 0.01, 0.001])
    for mode, kept in (("below001", 2), ("below1", 3), ("below100", 4)):
        params = dict(amp=5, ei=0.05, impedance="ft", bias=mode)
        *_, dc, removed = _model("eis", params, f, f)
        assert np.all(removed[:-kept] == 0) and np.array_equal(dc[-kept:], removed[-kept:])


@pytest.mark.parametrize("automatic", ["off", "on"])
def test_segmented_sweep_acquires_only_selected_receivers_and_reopens(api, sample, automatic):
    from voltlab.acquisition import impedance_trial
    from voltlab.experiments import sample_route, station
    from voltlab.experiments.native_program import compile_requests
    from voltlab.workflow import impedance_receipt

    row = peer.experiment(
        high="80000",
        low="0.1",
        auto=automatic,
        ppd="3,2,0,4,0,3,2,0,0,0,0",
        avgHigh="1,0.5,0.3",
        avgLow="1.75,2.2,3.5",
        n1="2",
    )
    plan, p, audit = sample_route.resolve(row)
    preview = compile_requests(audit)
    assert preview["bandSettings"] == p["bandSettings"]
    assert [b["points"] for b in p["bandSettings"]] == [0, 3, 0, 4, 0, 3, 2, 0, 0, 0, 0]
    assert p["nominalPoints"] == p["points"] == 12
    assert p["slots"] == [99] * 3 + [100] * 4 + [53] * 5
    assert p["bandSettings"][1]["accumulations"] == 32
    assert p["bandSettings"][3]["accumulations"] == 9
    assert p["bandSettings"][5]["multiplier"] == 4
    fields, n = station.resolve_trial(row, {"eis"})
    assert n == 12
    impedance_trial.trial("eis", fields, n)
    run = queued_sweep(api, sample, row)
    items, opts, state = sessions.load(run.path)
    assert state == "complete" and opts["conditionsFrom"] == row
    name = items[0][0]
    assert len(name.frames) == 12
    assert name.source["累积除数"][:7].tolist() == [32] * 3 + [9] * 4
    saved = name.metadata["样品采集核查"]

    def verify():
        impedance_receipt.verify(
            plan, p, audit, items, saved["envelope"], sessions.describe(run.path), state
        )

    verify()
    for key, other in [("density", [3] * 11), ("averaging", [[1, 1, 1], 2, 1])]:
        stored = saved["series"]["spec"]
        original = stored[key]
        stored[key] = other
        with pytest.raises(ValueError, match="阻抗标定"):
            verify()
        stored[key] = original


@pytest.mark.parametrize(
    "key,value",
    [
        ("ppd", "0,0,0,0,0,0,0,0,0,0,0"),
        ("ppd", "2,3"),
        ("ppd", "1,1,1,1,0.5,1,1,1,1,1,1"),
        ("ppd", "1,1,1,1,101,1,1,1,1,1,1"),
        ("ppd", "1,1,1,1,1,1,1,1,1,1,99"),
        ("avgHigh", "1,0.001,1"),
        ("avgLow", "0,1,1"),
        ("avgHigh", "1,2,nan"),
        ("avgLow", "1,,2"),
    ],
)
def test_band_errors_do_not_fall_back_to_a_global_setting(key, value):
    from voltlab.experiments import sample_route

    with pytest.raises(ValueError):
        sample_route.resolve(peer.experiment(high="800000", low=".00001", **{key: value}))


def test_entire_sweep_search_clamps_each_receiver_instead_of_collapsing_microhertz_points():
    from voltlab.experiments import sample_route

    plan, p, _ = sample_route.resolve(
        peer.experiment(high="80000", low=".00001", ppd="3,3,0,3,3,0,3,0,3,0,3")
    )
    assert plan.count == 19
    assert p["frequencyHz"][-3:] == pytest.approx([4.6415887482e-5, 2.1544346964e-5, 1e-5])
    assert p["bandSettings"][-1]["points"] == 3


@pytest.mark.parametrize("hz", [50, 60])
def test_manual_band_sensitivities_drive_and_reopen(api, sample, hz, monkeypatch):
    from voltlab.acquisition import chi660
    from voltlab.experiments import sample_route
    from voltlab.experiments.native_program import compile_requests
    from voltlab.workflow import impedance_receipt

    # Simulated serial only. Keep the full settling schedule without waiting.
    waiting = []
    monkeypatch.setattr(chi660, "sleep", waiting.append)
    monkeypatch.setattr(spectral, "_settle_phase", lambda ms, cancel: waiting.append(ms / 1000))
    codes = (4, 3, 4, 5, 8, 5, 9, 4, 10, 7, 8)
    row = peer.experiment(
        low="0.00001", high="1000000", ppd="2", lineHz=str(hz), sens="，".join(f"1e-{i}" for i in codes)
    )
    plan, p, audit = sample_route.resolve(row)
    preview = compile_requests(audit)
    assert preview["fixedRangeCodes"] == list(codes)
    assert preview["bandSettings"] == p["bandSettings"]
    assert [b["rangeCode"] for b in p["bandSettings"]] == list(codes)
    assert p["sensitivityAV"] is None
    assert [plan.code_for(t) for t in plan.tones] == [
        c for c, b in zip(codes, p["bandSettings"], strict=True) for _ in range(b["points"])
    ]
    run = queued_sweep(api, sample, row)
    assert sum(waiting) > 0
    items, opts, state = sessions.load(run.path)
    assert state == "complete" and opts["conditionsFrom"] == row
    saved = items[0][0]
    assert len(saved.frames) == plan.count
    assert saved.metadata["分段灵敏度 / (A/V)"] == [10.0**-c for c in codes]
    np.testing.assert_allclose(
        saved.source["电流灵敏度 / (A V⁻¹)"],
        [10.0 ** -plan.code_for(t) for t in plan.tones],
        rtol=2e-7,
        atol=0,
    )
    check = saved.metadata["样品采集核查"]

    def verify():
        impedance_receipt.verify(
            plan, p, audit, items, check["envelope"], sessions.describe(run.path), state
        )

    verify()
    check["series"]["spec"]["manual_codes"][2] = 7
    with pytest.raises(ValueError, match="阻抗标定"):
        verify()
    check["series"]["spec"]["manual_codes"][2] = codes[2]
    saved.metadata["分段灵敏度 / (A/V)"][2] = 1e-7
    with pytest.raises(ValueError):
        verify()


def test_invalid_or_ambiguous_sweep_gains():
    from voltlab.experiments import sample_route

    for text in [
        ",".join(["1e-4"] * 10),
        ",".join(["1e-4"] * 10 + ["1.00001e-5"]),
        ",".join(["1e-4"] * 10 + ["NaN"]),
        ",".join(["1e-4"] * 11 + ["1e-3"]),
    ]:
        with pytest.raises(ValueError):
            sample_route.resolve(peer.experiment(sens=text))
    with pytest.raises(ValueError, match="自动"):
        sample_route.resolve(peer.experiment(sens=",".join(["1e-4"] * 11), auto="on"))


@pytest.mark.parametrize("sample", ["phase_wait"], indirect=True)
def test_pending_manual_gain_uses_interrupted_receiver_not_first_band(api, sample):
    from voltlab.workflow import impedance_receipt

    row = peer.experiment(
        high="50", low=".2", ppd="3", sens="1e-4,1e-4,1e-4,1e-4,1e-4,1e-5,1e-6,1e-4,1e-4,1e-4,1e-4"
    )
    _stop_window(api, sample, row)
    run = api._session
    items, _, state = sessions.load(run.path)
    trace = items[0][0].metadata["样品采集核查"]
    pending = trace["series"]["phase_abort"]
    assert pending["index"] == 4 and pending["code"] == 5
    assert len(items[0][0].frames) == 3 and state == "stopped"

    def verify():
        impedance_receipt.verify(
            run.native,
            run.program,
            run.audit,
            items,
            trace["envelope"],
            sessions.describe(run.path),
            state,
        )

    verify()
    pending["code"] = 4
    with pytest.raises(ValueError, match="量程"):
        verify()


def test_segmented_simulation_respects_selected_current_range():
    from voltlab.acquisition import impedance_trial
    from voltlab.experiments import station

    gains = ["1e-4"] * 11

    def simulate():
        row = peer.experiment(high="80000", low="0.1", ppd="2", sens=",".join(gains))
        return impedance_trial.trial("eis", *station.resolve_trial(row, {"eis"}))

    gains[1] = "1e-3"
    gains[10] = "1e-12"  # inactive
    simulate()
    gains[5] = "1e-12"
    with pytest.raises(ValueError, match="电流超量程"):
        simulate()
