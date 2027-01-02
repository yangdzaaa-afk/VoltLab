"""Normal sample queue, paired synthetic ADC words. No serial device."""

from threading import Event

import pytest

from tests.desktop import sample_steps_peer
from tests.desktop import test_sample_sequence as sequence
from tests.desktop.test_device_sequence import api as api
from tests.desktop.test_device_sequence import confirmed, finished, next_, ok
from tests.desktop.test_sample_route import Replay, design
from tests.desktop.test_sample_sequence import sample as sample
from voltlab.acquisition.decoders.adc import single
from voltlab.acquisition.decoders.paired_adc import VOLTAGE
from voltlab.experiments import sample_route
from voltlab.workflow import sample_bytes, sample_receipt, sessions, worklist
from voltlab.workflow.live_readout import LiveReadout


def paired(us):
    row = design()
    row["fields"].update(dt=str(us / 1e6), duration=str(us * 12 / 1e6), aux="on")
    return row


@pytest.mark.parametrize("us,mode", [(5100, 22), (10100, 24), (50001, 24), (220000, 25)])
def test_pair_roundtrip(api, sample, us, mode):
    calls, rows = sample
    rows[:] = [paired(us)]
    offer = ok(api, "deviceQueueReview", dict(title="Pair", samples=rows))
    p = confirmed(api, offer)
    _, result = finished(api, p, next_(api, p))
    assert not result["error"] and result["done"] == 1, result
    (wire,) = calls
    assert wire.index == 12 and wire.at == len(wire.events)
    saved = worklist.load(offer["key"])["steps"][0]
    items, opt, state = sessions.load(worklist.record_path(saved), single_input=True)
    assert state == "complete" and opt["conditionsFrom"] == rows[0]
    name, (_, x, y, _) = items[0]
    assert len(items) == 1 and len(y) == 12 and x[-1] == 12 * us / 1e6
    assert name.metadata["采样模式"] == mode
    width = mode - 20
    for i, raw in enumerate(wire.words):
        assert name.source[f"原码字节 1–{width} / LE"][i] == int.from_bytes(raw[:width], "little")
        assert name.source[f"原码字节 {width + 1}–{2 * width} / LE"][i] == int.from_bytes(
            raw[width:], "little"
        )
        assert name.source[VOLTAGE][i] == pytest.approx((755 - i) * 10 / 32768, abs=2e-6)
    assert name.source["方案折算电流密度 / (mA/cm²)"][-1] == y[-1] * 4000
    readout = LiveReadout("synthetic").values(items, dict(method="i-t", channel=0))
    assert readout["auxiliaryVoltage"]["value"] == name.source[VOLTAGE][-1]
    assert readout["current"]["value"] == y[-1]
    native_dt = single((us // 100) * single(0.0001)) if us < 50000 else single(us / 1e6)
    q = 0
    for value in y:
        q = single(q + value * native_dt)
    assert name.source["接收累积电量 / C"][-1] == q


@pytest.mark.parametrize("us", [5000, 5101, 10001, 49999])
def test_auxiliary_clock_never_rounds_away_points(us):
    with pytest.raises(ValueError, match="辅助"):
        sample_route.resolve(paired(us))


def test_independent_gain_and_missing_second_calibration():
    row = paired(5100)
    native, program, audit = sample_route.resolve(row)
    with pytest.raises(ValueError, match="标定"):
        sample_route.auxiliary_calibration(program, [dict(channel=1, span=10.0)])
    z = dict(zero=0, gain=1)
    second = dict(zero=0.0125, gain=1.002)
    spec = sample_route.channel(native, audit, z, auxiliary=second)
    raw = bytes.fromhex("00800078")
    assert spec.voltage(raw) == single(single(-0.625 - single(0.0125)) / single(1.002))
    assert spec.sample(raw, 0, 0).value == 0.0


@pytest.mark.parametrize("tech", ["it", "ca"])
def test_auxiliary_edited_voltage_cannot_advance(api, sample, monkeypatch, tech):
    calls, rows = sample
    rows[:] = [paired(10000) if tech == "it" else sample_steps_peer.experiment("ca", aux="on"), design()]
    g = ok(api, "deviceQueueReview", dict(title="Compare", samples=rows))
    p = confirmed(api, g)
    launch = next_(api, p)
    api._session.thread.join(8)
    assert api._session.state == "complete", api._session.error
    load = sessions.load

    def edited(*args, **kwargs):
        items, settings, state = load(*args, **kwargs)
        src = items[0][0].source
        src[VOLTAGE] = src[VOLTAGE].copy()
        src[VOLTAGE][2] += 0.25
        return items, settings, state

    monkeypatch.setattr(sessions, "load", edited)
    _, r = finished(api, p, launch)
    assert r["state"] == "stopped" and "辅助电压" in r["error"], r
    assert len(calls) == 1 and not api.call("deviceQueueAdvance", p)["ok"]


@pytest.mark.parametrize("fault", ["stop", "overcurrent", "invalid"])
def test_first_word_is_protected_even_when_second_word_is_late(api, sample, monkeypatch, fault):
    calls, rows = sample
    rows[:] = [paired(250000), design()]
    ready = Event()

    def partial(row, _):
        generator = Replay(row, fault)
        wire = generator.wire
        read = wire.read

        def receive(size):
            if getattr(wire, "streaming", False) and wire.index == 4 and not wire.data:
                if ready.is_set():
                    assert fault == "stop", "must trip on primary word before requesting more bytes"
                    wire.release.wait(0.01)
                    return b""
                ready.set()
                return wire.words[4][:7] if fault != "invalid" else wire.words[4][:5] + b"\xff" * 5
            return read(size)

        wire.read = receive
        return generator

    monkeypatch.setattr(sequence, "Replay", partial)
    g = ok(api, "deviceQueueReview", dict(title="Interruption", samples=rows))
    p = confirmed(api, g)
    launch = next_(api, p)
    assert ready.wait(6), api._session.error
    if fault == "stop":
        api._session.request_stop()
    _, r = finished(api, p, launch, stop=fault == "stop")
    assert r["state"] == "stopped" and not api.call("deviceQueueAdvance", p)["ok"]
    (wire,) = calls
    run = api._session
    assert run.count == 4 and wire.at == len(wire.events)
    assert run.trace["closed"] and run.trace["exit_sequence"] == "sent"
    if fault != "stop":
        rejected = run.trace["series"]["rejected"]
        if fault == "overcurrent":
            assert "电流限值" in run.error and rejected["primary"]
            assert rejected["raw_hex"] == wire.words[4][:7].hex()
        else:
            assert "累加范围" in run.error and rejected["raw_hex"].endswith("ff" * 5)
        return
    assert not r["error"], r
    group = worklist.load(g["key"])
    step = group["steps"][0]
    path = worklist.record_path(step)
    items, opt, state = sessions.load(path, single_input=True)
    summary = sessions.describe(path)
    sample_receipt.inspect(group, step, items, opt, state, summary)
    trace = items[0][0].metadata["样品采集核查"]
    assert sample_bytes.pending_window(trace) == wire.words[4][:7]
    assert len(items[0][0].source[VOLTAGE]) == 4
    trace["series"]["unfinished_sha256"] = "0" * 64
    with pytest.raises(ValueError, match="摘要|原码"):
        sample_receipt.inspect(group, step, items, opt, state, summary)


@pytest.mark.parametrize(
    "tech,rate,si,auto,mode,width",
    [
        ("cv", "119", "2", False, 42, 2),
        ("lsv", "97", "2", False, 44, 4),
        ("cv", "1.25", "2", False, 45, 5),
        ("lsv", "13", ".2", False, 46, 5),
        ("cv", "13", ".5", False, 46, 5),
        ("cv", "0.25", "1", False, 46, 5),
        ("lsv", "1.4", "2", True, 54, 5),
        ("cv", "9.7", "2", True, 54, 5),
    ],
)
def test_sweeps_reopen_each_pair_and_correct_primary(api, sample, tech, rate, si, auto, mode, width):
    from tests.desktop.test_sample_scan import scan

    calls, rows = sample
    row = scan(tech, auto)
    row["fields"].update(aux="on", qt=".025", si=si, v=rate)
    if tech == "lsv":
        row["fields"]["ef"] = ".226"
    else:
        row["fields"].update(eh=".274", el=".226", cl="2")
    rows[:] = [row]
    native, program, audit = sample_route.resolve(row)
    offer = ok(api, "deviceQueueReview", dict(title="Paired ramps", samples=rows))
    permit = confirmed(api, offer)
    _, r = finished(api, permit, next_(api, permit))
    assert not r["error"] and r["done"] == 1, r
    (wire,) = calls
    assert wire.at == len(wire.events) and wire.index == native.reads * native.timing.count
    s = worklist.load(offer["key"])["steps"][0]
    items, _, state = sessions.load(worklist.record_path(s))
    [(name, (_, x, y, _))] = items
    assert name.metadata["采样模式"] == mode and state == "complete"
    assert program["auxiliaryVoltage"] and program["automatic"] == auto
    assert len(name.source[VOLTAGE]) == len(x) == len(y) == program["points"]
    assert name.metadata["每点字节数"] == native.reads * 2 * width
    data = name.source
    assert ("量程码" in data) == auto
    if auto:
        assert list(data["量程码"]) == [t[0] for t in wire.words[native.reads - 1 :: native.reads]]
    # Uniform averaging at fixed range, final conversion on a tagged window.
    v = 249 + (native.reads - 1) * (1 if auto else 0.5)
    assert data[VOLTAGE][0] == pytest.approx(v * 10 / 32768, abs=2e-6)
    assert data["方案折算电位 / V vs. RHE"][-1] == x[-1] + audit["referenceOffsetV"]
    for i in range(native.reads * 2):
        label = f"原码字节 {i * width + 1}–{(i + 1) * width} / LE"
        a = i % 2 * width
        assert data[label][0] == int.from_bytes(wire.words[i // 2][a : a + width], "little")
    sample_bytes.verify(items)


@pytest.mark.parametrize("fault", ["trip", "tag", "aux_tag", "stop"])
def test_bad_or_interrupted_pair_stops_sequence(api, sample, monkeypatch, fault):
    from tests.desktop.test_sample_scan import peer, scan

    calls, rows = sample
    row = scan("lsv", True)
    row["fields"].update(aux="on", si="4")
    rows[:] = [row, design()]
    ready = Event()

    def factory(r, _):
        result = peer(r, None if fault == "stop" else fault)
        if fault == "stop":
            wire = result.wire
            read = wire.read

            def interrupted(size):
                if getattr(wire, "streaming", False) and wire.index == 9 and not wire.data:
                    if not ready.is_set():
                        ready.set()
                        return wire.words[9][:8]
                    wire.release.wait(0.01)
                    return b""
                return read(size)

            wire.read = interrupted
        return result

    monkeypatch.setattr(sequence, "peer", factory)
    offer = ok(api, "deviceQueueReview", dict(title="Pending pair", samples=rows))
    p = confirmed(api, offer)
    launch = next_(api, p)
    if fault == "stop":
        assert ready.wait(7), api._session.error
        api._session.request_stop()
    _, result = finished(api, p, launch, stop=fault == "stop")
    (wire,) = calls
    assert result["state"] == "stopped" and not api.call("deviceQueueAdvance", p)["ok"], result
    run = api._session
    assert wire.at == len(wire.events) and run.trace["closed"] and run.trace["exit_sequence"] == "sent"
    if fault != "stop":
        assert run.count == 1 and run.error and "rejected" in run.trace["series"]
        assert ("电流限值" if fault == "trip" else "量程码") in run.error
        return
    assert run.count == 2 and not result["error"], result
    group = worklist.load(offer["key"])
    current = group["steps"][0]
    path = worklist.record_path(current)
    items, settings, state = sessions.load(path)
    sample_receipt.inspect(group, current, items, settings, state, sessions.describe(path))
    trace = items[0][0].metadata["样品采集核查"]
    assert sample_bytes.pending_window(trace) == wire.words[8] + wire.words[9][:8]
    assert len(items[0][0].source[VOLTAGE]) == 2


@pytest.mark.parametrize(
    "tech,rate,step,reason",
    [
        ("cv", "250", "2", "250 mV/s"),
        ("lsv", "1.25", ".3", "接收窗"),
        ("cv", ".001", "2", "接收窗"),
    ],
)
def test_incompatible_auxiliary_timing_cannot_fall_back(api, sample, tech, rate, step, reason):
    from decimal import Decimal

    from tests.desktop.test_sample_scan import scan

    calls, rows = sample
    row = scan(tech)
    if tech == "lsv":
        row["fields"]["ef"] = str(Decimal(".25") - Decimal(100) * Decimal(step) / 1000)
    row["fields"].update(v=rate, si=step, aux="on")
    rows[:] = [row]
    denied = api.call("instrumentPlanReview", dict(row=row, scope="sample"))
    assert not denied["ok"] and reason in denied["error"], denied
    assert not api.call("deviceQueueReview", dict(title="Unsupported", samples=rows))["ok"]
    assert not calls and row["fields"]["aux"] == "on"


@pytest.mark.parametrize("us,mode", [(5000, 24), (131872, 24), (131873, 25), (260000, 25)])
def test_ca_pair_reopens_both_inputs(api, sample, us, mode):
    calls, rows = sample
    rows[:] = [sample_steps_peer.experiment("ca", aux="on", fast=str(us / 1e6), pulse=str(us * 12 / 1e6))]
    g = ok(api, "deviceQueueReview", dict(title="CA", samples=rows))
    p = confirmed(api, g)
    _, r = finished(api, p, next_(api, p))
    assert not r["error"] and r["done"] == 1, r
    (wire,) = calls
    assert wire.index == 36 and wire.at == len(wire.events)
    step = worklist.load(g["key"])["steps"][0]
    items, opt, state = sessions.load(worklist.record_path(step))
    assert state == "complete" and opt["conditionsFrom"] == rows[0]
    name, (kind, x, y, _) = items[0]
    assert kind == "t" and name.metadata["采样模式"] == mode
    width = mode - 20
    assert len(x) == len(y) == len(name.source[VOLTAGE]) == 36
    dt = single(us / 1e6)
    q = 0
    for i, raw in enumerate(wire.words):
        assert x[i] == single(dt * (i + 1))
        assert name.source[f"原码字节 1–{width} / LE"][i] == int.from_bytes(raw[:width], "little")
        assert name.source[f"原码字节 {width + 1}–{2 * width} / LE"][i] == int.from_bytes(
            raw[width:], "little"
        )
        assert name.source["阶跃序号"][i] == 1 + i // 12
        assert name.source[VOLTAGE][i] == pytest.approx(
            (28 if (i // 5) % 2 == 0 else 5) * 10 / 32768, abs=2e-6
        )
        q = single(q + y[i] * dt)
        assert name.source["接收累积电量 / C"][i] == q
    readout = LiveReadout("synthetic").values(items, dict(method="CA", channel=0))
    assert readout["auxiliaryVoltage"]["value"] == name.source[VOLTAGE][-1]


def test_ca_pair_keeps_user_interval_and_cannot_drop_second_input():
    ca = sample_steps_peer.experiment
    n, _, a = sample_route.resolve(ca("ca", aux="on", fast=".01", pulse="640", count="2"))
    assert n.timing.count == 128000 and n.timing.mode == 24
    with pytest.raises(ValueError, match="标定"):
        sample_route.channel(n, a, dict(zero=0, gain=1))
    with pytest.raises(ValueError, match="128000"):
        sample_route.resolve(ca("ca", aux="on", fast=".005", pulse="250", count="4"))
    with pytest.raises(ValueError):
        sample_route.resolve(ca("ca", aux="on", fast=".00499"))


@pytest.mark.parametrize("sample", ["part_trip"], indirect=True)
def test_ca_first_word_overcurrent_stops_before_next_read(api, sample):
    calls, rows = sample
    rows[:] = [sample_steps_peer.experiment("ca", aux="on"), design()]
    g = ok(api, "deviceQueueReview", dict(title="CA trip", samples=rows))
    p = confirmed(api, g)
    _, r = finished(api, p, next_(api, p))
    assert r["state"] == "stopped" and "电流限值" in r["error"], r
    (wire,) = calls
    run = api._session
    assert run.count == 4 and wire.at == len(wire.events)
    rejected = run.trace["series"]["rejected"]
    assert rejected["primary"] and rejected["raw_hex"] == wire.fragment.hex()
    assert run.trace["closed"] and run.trace["exit_sequence"] == "sent"
    assert not api.call("deviceQueueAdvance", p)["ok"]
