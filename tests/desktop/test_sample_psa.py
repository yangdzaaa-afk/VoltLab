"""Stripping uses a tagged endpoint; stage lengths cannot come from the preview."""

from time import monotonic, sleep

import numpy as np
import pytest

from tests.desktop.sample_psa_peer import experiment
from tests.desktop.test_device_sequence import api as api
from tests.desktop.test_device_sequence import confirmed, finished, next_, ok
from tests.desktop.test_sample_sequence import sample as sample
from voltlab.experiments import sample_route
from voltlab.workflow import sample_bytes, sequence_receipt, sessions, worklist


def review(api, sample, row):
    calls, rows = sample
    rows[:] = [row, rows[0]]
    g = ok(api, "deviceQueueReview", dict(title="strip", samples=rows))
    assert not calls and g["steps"][0]["plan"]["ending"] == "device-tagged-end"
    return g, confirmed(api, g)


@pytest.mark.parametrize("params", [{}, dict(deposit="0", qt="0", ei=".43", ef=".23", dt=".005")])
def test_tagged_end(api, sample, params):
    row = experiment(**params)
    g, permit = review(api, sample, row)
    _, out = finished(api, permit, next_(api, permit))
    assert out["done"] == 1 and out["state"] == "running", (
        out,
        api._session.error,
        api._session.trace.get("series", {}).get("failure"),
    )
    (wire,) = sample[0]
    group = worklist.load(g["key"])
    s = group["steps"][0]
    items, opts, state = sequence_receipt.inspect(group, s, worklist.record_path(s))
    assert opts["conditionsFrom"] == row and state == "complete"
    assert len(items) == 1 + bool(wire.polls)
    name, (kind, x, y, _) = items[-1]
    t = name.metadata["样品采集核查"]
    assert kind == "V" and len(x) == 16
    assert np.array_equal(name.source["方案折算电位 / V vs. RHE"], y + 0.3)
    assert sample_bytes._words(name, len(y), len(wire.words[0])).tobytes() == b"".join(wire.words[:-1])
    assert t["series"]["terminal_hex"] == "63" and t["stop"]["sent"] == 0
    assert t["exit_sequence"] == "sent" and t["closed"] and wire.at == len(wire.events)
    assert t["series"]["endpoint"] == dict(
        deposition=len(wire.polls), stripping=16, ending="device-tagged-end"
    )
    if wire.polls:
        name, (kind, x, y, _) = items[0]
        assert kind == "t" and len(x) == len(wire.polls) > 1
        assert sample_bytes._words(name, len(y), 4).tobytes() == b"".join(wire.polls)
        assert np.array_equal(name.source["方案折算电流密度 / (mA/cm²)"], y * 4000)
        assert name.source["首末点间梯形积分 / C"][-1] == pytest.approx(
            np.sum(np.diff(x) * (y[:-1] + y[1:]) * 0.5)
        )
    assert len(sessions.load(worklist.record_path(s))[0]) == len(items)


@pytest.mark.parametrize(
    "sample",
    ["stop", "deposition", "trip", "tag", "missing", "empty", "exit", "window", "half"],
    indirect=True,
)
def test_stop_or_fault_never_starts_the_next_sample(api, sample, request):
    f = request.node.callspec.params["sample"]
    calls, _ = sample
    row = experiment(
        deposit="2" if f == "deposition" else ".12", psaGuard=".25" if f == "window" else "3"
    )
    g, p = review(api, sample, row)
    started = next_(api, p)
    run = api._session
    cancelled = f in ("stop", "deposition", "half")
    if cancelled:
        until = monotonic() + 6
        while not calls and monotonic() < until:
            sleep(0.01)
        assert calls and calls[0].ready.wait(5)
        run.request_stop()
    _, out = finished(api, p, started)
    assert out["state"] != "running" and not api.call("deviceQueueAdvance", p)["ok"]
    (wire,) = calls
    group = worklist.load(g["key"])
    assert group["steps"][1]["state"] == "pending"
    items, _, state = sessions.load(run.path, raw_sample_channels=True)
    assert state == ("stopped" if cancelled else "incomplete"), (run.error, out)
    t = items[0][0].metadata["样品采集核查"]
    s = t["series"]
    assert t["closed"] and (t["exit_sequence"] == "sent") == (f != "exit")
    if cancelled:
        assert not run.error and not out.get("error"), out
        sequence_receipt.inspect(group, group["steps"][0], run.path)
    if f in ("trip", "deposition"):
        assert not wire.started and not s["launched"] and not len(items[1][1][1])
        if f == "trip":
            assert "沉积电流" in run.error and s["rejected"]["raw_hex"] == wire.polls[-1].hex()
        else:
            assert "溶出未启动" in items[0][0].metadata["停止阶段"]
    elif f == "exit":
        assert "退出未确认" in run.error
    elif f == "empty":
        assert s["terminal_hex"] == "63" and not len(items[-1][1][1]) and t["stop"]["sent"] == 0
    else:
        assert t["stop"]["sent"] == 2 and "terminal_hex" not in s
        if f == "half":
            assert len(s["partial_hex"]) == 2 and len(s["undelivered_hex"]) == 10
            assert len(items[-1][1][1]) == 4
        if f in ("window", "tag"):
            assert s["rejected"]["raw_hex"] == wire.words[10 if f == "window" else 3].hex()
        elif f == "missing":
            assert "超时" in run.error


