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
        (None, dict(beRunTime="60000", beGuard="")),
        ("negative", dict(dt="0.15", auto="off", charge=".000025")),
        ("ratio", dict(charge="", ratio="50")),
        ("zero", dict(dt=".1", preTime="0", ratio="99")),
        (None, dict(dt=".1", preTime="0", beGuard="")),
    ],
    indirect=["sample"],
)
def test_completed(api, sample, changed, monkeypatch):
    if changed.get("beRunTime"):
        from voltlab.workflow.storage import long_rows

        monkeypatch.setattr(long_rows, "BLOCK_BYTES", 128)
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


def test_main_time_limit_from_full_windows_reopens_with_original_bytes(api, sample):
    from voltlab.workflow import sample_receipt

    row = experiment(
        beRunTime="10.001",
        beGuard="",
        charge="",
        ratio="0",
        dt="1",
        duration="2",
        auto="off",
        sens="1e-5",
    )
    g, p = prepare(api, sample, row, max_current=3e-5)
    _, status = finished(api, p, next_(api, p))
    assert status["done"] == 1 and not status["error"]
    step = worklist.load(g["key"])["steps"][0]
    path = worklist.record_path(step)
    items, settings, state = sequence_receipt.inspect(g, step, path)
    assert state == "complete" and len(items) == 2
    name, (_, x, _, _) = items[-1]
    assert len(x) == 11 and x[-1] == 11
    assert name.metadata["截止原因"] == ["time"]
    assert name.metadata["正式电解运行时间 / s"] == 10.001
    summary = sessions.describe(path)
    assert summary["integrity"]["plan"] == "variable"
    ending = name.metadata.pop("结束方式")
    with pytest.raises(ValueError):
        sample_receipt.inspect(g, step, items, settings, state, summary)
    name.metadata["结束方式"] = ending
    assert name.metadata["灵敏度 / (A/V)"] == 1e-5
    for n, _ in items:
        series = n.metadata["样品采集核查"]["series"]
        assert series["endpoint"]["elapsed_s"] == 11
        assert series["pre_stop"]["sent"] == 2
        series["endpoint"]["elapsed_s"] = 10
    with pytest.raises(ValueError):
        sample_receipt.inspect(g, step, items, settings, state, sessions.describe(path))


def test_be_timed_windows_match_21_02_host_and_keep_legacy_fields():
    from voltlab.acquisition.checks import be_history
    from voltlab.experiments.station import program

    # At 1 s the 21.02 main-stage comparator is strictly > after adding 1 ms.
    for interval, seconds, expected in [
        (1, 10, 10),
        (1, 10.0009, 10),
        (1, 10.001, 11),
        (0.05, 10, 200),
        (0.03, 10, 334),
        (0.1, 10.07, 101),
        (0.01, 10, 1000),
        (3, 11, 4),
        (0.125, 10, 80),
    ]:
        row = experiment(dt=str(interval), beRunTime=str(seconds), beGuard="", charge="", ratio="0")
        request, compiled, audit = sample_route.resolve(row)
        assert compiled["guardPoints"] == compiled["timeLimitPoints"] == expected
        assert compiled["timeLimitS"] == seconds
        assert program(row, summary=True)["stopCondition"]["timeLimitS"] == seconds
        assert native_program.compile_requests(audit)["timeLimitS"] == seconds
        old = experiment(dt=str(interval), beGuard="")
        del old["fields"]["sens"], old["fields"]["beRunTime"]
        legacy, desc, _ = sample_route.resolve(old)
        assert legacy.main.request == request.main.request and "timeLimitS" not in desc
    # Binary32 addition at each conversion drifts from a simple duration/dt.
    assert be_history.run_windows(be_history.clock(0.1), 86400) == 856657
    assert be_history.run_windows(be_history.clock(1), 604800) == 604800
    assert be_history.run_windows(be_history.clock(1), 100000000) is None
    timed = experiment(dt=".05", beRunTime="60000", beGuard="", preTime="0")
    stages, plan, _ = sample_route.resolve(timed)
    assert plan["timeLimitPoints"] == 1_133_809
    assert stages.main.channel(dict(zero=0.0, gain=1.0)).length == 5_669_045
    timed["fields"]["beGuard"] = "50000.05"
    guarded, shorter, _ = sample_route.resolve(timed)
    assert guarded.main.request == stages.main.request
    assert shorter["guardPoints"] * shorter["group"] == 5_000_005


def test_unversioned_be_receipt_and_implicit_guard_remain_readable(api, sample):
    from voltlab.workflow import sample_receipt

    row = experiment(auto="off", dt="1", beGuard="", charge=".00025")
    default = sample_route.resolve(row)[1]
    del row["fields"]["sens"], row["fields"]["beRunTime"]
    legacy = sample_route.resolve(row)[1]
    assert legacy["guardPoints"] == default["guardPoints"] == 500_000
    g, p = prepare(api, sample, row)
    _, status = finished(api, p, next_(api, p))
    assert status["done"] == 1 and not status["error"]
    step = worklist.load(g["key"])["steps"][0]
    path = worklist.record_path(step)
    items, settings, state = sequence_receipt.inspect(g, step, path)
    # This synthetic peer's ADC zero is exactly zero, so both versions agree.
    for name, _ in items:
        name.metadata["样品采集核查"]["series"].pop("arithmetic", None)
    sample_receipt.inspect(g, step, items, settings, state, sessions.describe(path))


