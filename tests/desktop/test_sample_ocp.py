"""Open-circuit output isolation, alert semantics, and continuity on normal USB."""

import numpy as np
import pytest

from tests.desktop.sample_ocp_peer import experiment
from tests.desktop.test_device_sequence import api as api
from tests.desktop.test_device_sequence import confirmed, finished, next_, ok
from tests.desktop.test_sample_sequence import sample as sample
from voltlab.experiments import sample_route
from voltlab.workflow import sessions, worklist
from voltlab.workflow.live_readout import LiveReadout


def prepare(api, sample, row):
    calls, rows = sample
    rows[:] = [row, rows[0]]
    group = ok(api, "deviceQueueReview", dict(title="open-circuit", samples=rows))
    assert group["steps"][0]["plan"]["program"]["alertOnly"]
    assert not calls
    return group, confirmed(api, group)


@pytest.mark.parametrize(
    "interval,duration,n,width",
    [
        ("0.000001", ".001", 1000, 2),
        ("0.000009", ".001", 111, 2),
        ("0.00035", ".035", 100, 2),
        ("0.0025", "1", 400, 2),
        ("0.03", "1.2", 40, 4),
        ("0.4", "2", 5, 5),
    ],
)
def test_ocp_limits_report_but_never_drive_or_stop(api, sample, interval, duration, n, width):
    calls, rows = sample
    row = experiment(dt=interval, duration=duration)
    native, nominal, audit = sample_route.resolve(row)
    assert native == sample_route.resolve(experiment(dt=interval, duration=duration, eh="1.25"))[0]
    assert nominal["alertLowV"] == -0.001 and audit["referenceOffsetV"] == 0.3
    group, p = prepare(api, sample, row)
    _, out = finished(api, p, next_(api, p))
    assert out["state"] == "running", (api._session.error, out)
    path = worklist.record_path(worklist.load(group["key"])["steps"][0])
    items, o, state = sessions.load(path)
    name, (kind, x, y, _) = items[0]
    assert state == "complete" and len(calls) == 1 and len(y) == n and kind == "V"
    assert o["conditionsFrom"] == row and len(name.source[f"原码字节 1–{width} / LE"]) == n
    trace = name.metadata["样品采集核查"]
    assert trace["stop"]["sent"] == (0 if interval == "0.000009" else 2)
    assert name.metadata["每点字节数"] == width
    if native.count_end:
        from voltlab.workflow import sample_receipt

        assert nominal["bufferedReadback"] and nominal["endByCount"]
        assert not trace["stop"]["trailing_bytes"]
        assert trace["steps"][-1]["echo"][-1]["rx"] == "AA"
        trace["steps"][-1]["echo"][-1]["rx"] = "55"
        group = worklist.load(group["key"])
        with pytest.raises(ValueError, match="退出回显"):
            sample_receipt.inspect(group, group["steps"][0], items, o, state, sessions.describe(path))
    assert np.array_equal(x, np.arange(1, n + 1) * float(interval))
    assert np.array_equal(name.source["方案折算电位 / V vs. RHE"], y + 0.3)
    assert np.array_equal(name.source["电位提醒方向"][:3], [0, -1, 1])
    assert "电流方向" not in name.metadata and "接收累积电量 / C" not in name.source
    live = LiveReadout(None).values(items, o["capture"])
    assert "current" not in live and "charge" not in live
    assert live["potential"]["rhe"] == y[-1] + 0.3 and live["potential"][
        "alertCount"
    ] == np.count_nonzero(np.abs(y) > 0.001)
    _, out = finished(api, p, next_(api, p))
    assert out["state"] == "complete" and len(calls) == 2


@pytest.mark.parametrize("sample", ["saturation", "exit"], indirect=True)
def test_ocp_fault_blocks_next_output(api, sample):
    calls, rows = sample
    _, p = prepare(api, sample, experiment())
    _, out = finished(api, p, next_(api, p))
    assert out["state"] == "stopped" and out["done"] == 0
    assert len(calls) == 1 and api._session.error and not api.call("deviceQueueAdvance", p)["ok"]


@pytest.mark.parametrize("sample", ["stop"], indirect=True)
@pytest.mark.parametrize("fields", [{}, {"dt": ".00005", "duration": ".005"}])
def test_ocp_operator_stop(api, sample, fields):
    from time import monotonic, sleep

    calls, _ = sample
    g, p = prepare(api, sample, experiment(**fields))
    started = next_(api, p)
    limit = monotonic() + 4
    while not calls and monotonic() < limit:
        sleep(0.01)
    assert calls and calls[0].ready.wait(5)
    api._session.request_stop()
    _, out = finished(api, p, started, stop=True)
    assert out["state"] == "stopped" and not out["error"] and len(calls) == 1, out
    step = worklist.load(g["key"])["steps"][0]
    items, _, state = sessions.load(worklist.record_path(step))
    assert state == "stopped" and len(items[0][1][1]) == 4
    trace = items[0][0].metadata["样品采集核查"]
    assert trace["stop"]["sent"] == 2 and trace["stop"]["marker_bytes"] == 11