@pytest.mark.parametrize("sample", ["once"], indirect=True)
def test_one_stripping_word_is_saved_without_fabricating_a_curve(api, sample):
    g, p = review(api, sample, experiment())
    _, out = finished(api, p, next_(api, p))
    assert out["done"] == 1, (out, api._session.error)
    items, _, state = sessions.load(api._session.path, raw_sample_channels=True)
    assert state == "complete" and len(items) == 2 and len(items[-1][1][1]) == 1
    plotted, _, _ = sessions.load(api._session.path)
    assert len(plotted) == 1 and plotted[0][1][0] == "t"


def test_limits_timebase_and_legacy_plan(api, sample):
    row = experiment()
    old = experiment()
    del old["fields"]["psaGuard"]
    _, prev, _ = sample_route.resolve(old)
    assert not prev["guardExplicit"]
    plan, p, a = sample_route.resolve(row)
    assert a["operationalPlan"]["fields"]["current"] == "0.06"
    assert p["requestedMA"] == pytest.approx(0.06) and p["guardPoints"] == 120
    assert p["depositionV"] == pytest.approx(-0.06) and p["endpointV"] == pytest.approx(0.06)
    for change in (
        dict(psaGuard="1.002"),
        dict(ei="1.4"),
        dict(current="8"),
        dict(dt=".0001"),
        dict(deposit=".0005"),
        dict(deposit=".018"),
        dict(qt=".00001"),
        dict(current=".002"),
    ):
        assert not api.call("instrumentPlanReview", dict(scope="sample", row=experiment(**change)))[
            "ok"
        ], change
    assert not sample[0]


def test_edited_columns_and_missing_terminator_block_handoff(api, sample):
    from copy import deepcopy

    from voltlab.workflow import sample_receipt

    g, p = review(api, sample, experiment())
    _, out = finished(api, p, next_(api, p))
    assert out["done"] == 1
    group = worklist.load(g["key"])
    step = group["steps"][0]
    path = worklist.record_path(step)
    original, options, state = sequence_receipt.inspect(group, step, path)
    info = sessions.describe(path)
    for j, column in [
        (0, "原码字节 1–4 / LE"),
        (0, "沉积读数时刻 / ms"),
        (0, "原厂监测电量 / C"),
        (1, "原码字节 1–5 / LE"),
        (1, "方案折算电位 / V vs. RHE"),
    ]:
        items = deepcopy(original)
        items[j][0].source[column][0] += 1
        with pytest.raises(ValueError):
            sample_receipt.inspect(group, step, items, options, state, info)
    for n, _ in original:
        n.metadata["样品采集核查"]["series"].pop("terminal_hex", None)
    with pytest.raises(ValueError):
        sample_receipt.inspect(group, step, original, options, state, info)


@pytest.mark.parametrize("sample", ["duplicate", "lost_aa", "wrong_aa", "trailing"], indirect=True)
def test_monitor_requires_confirmed_aa_before_command_body(api, sample, request):
    fault = request.node.callspec.params["sample"]
    group, permit = review(api, sample, experiment(deposit=".20"))
    _, out = finished(api, permit, next_(api, permit))
    (wire,) = sample[0]
    g = worklist.load(group["key"])
    s = g["steps"][0]
    t = api._session.trace
    if fault == "duplicate":
        assert out["done"] == 1 and out["state"] == "running", api._session.error
        items, _, state = sequence_receipt.inspect(g, s, worklist.record_path(s))
        assert state == "complete" and len(items[0][1][1]) == len(wire.polls)
        (event,) = items[0][0].metadata["样品采集核查"]["series"]["monitor_echoes"]
        assert event["poll"] == 3 and event["echo"][-1]["rx"] == "55AA"
        return
    assert not wire.started and len(wire.polls) == 2
    assert out["state"] != "running" and not api.call("deviceQueueAdvance", permit)["ok"]
    failure = t["series"]["failed_transaction"]
    assert failure["slot"] == 7 and not failure["body_started"]
    assert failure["echo"][-1]["rx"] == {"lost_aa": "55", "wrong_aa": "55AB", "trailing": "55AA"}[fault]
    assert not t["steps"][-1]["complete"] and t["closed"] and t["exit_sequence"] == "pending"
