"""User-entered step programs, continuous USB receipts and separate Q/I semantics."""

from time import monotonic, sleep

import numpy as np
import pytest

from tests.desktop.sample_steps_peer import experiment
from tests.desktop.test_device_sequence import api as api
from tests.desktop.test_device_sequence import confirmed, finished, next_, ok
from tests.desktop.test_sample_sequence import sample as sample
from voltlab.experiments import sample_route
from voltlab.experiments.profiles import Profile
from voltlab.workflow import sessions, worklist


def prepare(api, sample, row):
    calls, rows = sample
    rows[:] = [row, rows[0]]
    group = ok(api, "deviceQueueReview", dict(title="Potential step", samples=rows))
    assert group["steps"][0]["plan"]["program"]["control"] == "potential-steps"
    assert not calls
    return group, confirmed(api, group)


def clock_row(method, us, qt):
    if not us:
        return experiment(method, qt=qt)
    if method == "step":
        levels = ",".join(
            f"{v}:{n * us / 1_000_000}" for v, n in (("0.32", 20), ("0.24", 40), ("0.30", 10))
        )
        return experiment(method, qt=qt, dt=str(us / 1_000_000), steps=levels)
    return experiment(method, qt=qt, fast=str(us / 1_000_000), pulse=str(25 * us / 1_000_000))


@pytest.mark.parametrize(
    ("method", "us"),
    [(m, 0) for m in ("ca", "cc", "step")]
    + [("ca", 340), ("cc", 810), ("step", 334), ("step", 811), ("ca", 820), ("cc", 131473)],
)
def test_full_steps(api, sample, method, us):
    row = clock_row(method, us, "0.06")
    calls, _ = sample
    group, p = prepare(api, sample, row)
    _, out = finished(api, p, next_(api, p))
    assert out["state"] == "running" and out["done"] == 1 and not out["error"], out
    assert len(calls) == 1 and calls[0].monitored and calls[0].at == len(calls[0].events)
    step = worklist.load(group["key"])["steps"][0]
    items, o, state = sessions.load(worklist.record_path(step))
    name, (kind, x, y, _) = items[0]
    assert state == "complete" and kind == step["kind"] == ("C" if method == "cc" else "t")
    assert o["conditionsFrom"] == row
    assert len(y) == (140 if method == "step" else 75)
    assert name.metadata["样品采集核查"]["stop"]["sent"] == 0
    source = name.source
    assert np.array_equal(source["方案折算电位 / V vs. RHE"], source["设定电位 / V"] + 0.3)
    width = 3 if 0 < us <= 810 else 5 if us > 131472 else 4
    assert name.metadata["每点字节数"] == width
    assert np.array_equal(
        source[f"原码字节 1–{width} / LE"], [int.from_bytes(r, "little") for r in calls[0].words]
    )
    if us:
        assert x[-1] == pytest.approx(len(y) * us / 1_000_000)
    current = source["电流 / A"] if method == "cc" else y
    assert np.array_equal(source["方案折算电流密度 / (mA/cm²)"], current * 4000)
    if method == "cc":
        assert np.array_equal(source["接收累积电量 / C"], y)
        assert y[0] == pytest.approx(current[0] * x[0])
    if method == "step":
        assert source["循环序号"].tolist() == [1] * 70 + [2] * 70
        assert source["阶跃序号"].tolist() == ([1] * 20 + [2] * 40 + [3] * 10) * 2
        assert source["设定电位 / V"].tolist() == ([0.02] * 20 + [-0.06] * 40 + [0] * 10) * 2
    if method == "ca":
        assert source["设定电位 / V"].tolist() == [-0.05] * 25 + [0.0377] * 25 + [-0.05] * 25