def test_day_plan_streams_without_shortening_the_record(api, sample):
    """Accelerated transport. This is not 24 hours of actual elapsed time."""
    calls, _ = sample
    g, p = prepare(api, sample, experiment(dt="1", duration="86400"))
    r = next_(api, p)
    _, out = finished(api, p, r, timeout=60)
    assert out["state"] == "running", (api._session.error, out)
    first = worklist.load(g["key"])["steps"][0]
    path = worklist.record_path(first)
    items, _, state = sessions.load(path)
    name, (_, x, y, _) = items[0]
    assert state == "complete" and len(calls) == 1
    assert np.array_equal(x, np.arange(1, 86401))
    assert len(y) == 86400 and name.metadata["电位提醒点数"] == 57600
    assert np.array_equal(
        name.source["原码字节 1–5 / LE"], [int.from_bytes(v, "little") for v in calls[0].words]
    )


def test_grid_and_alert_conditions():
    base = experiment()
    for dt, seconds, n, mode in [
        ("0.0027", "2.7", 1000, 2),
        ("0.01", "1", 100, 2),
        ("0.0101", "1.01", 100, 4),
        ("9.998", "99.98", 10, 5),
        ("50", "500000", 10000, 5),
    ]:
        native, v, _ = sample_route.resolve(experiment(dt=dt, duration=seconds))
        assert native.timing.count == v["points"] == n and v["mode"] == mode
        assert native.setup[0][0][0] == 6
        assert native.setup[1][0][-2] == (4 if float(dt) < 0.01 else 5 if float(dt) < 0.1 else 8)
    with pytest.raises(ValueError, match="0.1 ms"):
        sample_route.resolve(experiment(dt="0.00251"))
    with pytest.raises(ValueError, match="262120"):
        sample_route.resolve(experiment(dt=".000001", duration=".262121"))
    native, _, _ = sample_route.resolve(experiment(dt=".000001", duration=".26212"))
    assert native.timing.count == 262120 and native.timing.mode == 0
    with pytest.raises(ValueError, match="µs"):
        sample_route.resolve(experiment(dt=".000011", duration=".005"))
    with pytest.raises(ValueError):
        sample_route.resolve(experiment(eh=base["fields"]["el"]))


@pytest.mark.parametrize("sample", ["prequeued", "exit"], indirect=True)
def test_buffered_ocp_requires_empty_tail_and_all_exit_echoes(api, sample):
    g, p = prepare(api, sample, experiment(dt=".00005", duration=".005"))
    _, out = finished(api, p, next_(api, p))
    assert out["state"] == "stopped" and out["error"] and len(sample[0]) == 1
    first, second = worklist.load(g["key"])["steps"]
    items, _, state = sessions.load(worklist.record_path(first))
    trace = items[0][0].metadata["样品采集核查"]
    assert state == "incomplete" and second["state"] == "pending"
    assert trace["stop"]["sent"] == 0 and trace["closed"]
    assert trace["stop"]["excess_bytes"] == 2 or not trace["steps"][-1]["complete"]


def test_wait_for_buffered_first_word_is_bounded_and_cancellable(monkeypatch):
    from types import SimpleNamespace

    from voltlab.acquisition import ocpt_run
    from voltlab.experiments import sample_ocp

    native, _, _ = sample_route.resolve(experiment(dt=".0003", duration="1.5"))
    spec = sample_ocp.channel(native, [dict(channel=1, span=10.0, zero=0.0, gain=1.0)])
    arrived = []
    now = 0
    delay = 1

    def read(size):
        nonlocal now
        now += delay
        return b"\x00\x80" if now <= 1 else b""

    monkeypatch.setattr(ocpt_run, "perf_counter", lambda: now)
    series = dict(input_only=True, received=0)
    link = SimpleNamespace(trace={"series": series}, port=SimpleNamespace(read=read))
    assert not ocpt_run._collect(link, spec, lambda *p: arrived.append(p), lambda: bool(arrived))
    assert arrived == [(b"\x00\x80", 1)] and series["received"] == 1
    assert link.port.timeout == 0.05
    delay = 3
    with pytest.raises(TimeoutError, match="0/2"):
        ocpt_run._collect(link, spec, lambda *p: pytest.fail("no frame expected"), lambda: False)


