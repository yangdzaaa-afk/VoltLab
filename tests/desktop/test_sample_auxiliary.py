"""Normal sample queue, paired synthetic ADC words. No serial device."""

from threading import Event

import pytest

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


def test_auxiliary_edited_voltage_cannot_advance(api, sample, monkeypatch):
    calls, rows = sample
    rows[:] = [paired(10000), design()]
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
