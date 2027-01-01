"""Ordinary sample pulse scans via the desktop API and USB byte transcript."""

from time import monotonic, sleep

import numpy as np
import pytest

from tests.desktop.sample_steps_peer import experiment
from tests.desktop.test_device_sequence import api as api
from tests.desktop.test_device_sequence import confirmed, finished, next_, ok
from tests.desktop.test_sample_sequence import sample as sample
from voltlab.workflow import sample_bytes, sessions, worklist


def prepare(api, sample, row):
    calls, rows = sample
    rows[:] = [row, rows[0]]
    g = ok(api, "deviceQueueReview", dict(title="Pulse", samples=rows))
    assert g["steps"][0]["plan"]["program"]["control"] == "pulse-scan"
    assert not calls
    return g, confirmed(api, g)


@pytest.mark.parametrize(
    ("method", "fields"), [("swv", {}), ("dpv", {}), ("dnpv", {}), ("npv", {}), ("dnpv", {"open1": "on"})]
)
def test_complete(api, sample, method, fields):
    row = experiment(method, qt="0.06", **fields)
    g, p = prepare(api, sample, row)
    reviewed = g["steps"][0]["plan"]["program"]
    _, out = finished(api, p, next_(api, p))
    assert out["state"] == "running" and not out["error"] and out["done"] == 1, out
    wire = sample[0][0]
    assert wire.at == len(wire.events) and wire.monitored
    g = worklist.load(g["key"])
    step = g["steps"][0]
    items, o, state = sessions.load(worklist.record_path(step), raw_sample_channels=True)
    assert state == "complete" and o["conditionsFrom"] == row
    name, (axis, x, y, _) = items[0]
    assert step["kind"] == axis == "E" and len(x) == 20
    assert name.metadata["样品采集核查"]["stop"]["sent"] == (2 if method == "dnpv" else 0)
    expected = [1] if fields else []
    assert reviewed.get("openPhases", []) == expected
    assert name.metadata.get("每周期开路段序号", []) == expected
    assert len(items) == (3 if method == "swv" else 1)
    for nm, (_, xx, yy, _) in items:
        assert np.array_equal(xx, x)
        assert np.array_equal(nm.source["方案折算电位 / V vs. RHE"], x + 0.3)
        assert np.array_equal(nm.source["方案折算电流密度 / (mA/cm²)"], yy * 4000)
        assert sample_bytes._words(nm, len(x), len(wire.words[0])).tobytes() == b"".join(wire.words)
    if method == "swv":
        assert [n.metadata["通道"] for n, _ in items] == ["差值", "正向", "反向"]
        assert np.array_equal(y, (items[1][1][2] - items[2][1][2]).astype("f"))
        assert np.array_equal(items[1][1][2], name.source["采样分量 1 电流 / A"])
        from voltlab.workflow import sample_receipt

        # A corrupted secondary channel must not be masked by the
        # primary raw digest or by equal differences.
        src = items[-1][0].source
        src["原码字节 5–8 / LE"] = src["原码字节 5–8 / LE"].copy()
        src["原码字节 5–8 / LE"][1] += 1
        with pytest.raises(ValueError, match="脉冲原码重算"):
            sample_receipt.inspect(
                g, step, items, o, state, sessions.describe(worklist.record_path(step))
            )


@pytest.mark.parametrize("sample", ["stop", "part_stop"], indirect=True)
def test_partial(api, sample):
    g, p = prepare(api, sample, experiment("swv"))
    first = next_(api, p)
    until = monotonic() + 5
    while not sample[0] and monotonic() < until:
        sleep(0.01)
    assert sample[0][0].ready.wait(5)
    api._session.request_stop()
    _, out = finished(api, p, first, stop=True)
    assert out["state"] == "stopped" and not out["error"] and len(sample[0]) == 1, out
    step = worklist.load(g["key"])["steps"][0]
    items, _, state = sessions.load(worklist.record_path(step), raw_sample_channels=True)
    assert state == "stopped" and [len(d[1]) for _, d in items] == [4, 4, 4]
    assert items[0][0].metadata["样品采集核查"]["stop"]["sent"] == 2
    assert not api.call("deviceQueueAdvance", p)["ok"]
    if hasattr(sample[0][0], "fragment"):
        from voltlab.workflow import sample_receipt

        trace = items[0][0].metadata["样品采集核查"]
        assert trace["series"]["partial_hex"] == trace["stop"]["partial_hex"] == "34815d10"
        group = worklist.load(g["key"])
        assert group["steps"][1]["state"] == "pending"
        path = worklist.record_path(step)
        settings = sessions.load(path, raw_sample_channels=True)[1]
        for key, value in (("partial_hex", "34815d11"), ("partial_bytes", 3)):
            previous = trace["series"][key]
            trace["series"][key] = value
            with pytest.raises(ValueError):
                sample_receipt.inspect(group, step, items, settings, state, sessions.describe(path))
            trace["series"][key] = previous
        for key, value in (("quiet_ms", 33), ("replies", ["unexpected", "aa"]), ("sent", 1)):
            previous = trace["stop"][key]
            trace["stop"][key] = value
            with pytest.raises(ValueError):
                sample_receipt.inspect(group, step, items, settings, state, sessions.describe(path))
            trace["stop"][key] = previous
        for phase in ("stop", "series"):
            trace[phase].update(partial_hex="34815d10" * 2, partial_bytes=8)
        with pytest.raises(ValueError, match="采样片段"):
            sample_receipt.inspect(group, step, items, settings, state, sessions.describe(path))


@pytest.mark.parametrize("sample", ["overcurrent", "bad_half", "exit"], indirect=True)
def test_bad_channel_or_exit(api, sample):
    g, p = prepare(api, sample, experiment("dpv"))
    _, out = finished(api, p, next_(api, p))
    assert out["error"] and len(sample[0]) == 1
    step, pending = worklist.load(g["key"])["steps"]
    assert pending["state"] == "pending"
    items, _, state = sessions.load(worklist.record_path(step), raw_sample_channels=True)
    name, (_, x, _, _) = items[0]
    assert state == "incomplete"
    if len(x) < 20:
        assert (
            len(x) == 4
            and name.metadata["样品采集核查"]["series"]["rejected"]["raw_hex"]
            == sample[0][0].words[4].hex()
        )


def test_pulse_excursion(api, sample):
    row = experiment("swv", ei="1.00", ef="1.10", amp="50", si="5")
    assert not api.call("deviceQueueReview", dict(title="limit", samples=[row]))["ok"]
    assert not sample[0]


@pytest.mark.parametrize("method", ["dpv", "swv", "npv", "dnpv"])
def test_large_physical_program_not_fixture_size(method):
    from voltlab.experiments import sample_route

    row = experiment(method, ei="-2.2", ef="2.8", si="1")
    _, p, _ = sample_route.resolve(row)
    assert p["points"] == 5000 and p["conversions"] == (1 if method == "npv" else 2)