@pytest.mark.parametrize("damage", ["raw", "request", "alert", "tail"])
def test_bad_evidence_never_starts_bias(api, sample, monkeypatch, damage):
    calls, _ = sample
    _, p = prepare(api, sample, experiment())
    r = next_(api, p)
    api._session.thread.join(6)
    assert api._session.state == "complete"
    load = sessions.load

    def changed(*a, **kw):
        items, opts, state = load(*a, **kw)
        n = items[0][0]
        trace = n.metadata["样品采集核查"]
        if damage == "request":
            trace["steps"][5]["request_hex"] = "02000000"
        elif damage == "tail":
            trace["stop"]["sent"] = 0
        else:
            key = "电位提醒方向" if damage == "alert" else "原码字节 1–4 / LE"
            n.source[key] = n.source[key].copy()
            n.source[key][1] += 1
        return items, opts, state

    monkeypatch.setattr(sessions, "load", changed)
    _, out = finished(api, p, r)
    assert out["state"] == "stopped" and out["error"] and len(calls) == 1
    assert not api.call("deviceQueueAdvance", p)["ok"]


@pytest.mark.parametrize("sample,prior", [("prequeued", 2), ("inflight", 0)], indirect=["sample"])
def test_ocp_tail_evidence_never_silently_promotes_a_run(api, sample, prior):
    calls, _ = sample
    g, p = prepare(api, sample, experiment(dt="0.005", duration="1"))
    _, out = finished(api, p, next_(api, p))
    assert out["state"] == "stopped" and out["done"] == 0 and len(calls) == 1
    assert not api.call("deviceQueueAdvance", p)["ok"]
    step = worklist.load(g["key"])["steps"][0]
    items, _, state = sessions.load(worklist.record_path(step))
    name, (_, x, _, _) = items[0]
    assert state == "incomplete" and len(x) == 200
    t = name.metadata["样品采集核查"]
    stop = t["stop"]
    assert stop["before_esc"] == prior and stop["after_esc"] == [2, 13]
    assert stop["excess_bytes"] == 2 and stop["marker_bytes"] == 11
    assert t["series"]["final_read_ms"] >= 0 and t["series"]["final_delivery_ms"] >= 0
    assert all(step.get("complete") for step in t["steps"][-14:])
    assert t["exit_sequence"] == "sent" and t["closed"]


@pytest.mark.parametrize("sample,n", [("first", 0), ("second", 1)], indirect=["sample"])
def test_ocp_short_failure_retains_exact_word(api, sample, n):
    import json

    calls, _ = sample
    _, p = prepare(api, sample, experiment())
    _, out = finished(api, p, next_(api, p))
    assert out["state"] == "stopped" and out["done"] == 0
    session = api._session
    path = session.path.with_suffix(".sample-usb.json")
    data = json.loads(path.read_bytes())
    assert data["words"] == [int.from_bytes(w, "little") for w in calls[0].words[:n]]
    assert data["trace"]["series"]["rejected"]["raw_hex"] == calls[0].words[n].hex()
    assert data["count"] == n and data["trace"]["closed"]


@pytest.mark.parametrize("sample", ["matching", "different"], indirect=True)
def test_ocp_guarded_stop_word(api, sample):
    from copy import deepcopy

    from voltlab.workflow import sample_receipt

    calls, _ = sample
    g, p = prepare(api, sample, experiment(dt="0.005", duration="1"))
    _, out = finished(api, p, next_(api, p))
    group = worklist.load(g["key"])
    step = group["steps"][0]
    path = worklist.record_path(step)
    items, o, state = sessions.load(path)
    name, (_, x, _, _) = items[0]
    trace = name.metadata["样品采集核查"]
    assert len(x) == 200 and len(calls) == 1
    if trace["stop"]["tail_hex"].startswith("0000"):
        assert out["state"] == "stopped" and state == "incomplete"
        assert out["error"] and not api.call("deviceQueueAdvance", p)["ok"]
        return
    assert out["state"] == "running" and out["done"] == 1 and not out["error"], out
    assert state == "complete" and "停止阶段" in name.metadata
    summary = sessions.describe(path)
    sample_receipt.inspect(group, step, items, o, state, summary)
    for key, value in (
        ("before_esc", 2),
        ("after_esc", [0, 13]),
        ("first_esc_write_ms", 9),
        ("tail_hex", "00ff" + trace["stop"]["tail_hex"][4:]),
        ("replies", ["55", "aa"]),
    ):
        bad = deepcopy(trace)
        bad["stop"][key] = value
        name.metadata["样品采集核查"] = bad
        with pytest.raises(ValueError):
            sample_receipt.inspect(group, step, items, o, state, summary)
