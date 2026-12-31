"""Multi-rate SSF in the ordinary external acquisition workflow."""

from time import monotonic, sleep

import numpy as np
import pytest

from tests.desktop.sample_steps_peer import experiment
from tests.desktop.test_device_sequence import api as api
from tests.desktop.test_device_sequence import finished, next_
from tests.desktop.test_sample_sequence import sample as sample
from tests.desktop.test_sample_sine import review
from voltlab.data.bench import segment_curves
from voltlab.experiments import sample_route
from voltlab.experiments.native_program import compile_requests
from voltlab.experiments.operating_plan import compile_operating_plan
from voltlab.workflow import sample_bytes, sequence_receipt, ssf_sample, stages, worklist
from voltlab.workflow.live_readout import LiveReadout


@pytest.mark.parametrize("interval,hold_width", [(".015", 4), (".0005", 3)])
def test_reopen(api, sample, interval, hold_width):
    row = experiment("ssf", qt=".09", dt=interval)
    g, p = review(api, sample, row)
    _, out = finished(api, p, next_(api, p))
    assert out["state"] == "running" and out["done"] == 1 and not out["error"], (out, api._session.error)
    (wire,) = sample[0]
    assert wire.monitored and wire.started and wire.at == len(wire.events)
    g = worklist.load(g["key"])
    step = g["steps"][0]
    items, opts, state = sequence_receipt.inspect(g, step, worklist.record_path(step))
    assert opts["conditionsFrom"] == row and state == "complete"
    name, (kind, x, y, _) = items[0]
    src = name.source
    assert kind == "t" and np.all(np.diff(x) > 0) and np.isclose(x[-1], 1.18)
    assert list(ssf_sample.frames(name, len(x))) == wire.words
    assert np.array_equal(src["方案折算电位 / V vs. RHE"], src["设定电位 / V"] + 0.3)
    assert np.array_equal(src["方案折算电流密度 / (mA/cm²)"], y * 4000)
    trace = name.metadata["样品采集核查"]
    assert trace["closed"] and trace["exit_sequence"] == "sent" and trace["stop"]["sent"] == 0
    assert trace["series"]["conversions"] == sum(src["原码个数"])
    assert set(src["本点字节数"]) == {8, 4, hold_width}
    for step_id in range(1, 5):
        idx = np.flatnonzero(src["程序段号"] == step_id)
        assert np.array_equal(src["段内点号"][idx], np.arange(1, len(idx) + 1))
        q = src["阶跃段内累积电量 / C"][idx]
        if step_id % 2:
            assert not np.any(q)
        else:
            assert q[0] == np.float32(y[idx[0]] * np.float32(interval))
    report = stages.statistics(items, dict(ref=row["ref"]))
    assert report["complete"] == report["received"] == 4 and report["shift"] == 0.3
    for mode, slots in (("ssfSweep", (1, 3)), ("ssfHold", (2, 4))):
        axes, curves, _ = segment_curves(items, dict(mode=mode, ref=row["ref"]))
        assert ("RHE" in axes[0]) == (mode == "ssfSweep")
        for (_, a, b, _), slot in zip(curves, slots, strict=True):
            mask = src["程序段号"] == slot
            assert np.array_equal(b, y[mask])
            key = "方案折算电位 / V vs. RHE" if slot % 2 else "段内时间 / s"
            assert np.allclose(a, src[key][mask], rtol=0, atol=2e-15)
    readout = LiveReadout(None).values(items, dict(method="SSF"))
    assert readout["potential"]["rhe"] == src["方案折算电位 / V vs. RHE"][-1]
    assert readout["charge"]["value"] == src["阶跃段内累积电量 / C"][-1]
    src["原码 1 / uint32 LE"] = src["原码 1 / uint32 LE"] + 1
    with pytest.raises(ValueError):
        sample_bytes.verify(items)


@pytest.mark.parametrize(
    "sample,fields,width",
    [
        ("part_stop", {}, 4),
        ("part_stop", dict(sequence=".26:.32:600:.25:.15"), 2),
        ("part_stop", dict(sequence=".32:.32:10:.25:.15", dt=".0005"), 3),
    ],
    indirect=["sample"],
)
def test_cancel_incomplete_frame(api, sample, fields, width):
    g, p = review(api, sample, experiment("ssf", **fields))
    start = next_(api, p)
    deadline = monotonic() + 5
    while not sample[0] and monotonic() < deadline:
        sleep(0.01)
    (wire,) = sample[0]
    assert wire.ready.wait(4)
    api._session.request_stop()
    _, out = finished(api, p, start, stop=True)
    assert not out["error"] and out["state"] == "stopped", out
    g = worklist.load(g["key"])
    first, second = g["steps"]
    assert second["state"] == "pending" and wire.at == len(wire.events)
    items, _, state = sequence_receipt.inspect(g, first, worklist.record_path(first))
    assert state == "stopped" and len(items[0][1][1]) == 4
    trace = items[0][0].metadata["样品采集核查"]
    assert trace["stop"]["partial_hex"] == wire.fragment.hex()
    assert trace["stop"]["ssf_word_bytes"] == width
    assert trace["stop"]["sent"] == 2 and trace["exit_sequence"] == "sent"


@pytest.mark.parametrize("sample", ["overcurrent", "part_trip", "exit"], indirect=True)
def test_protect_before_averaging_and_block_next(api, sample):
    g, p = review(api, sample, experiment("ssf"))
    _, out = finished(api, p, next_(api, p))
    assert out["error"] and len(sample[0]) == 1
    assert worklist.load(g["key"])["steps"][1]["state"] == "pending"
    (wire,) = sample[0]
    if wire.events[-1][0] != b"exit mismatch":
        assert wire.at == len(wire.events)
        assert "电流保护" in out["error"]
        assert api._session.count == 4


def test_high_speed_encoding_does_not_authorize_deferred_reads(api, sample):
    row = experiment("ssf", sequence=".33:.21:4200:.28:.005", dt=".00025")
    preview = compile_requests(compile_operating_plan(row))
    assert preview["deferredSegments"] == [1, 2] and not preview["dispatchable"]
    with pytest.raises(ValueError, match="事后回读"):
        sample_route.resolve(row)
    for seq in (".30:.22:50:1.2:.06", ".32:.221:10:.4:.09"):
        assert not api.call(
            "deviceQueueReview", dict(title="invalid", samples=[experiment("ssf", sequence=seq)])
        )["ok"]
    assert not sample[0]
