"""A stopped phase never invents a paired measurement or starts the next step."""

from threading import Event

import pytest

from tests.desktop import sample_be_peer, sample_psa_peer
from tests.desktop.sample_current_peer import stop_before
from tests.desktop.test_device_sequence import api as api
from tests.desktop.test_device_sequence import finished, next_
from tests.desktop.test_sample_be import prepare
from tests.desktop.test_sample_psa import review
from tests.desktop.test_sample_sequence import sample as sample
from voltlab.desktop.controllers import history
from voltlab.workflow import sequence_receipt, worklist


@pytest.mark.parametrize(
    "stage,points", [(s, n) for s in ("pre", "be", "strip") for n in (0, 1)] + [("deposit", 1)]
)
def test_stop_phase_without_curve(api, sample, monkeypatch, stage, points):
    if stage == "deposit":
        peer = sample_psa_peer
        row = peer.experiment()
        setup = review
        key = "沉积电流 · 电流 / A"
    elif stage == "strip":
        peer = sample_psa_peer
        row = peer.experiment(deposit="0", qt="0")
        setup = review
        key = "溶出电位 · 原始电位 / V"
    else:
        peer = sample_be_peer
        row = peer.experiment(dt=".1", preTime="1.1" if stage == "pre" else "0")
        setup = prepare
        key = ("预电解" if stage == "pre" else "正式电解") + " · 电流 / A"
    event = Event()
    resume = Event()
    original = peer.transcript

    def gate(row, fault):
        if stage == "deposit":
            replay = original(row, "deposition")
            wire = replay.wire
            send = wire.write

            def deposit_then_stop(packet):
                n = send(packet)
                if len(wire.polls) == 1 and not event.is_set():
                    event.set()
                    assert resume.wait(4)
                return n

            wire.write = deposit_then_stop
            return replay
        replay = original(row, "stop_pre" if stage == "pre" else "stop")
        replay.wire.ready = event
        stop_before(replay.wire, points)
        return replay

    monkeypatch.setattr(peer, "transcript", gate)
    g, p = setup(api, sample, row)
    started = next_(api, p)
    run = api._session
    assert event.wait(5), run.error
    run.request_stop()
    resume.set()
    view, out = finished(api, p, started, stop=True)
    assert out["state"] == "stopped" and not out["error"], out
    record = worklist.load(g["key"])
    step, after = record["steps"]
    assert after["state"] == "pending" and step["points"] == (0 if stage == "pre" else points)
    if stage == "pre":
        assert f"预电解 {points} 点" in step["note"] and "正式电解未启动" in step["note"]
    if stage == "deposit":
        assert "沉积 1 点" in step["note"] and "溶出未启动" in step["note"]
    assert not api.call("deviceQueueAdvance", p)["ok"]
    (wire,) = sample[0]
    assert wire.at == len(wire.events) and run.trace["closed"]
    if not points:
        assert view["capture"]["adcEmpty"] and not step["file"]
        assert run.path.with_suffix(".sample-usb.json").is_file()
        return
    path = worklist.record_path(step)
    items, _, state = sequence_receipt.inspect(record, step, path)
    assert state == "stopped" and len(items[0][1][1]) == 1
    info = history._read(api, path, {})
    assert dict(info["single"])[key] == items[0][1][2][0] and info["closed"]
    if stage == "deposit":
        assert not wire.started and not len(items[1][1][1]) and "溶出未启动" in info["warning"]
    if stage == "pre":
        assert len(wire.began) == 1 and not len(items[1][1][1])
        assert "正式电解未启动" in info["warning"]
