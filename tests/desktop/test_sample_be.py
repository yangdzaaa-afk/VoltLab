"""Ordinary BE, with two independent streams and approved conditions."""

from dataclasses import replace
from time import monotonic, sleep

import numpy as np
import pytest

from tests.desktop.sample_be_peer import experiment
from tests.desktop.test_device_sequence import api as api
from tests.desktop.test_device_sequence import confirmed, finished, next_, ok
from tests.desktop.test_sample_sequence import sample as sample
from voltlab.acquisition import sample_route as bindings
from voltlab.experiments import native_program, sample_be, sample_route
from voltlab.workflow import coulometry, sequence_receipt, sessions, worklist


def prepare(api, sample, row, *, max_current=0.0003):
    calls, rows = sample
    rows[:] = [row, rows[0]]
    api._capture.sample_binding = bindings.LocalBinding(
        replace(api._capture.sample_binding.profile, max_current=max_current)
    )
    g = ok(api, "deviceQueueReview", dict(title="BE", samples=rows))
    assert not calls and g["steps"][0]["plan"]["program"]["control"] == "electrolysis"
    return g, confirmed(api, g)


@pytest.mark.parametrize(
    "sample,changed",
    [
        (None, {}),
        ("negative", dict(dt="0.15", auto="off", charge=".000025")),
        ("ratio", dict(charge="", ratio="50")),
        ("zero", dict(dt=".1", preTime="0", ratio="99")),
        (None, dict(dt=".1", preTime="0", beGuard="")),
    ],
    indirect=["sample"],
)
def test_completed(api, sample, changed):
    row = experiment(**changed)
    g, p = prepare(api, sample, row)
    _, out = finished(api, p, next_(api, p))
    wire = sample[0][0]
    step = worklist.load(g["key"])["steps"][0]
    items, settings, state = sessions.load(worklist.record_path(step), raw_sample_channels=True)
    assert sessions.describe(worklist.record_path(step))["integrity"]["plan"] == "variable"
    assert step["points"] == len(items[-1][1][1])
    assert state == "complete", (out, items[0][0].metadata.get("样品采集核查", {}).get("series"))
    assert out["state"] == "running" and out["done"] == 1 and not out["error"], out
    assert wire.at == len(wire.events)
    items, o, state = sequence_receipt.inspect(g, step, worklist.record_path(step))
    assert o["conditionsFrom"] == row and state == "complete"
    name, (_, x, y, _) = items[-1]
    trace = name.metadata["样品采集核查"]
    series = trace["series"]
    assert series["main_started"] and series["main_received"] == len(x) >= 2
    assert trace["exit_sequence"] == "sent" and trace["closed"]
    assert np.allclose(name.source["设定电位 / V vs. RHE"], 0.3435)
    assert np.allclose(name.source["方案折算电流密度 / (mA/cm²)"], y * 4000)
    assert name.metadata["计划点数"] is None
    if changed.get("charge") == "":
        assert len(x) == 4 and series["endpoint"]["reasons"] == ["ratio"]
    else:
        charge = name.source["接收累积电量 / C"]
        assert abs(charge[-2]) < float(row["fields"]["charge"]) <= abs(charge[-1])
        if changed.get("ratio") == "99":
            assert y[0] == 0 and series["endpoint"]["ratio_pct"] is None
        if changed.get("auto") == "off":
            assert charge[-1] < 0
    if row["fields"]["preTime"] != "0":
        assert len(wire.began) == 2 and series["pre_stop"]["sent"] == 2
        _, raw, _, _, _, _, net = coulometry.background_data([items[-1]], {})
        assert np.array_equal(raw, name.source["接收累积电量 / C"])
        assert np.array_equal(net, name.source["净电量 / C"]) and not np.array_equal(net, raw)
    else:
        assert len(wire.began) == 1 and "残余电流 / A" not in name.source