@pytest.mark.parametrize(
    "sample,method,quiet,us",
    [
        ("stop", "cc", False, 0),
        ("stop", "step", False, 0),
        (None, "ca", True, 0),
        ("stop", "cc", False, 500),
        ("stop", "step", False, 455),
        (None, "ca", True, 700),
    ],
    indirect=["sample"],
)
def test_stop_no_next(api, sample, method, quiet, us):
    calls, _ = sample
    group, p = prepare(api, sample, clock_row(method, us, "3" if quiet else "0"))
    first = next_(api, p)
    limit = monotonic() + 5
    while not calls and monotonic() < limit:
        sleep(0.01)
    assert calls and calls[0].ready.wait(5)
    api._session.request_stop()
    _, out = finished(api, p, first, stop=True)
    assert out["state"] == "stopped" and not out["error"] and len(calls) == 1, out
    step = worklist.load(group["key"])["steps"][0]
    if quiet:
        assert not step["file"] and not calls[0].started
    else:
        items, _, state = sessions.load(worklist.record_path(step))
        assert state == "stopped" and len(items[0][1][1]) == 4
        assert items[0][0].metadata["样品采集核查"]["stop"]["sent"] == 2
    assert not api.call("deviceQueueAdvance", p)["ok"]


@pytest.mark.parametrize("sample", ["overcurrent", "exit"], indirect=True)
@pytest.mark.parametrize("us", [0, 810])
def test_guard(api, sample, us):
    group, p = prepare(api, sample, clock_row("cc", us, "0"))
    _, out = finished(api, p, next_(api, p))
    assert out["error"] and len(sample[0]) == 1
    assert worklist.load(group["key"])["steps"][1]["state"] == "pending"


def test_every_potential_checked(api, sample):
    for row in (
        experiment("step", steps="0.4:1,1.2:1"),
        experiment("ca", el="-0.25"),
        experiment("cc", ef="1.2"),
    ):
        assert not api.call("deviceQueueReview", dict(title="limit", samples=[row]))["ok"]
    assert not sample[0]
    with pytest.raises(ValueError):
        sample_route.resolve(experiment("step", dt=".01501"))


@pytest.mark.parametrize("code", range(1, 13))
def test_native_step_relay_and_sign(code):
    from voltlab.experiments.native_program import describe

    row = experiment("step", ei=".299999", sens="1e-" + str(code), dt="0.5", steps="0.1:1,0.23:1")
    n, p, _ = sample_route.resolve(row)
    assert n.request[248:252] == bytes([min(code, 9), 0, int(code == 12), 0])
    assert n.request[284:286] == bytes([1, 0])
    assert p["previewSetpointV"] == 0 and p["requestedStartV"] < 0
    assert n.setup[14][1] == (100 if code >= 5 else 0)
    assert describe(row)["setupSha256"] == p["setupSha256"]


def test_slow_filter_and_stored_clock():
    row = experiment("cc", sens="1e-8", fast="10", pulse="100", count="4")
    n, p, _ = sample_route.resolve(row)
    assert n.setup[14][1] == 10000 and n.setup[14][0][0] == 46
    assert p["points"] == 40 and p["mode"] == 5


@pytest.mark.parametrize("damage", ["step", "current", "exit"])
def test_verification_prevents_next_step(api, sample, monkeypatch, damage):
    from voltlab.workflow import sample_receipt

    check = sample_receipt.inspect

    def corrupt(group, step, items, settings, state, summary):
        nm = items[0][0]
        if damage == "exit":
            nm.metadata["样品采集核查"]["steps"][-1]["request_hex"] = "01000000"
        else:
            field = "阶跃序号" if damage == "step" else "电流 / A"
            nm.source[field] = nm.source[field].copy()
            nm.source[field][-1] += 1
        return check(group, step, items, settings, state, summary)

    monkeypatch.setattr(sample_receipt, "inspect", corrupt)
    _, p = prepare(api, sample, experiment("cc"))
    _, out = finished(api, p, next_(api, p))
    assert "阶跃" in out["error"] and len(sample[0]) == 1
    assert not api.call("deviceQueueAdvance", p)["ok"]