def test_main_adc_native_rounding_preserves_legacy_arithmetic():
    from voltlab.acquisition import sample_be as driver
    from voltlab.acquisition.decoders.adc import single

    stages, _, _ = sample_route.resolve(experiment(beRunTime="10", dt=".01", beGuard="", auto="on"))
    coeff = dict(zero=single(0.0017), gain=single(0.993))
    # A synthetic 10 ms input from the 21.02 grouped-window replay.
    raw = bytes.fromhex("06b00005")
    new = driver.channel(stages.main, coeff)
    old = driver.channel(stages.main, coeff, None)
    assert new.sample(raw, 111, 0).values[0] == 3.69697272795122e-09
    assert old.sample(raw, 111, 0).values[0] == 3.696972505906615e-09
    with pytest.raises(ValueError, match="换算版本"):
        driver.channel(stages.main, coeff, "unknown")


def test_be_runtime_range_separate_from_storage_and_guard():
    full = experiment(beRunTime="100000000", duration="100000000", dt="100", beGuard="")
    assert sample_route.resolve(full)[1]["timeLimitS"] == 100000000
    for f in (dict(beRunTime="9.99"), dict(beRunTime="100000001"), dict(preTime="100001")):
        with pytest.raises(ValueError):
            sample_route.resolve(experiment(**f))
    with pytest.raises(ValueError, match="转换"):
        sample_route.resolve(experiment(beRunTime="100000000", dt="1", beGuard=""))
    assert sample_route.resolve(experiment(beGuard="604800", dt="1"))[1]["guardPoints"] == 604800


def test_sample_duration_and_limits():
    for row in (
        experiment(preTime="0.0001"),
        experiment(charge="", ratio="0"),
        experiment(beGuard="100000.001", dt="0.01"),
    ):
        with pytest.raises(ValueError):
            sample_route.resolve(row)
    assert sample_route.resolve(experiment(dt=".01", beGuard="100000"))[1]["guardPoints"] == 10_000_000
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


@pytest.mark.parametrize("sample", ["high_codes"], indirect=True)
@pytest.mark.parametrize(
    "dt,ratio,charge,reason",
    [(".03", "0", "6e-12", "charge"), (".1", ".5", "", "ratio"), (".3", ".5", "", "ratio")],
)
def test_auto_high_codes_reopen(api, sample, dt, ratio, charge, reason):
    row = experiment(dt=dt, ratio=ratio, charge=charge, sens="1e-12")
    g, p = prepare(api, sample, row)
    _, out = finished(api, p, next_(api, p))
    assert out["done"] == 1 and not out["error"], out
    step = worklist.load(g["key"])["steps"][0]
    items, options, state = sequence_receipt.inspect(g, step, worklist.record_path(step))
    assert state == "complete" and options["conditionsFrom"] == row and len(items) == 2
    for stage, (name, (_, x, y, _)) in enumerate(items):
        group = 3 if stage and dt == ".03" else 1
        codes = np.resize([9, 10, 11, 12, 11, 10], len(x) * group).reshape(len(x), group)
        series = name.metadata["样品采集核查"]["series"]
        spec = series["spec" if stage else "pre_spec"]
        assert (spec["adc_zero"], spec["adc_gain"]) == (0, 1)
        divider = spec["divider"]
        count = (32768 + (1200 if stage else -250)) * divider
        # 21.02 stores the running ADC sum at binary32 after each byte.
        summed = 0.0
        for i, byte in enumerate(count.to_bytes(spec["mode"], "little")):
            summed = float(np.float32(summed + (byte << (8 * i))))
        volts = (summed / divider - 32768) * 10 / 32768
        expected = volts * 10.0**-codes
        size = spec["mode"] + 1
        for j in range(group):
            raw = name.source[f"原码字节 {j * size + 1}–{(j + 1) * size} / LE"]
            assert np.array_equal(raw, count * 256 + codes[:, j])
            assert np.array_equal(name.source[f"量程码 {j + 1}"], codes[:, j])
            np.testing.assert_allclose(
                name.source[f"电流 {j + 1} / A"], expected[:, j], rtol=2e-7, atol=0
            )
        np.testing.assert_allclose(y, expected.mean(axis=1), rtol=3e-7, atol=0)
        period = float(dt) if stage else 0.1
        np.testing.assert_allclose(
            name.source["接收累积电量 / C"], expected.mean(axis=1).cumsum() * period, rtol=5e-7, atol=0
        )
    assert len(items[-1][1][1]) == (3 if charge else 4)
    assert items[-1][0].metadata["样品采集核查"]["series"]["endpoint"]["reasons"] == [reason]


@pytest.mark.parametrize("code", [10, 11, 12])
def test_fixed_be_unconfirmed_gain_preview_only(code):
    row = experiment(auto="off", sens=f"1e-{code}")
    preview = native_program.describe(row, coeff={"ratio": 1.0})
    assert preview["fixedRangeCode"] == code and not preview["dispatchable"]
    assert sample_be.HIGH_GAIN_NOTE in preview["notes"]
    with pytest.raises(ValueError, match="附加增益"):
        sample_route.resolve(row)
    stages = sample_be.compile_stages(row["fields"], 1.0)
    for stage in (stages.pre, stages.main):
        assert stage.setup[3][0][4:] == bytes([int(code == 12), 0, int(code >= 11), 0, 1, 0])
        assert stage.request[18:22] == bytes([9, 0, int(code == 12), 0])
        with pytest.raises(ValueError, match="附加增益"):
            stage.channel(dict(zero=0, gain=1))
    ordinary, program, _ = sample_route.resolve(experiment(auto="off", sens="1e-9"))
    envelope = dict(maxCurrentA=5e-9, minPotentialV=-0.5, maxPotentialV=0.5)
    sample_be.checked(program, envelope, calibrated=ordinary)
    for pre in (stages.pre, replace(stages.pre, range_code=9)):
        with pytest.raises(ValueError, match="档位"):
            sample_be.checked(program, envelope, calibrated=replace(ordinary, pre=pre))