@pytest.mark.parametrize("sample", ["stop_pre", "stop"], indirect=True)
def test_stop(api, sample):
    g, p = prepare(api, sample, experiment())
    start = next_(api, p)
    until = monotonic() + 4
    while not sample[0] and monotonic() < until:
        sleep(0.01)
    wire = sample[0][0]
    assert wire.ready.wait(5)
    api._session.request_stop()
    _, out = finished(api, p, start, stop=True)
    assert out["state"] == "stopped" and not out["error"], out
    record = worklist.load(g["key"])
    assert record["steps"][1]["state"] == "pending" and not api.call("deviceQueueAdvance", p)["ok"]
    step = record["steps"][0]
    items, _, state = sequence_receipt.inspect(record, step, worklist.record_path(step))
    assert state == "stopped" and len(sample[0]) == 1 and wire.at == len(wire.events)
    meta = items[0][0].metadata
    s = meta["样品采集核查"]["series"]
    assert not len(items[-1][1][1])
    if len(wire.began) == 1:
        assert not s["main_started"] and len(items[0][1][2]) == 4
        assert meta["停止阶段"] == "预电解已停止｜正式电解未启动"
    else:
        assert s["main_started"] and len(bytes.fromhex(s["window_prefix_hex"])) == 16


@pytest.mark.parametrize("sample", ["overcurrent", "range", "handoff", "excess", "exit"], indirect=True)
def test_failures_never_authorize_next(api, sample):
    g, p = prepare(api, sample, experiment())
    _, out = finished(api, p, next_(api, p))
    assert out["error"] and len(sample[0]) == 1
    step, after = worklist.load(g["key"])["steps"]
    items, _, state = sessions.load(worklist.record_path(step), raw_sample_channels=True)
    assert state == "incomplete" and after["state"] == "pending"
    trace = items[0][0].metadata["样品采集核查"]
    assert trace["closed"]
    if not trace["series"]["main_started"]:
        assert len(sample[0][0].began) == 1 and "pre_stop" not in trace["series"]
    elif "rejected" in trace["series"]:
        assert not len(items[-1][1][1]) and trace["exit_sequence"] == "sent"
    else:
        assert trace["exit_sequence"] != "sent"


@pytest.mark.parametrize("charge,guard,n", [(".0000001", "3", 1), ("0.1", ".4", 8)])
def test_first_window_and_guard_are_never_fabricated(api, sample, charge, guard, n):
    g, p = prepare(api, sample, experiment(charge=charge, beGuard=guard))
    _, out = finished(api, p, next_(api, p))
    step, after = worklist.load(g["key"])["steps"]
    items, _, state = sessions.load(worklist.record_path(step), raw_sample_channels=True)
    assert state == "incomplete" and after["state"] == "pending"
    name, (_, x, y, _) = items[-1]
    s = name.metadata["样品采集核查"]["series"]
    assert len(x) == len(y) == n and s["main_received"] == n
    assert bool(s.get("endpoint")) == (n == 1)
    assert out["error"] and name.metadata["端口关闭"] and name.metadata["采集退出"] == "sent"


def test_sample_duration_and_limits():
    for row in (
        experiment(preTime="0.0001"),
        experiment(charge="", ratio="0"),
        experiment(beGuard="100000", dt="0.01"),
    ):
        with pytest.raises(ValueError):
            sample_route.resolve(row)
    assert sample_route.resolve(experiment(dt=".1", beGuard="86400"))[1]["guardPoints"] == 864000