@pytest.mark.parametrize(
    ("method", "us", "divider"),
    [
        ("ca", 340, 20),
        ("ca", 500, 99),
        ("cc", 810, 1),
        ("step", 810, 255),
        ("step", 500, 100),
        ("ca", 820, 209),
        ("step", 820, 210),
        ("cc", 131472, 65536),
        ("step", 131472, 65535),
    ],
)
def test_native_integration_width_and_divisor(method, us, divider):
    row = clock_row(method, us, "0")
    native, program, audit = sample_route.resolve(row)
    spec = sample_route.channel(native, audit, dict(zero=0.0, gain=1.0))
    assert spec.divider == divider
    assert spec.size == program["mode"] == (3 if us <= 810 else 4)
    point = spec.sample((32768 * divider).to_bytes(spec.size, "little"), 0, 0.0)
    assert point.value == 0.0 and point.charge == 0.0


@pytest.mark.parametrize(
    ("method", "us"), [("step", 333), ("ca", 330), ("ca", 351), ("cc", 999), ("cc", 1150)]
)
def test_no_implicit_step_clock_change(method, us):
    with pytest.raises(ValueError, match="µs"):
        sample_route.resolve(clock_row(method, us, "0"))


def test_ignored_short_step_is_rejected_before_output():
    with pytest.raises(ValueError, match="至少 1 ms"):
        sample_route.resolve(experiment("step", dt="0.0004", steps="0.25:0.0008,0.35:0.004"))


@pytest.mark.parametrize("method", ("ca", "cc", "step"))
def test_whole_sampling_periods_preserve_entered_durations(api, sample, method):
    if method == "step":
        row = experiment(method, steps="0.32:0.125,0.24:0.137", dt="0.01", qt="0")
        requested, effective, count = [0.125, 0.137], [0.12, 0.13], 50
    else:
        row = experiment(method, pulse="0.127", fast="0.01", qt="0")
        requested, effective, count = [0.127], [0.12], 36
    assert row["fields"].pop("durationPolicy") == "exact"
    with pytest.raises(ValueError, match="完整采样窗"):
        sample_route.resolve(row)
    row["fields"]["durationPolicy"] = "native"
    preview = Profile(row, 0.3, "").render()
    assert preview["duration"] == pytest.approx(count * 0.01)
    assert preview["samples"] == count
    group, p = prepare(api, sample, row)
    program = group["steps"][0]["plan"]["program"]
    assert program["requestedDurationsS"] == requested
    assert program["actualDurationsS"] == effective and program["points"] == count
    _, out = finished(api, p, next_(api, p))
    assert out["done"] == 1 and not out["error"], out
    step = worklist.load(group["key"])["steps"][0]
    items, o, state = sessions.load(worklist.record_path(step))
    name, (_, x, y, _) = items[0]
    assert state == "complete" and o["conditionsFrom"] == row
    assert len(y) == count and x[-1] == pytest.approx(count * 0.01)
    assert name.metadata["输入阶跃时长 / s"] == requested
    assert name.metadata["执行阶跃时长 / s"] == effective
    assert np.array_equal(
        name.source["原码字节 1–4 / LE"],
        [int.from_bytes(r, "little") for r in sample[0][0].words],
    )


@pytest.mark.parametrize("method", ("ca", "cc", "step"))
def test_whole_windows_reject_binary32_round_up(method):
    # The host adds .001 to a window ratio. Never turn this case into a
    # longer pulse than the user requested, even on the opt-in path.
    fields = (
        dict(steps="0.32:0.129999,0.24:0.14", dt="0.01")
        if method == "step"
        else dict(pulse="0.129999", fast="0.01")
    )
    with pytest.raises(ValueError, match="改变.*点数"):
        sample_route.resolve(experiment(method, durationPolicy="native", **fields))