def test_be_calibrated_requests_and_wire_preserved(api, sample):
    from copy import deepcopy

    from voltlab.workflow import sample_receipt

    row = experiment(auto="off", preTime="0.35")
    g, p = prepare(api, sample, row)
    _, ans = finished(api, p, next_(api, p))
    assert ans["done"] == 1
    step = worklist.load(g["key"])["steps"][0]
    path = worklist.record_path(step)
    summary = sessions.describe(path)
    items, o, state = sequence_receipt.inspect(g, step, path)
    changes = [
        lambda data: data[-1][0].source["电流 4 / A"].__setitem__(1, 0.04),
        lambda data: data[0][0].source["原码字节 1–4 / LE"].__setitem__(0, 33),
        lambda data: data[-1][0].source["净电量 / C"].__setitem__(0, -1.0),
        lambda data: data[0][0].metadata["样品采集核查"]["steps"][-3].update(complete=False),
        lambda data: data[0][0].metadata["样品采集核查"]["series"].update(main_started=False),
    ]
    for change in changes:
        tampered = deepcopy(items)
        change(tampered)
        with pytest.raises(ValueError):
            sample_receipt.inspect(g, step, tampered, o, state, summary)


def test_be_protection_pre_and_main(api, sample):
    for row in (experiment(pre="-1.2"), experiment(ei="1.2"), experiment(auto="off")):
        assert not api.call("deviceQueueReview", dict(title="BE", samples=[row]))["ok"]
    assert not sample[0]


@pytest.mark.parametrize("sample", ["ratio"], indirect=True)
@pytest.mark.parametrize("code", [3, 8])
def test_fixed_sensitivity_both_stages(api, sample, code):
    row = experiment(auto="off", sens=f"1e-{code}", ratio="50", charge="")
    stages, program, _ = sample_route.resolve(row)
    assert program["fixedRangeCode"] == code
    assert program["fixedSensitivityAV"] == 10.0**-code
    for stage in (stages.pre, stages.main):
        assert stage.range_code == code
        assert int.from_bytes(stage.request[18:20], "little") == code
    g, p = prepare(api, sample, row, max_current=3 * 10.0**-code)
    _, out = finished(api, p, next_(api, p))
    assert out["done"] == 1 and not out["error"], (out, api._session.error)
    step = worklist.load(g["key"])["steps"][0]
    items, options, state = sequence_receipt.inspect(g, step, worklist.record_path(step))
    assert state == "complete" and options["conditionsFrom"] == row
    assert len(items) == 2
    for name, (_, x, y, _) in items:
        assert len(x) and np.all(name.source["量程码 1"] == code)
        assert name.metadata["灵敏度 / (A/V)"] == 10.0**-code
    _, (_, _, main_current, _) = items[-1]
    assert main_current[0] == pytest.approx(1200 * 10 / 32768 * 10.0**-code, rel=1e-5, abs=0)
    assert sample[0][0].at == len(sample[0][0].events)


def test_fixed_be_envelope_and_legacy():
    row = experiment(auto="off", sens="1e-8")
    stages, program, _ = sample_route.resolve(row)
    envelope = dict(maxCurrentA=9.8e-8, minPotentialV=-0.5, maxPotentialV=0.5)
    sample_be.checked(program, envelope, calibrated=stages)
    with pytest.raises(ValueError, match="电流限值"):
        sample_be.checked(program, dict(envelope, maxCurrentA=9.81e-8))
    with pytest.raises(ValueError, match="档位"):
        sample_be.checked(dict(program, fixedSensitivityAV=1e-4), envelope, calibrated=stages)
    row = experiment(auto="off")
    current, _, _ = sample_route.resolve(row)
    row["fields"].pop("sens")
    old, old_program, _ = sample_route.resolve(row)
    assert old == current
    assert not {"fixedRangeCode", "fixedSensitivityAV"}.intersection(old_program)
    with pytest.raises(ValueError, match="档位"):
        sample_be.checked(program, envelope, calibrated=old)


@pytest.mark.parametrize("code", [10, 11, 12])
def test_fixed_be_unconfirmed_gain_preview_only(code):
    row = experiment(auto="off", sens=f"1e-{code}")
    preview = native_program.describe(row, coeff={"ratio": 1.0})
    assert preview["fixedRangeCode"] == code and not preview["dispatchable"]
    assert sample_be.HIGH_GAIN_NOTE in preview["notes"]
    with pytest.raises(ValueError, match="附加增益"):
        sample_route.resolve(row)
