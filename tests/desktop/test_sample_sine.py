"""AC sample acquisition from the desktop queue, including the calibrated waveform."""

from time import monotonic, sleep

import numpy as np
import pytest

from tests.desktop.sample_sine_peer import experiment
from tests.desktop.test_device_sequence import api as api
from tests.desktop.test_device_sequence import confirmed, finished, next_, ok
from tests.desktop.test_sample_sequence import sample as sample
from voltlab.experiments import sample_route
from voltlab.workflow import sequence_receipt, sessions, worklist


def review(api, sample, row):
    calls, rows = sample
    rows[:] = [row, rows[0]]
    g = ok(api, "deviceQueueReview", dict(title="AC sample", samples=rows))
    assert not calls and g["steps"][0]["scope"] == "sample"
    return g, confirmed(api, g)


@pytest.mark.parametrize(
    "method,fields",
    [
        ("acv", dict(qt=".08")),
        ("shacv", dict(amp="74", ei=".3156", ef=".2616", freq="410", period=".112")),
        ("shacv", dict(freq="10", period=".25", amp="7.42", si="9")),
    ],
)
def test_ac_queue(api, sample, method, fields):
    row = experiment(method, **fields)
    g, p = review(api, sample, row)
    _, out = finished(api, p, next_(api, p), timeout=10)
    assert out["state"] == "running" and not out["error"] and out["done"] == 1, (out, api._session.error)
    (wire,) = sample[0]
    assert wire.connected and wire.at == len(wire.events)
    g = worklist.load(g["key"])
    step = g["steps"][0]
    items, opts, state = sequence_receipt.inspect(g, step, worklist.record_path(step))
    assert state == "complete" and opts["conditionsFrom"] == row
    assert [n.metadata["通道"] for n, _ in items] == ["幅值", "同相", "正交"]
    a, i, q = (it[1][2] for it in items)
    assert np.allclose(a, np.hypot(i, q), atol=0, rtol=2e-7)
    for name, (kind, x, y, _) in items:
        assert kind == "E" and len(x) == len(wire.words)
        assert np.array_equal(name.source["方案折算电位 / V vs. RHE"], x + 0.3)
        assert np.array_equal(name.source["方案折算电流密度 / (mA/cm²)"], y * 4000)
        assert name.source["原码字节 21–22 / LE"][0] == 32856
        assert name.source["采样分量 6 电流 / A"][0] < 0
        assert name.metadata["每点字节数"] == 24
        t = name.metadata["样品采集核查"]
        assert t["wave"]["previous"] == t["wave"]["verified"] and len(t["wave"]["replies"]) == 2
        assert t["series"]["acknowledged"] == len(wire.words)
        assert t["series"]["conversions"] == len(wire.words) * 6
        assert t["exit_sequence"] == "sent" and t["closed"]
        assert [s["slot"] for s in t["steps"] if s["slot"] in (67, 2, 24, 23)] == [67, 23, 23, 67, 2, 24]


@pytest.mark.parametrize(
    "sample,count,prefix", [("prefix", 4, 13), ("stop", 4, 0), ("last", 12, 0)], indirect=["sample"]
)
def test_stop_incomplete_or_unacknowledged(api, sample, count, prefix):
    row = experiment("acv", period=".2")
    g, p = review(api, sample, row)
    started = next_(api, p)
    limit = monotonic() + 6
    while not sample[0] and monotonic() < limit:
        sleep(0.004)
    (wire,) = sample[0]
    assert wire.pause.wait(6)
    api._session.request_stop()
    _, out = finished(api, p, started, stop=True)
    assert not out["error"] and out["done"] == 0 and out["state"] == "stopped", out
    g = worklist.load(g["key"])
    first, second = g["steps"]
    assert second["state"] == "pending" and wire.at == len(wire.events)
    items, _, state = sequence_receipt.inspect(g, first, worklist.record_path(first))
    assert state == "stopped" and {len(d[1]) for n, d in items} == {count}
    t = items[0][0].metadata["样品采集核查"]
    assert t["series"]["acknowledged"] == min(count, 11)
    assert t["stop"].get("partial_bytes", 0) == prefix
    assert t["closed"] and t["exit_sequence"] == "sent"


@pytest.mark.parametrize(
    "sample,connected,points",
    [
        ("id", False, 0),
        ("profile", True, 0),
        ("calibration", False, 0),
        ("current", True, 4),
        ("aux", True, 4),
        ("bad-word", True, 4),
        ("broken-ack", True, 5),
    ],
    indirect=["sample"],
)
def test_block_bad_table_component_or_ack(api, sample, connected, points, request):
    g, p = review(api, sample, experiment("acv"))
    _, out = finished(api, p, next_(api, p))
    run = api._session
    (wire,) = sample[0]
    assert out["done"] == 0 and out["error"] and not api.call("deviceQueueAdvance", p)["ok"]
    assert run.count == points and wire.connected == connected, (out, run.count, wire.connected)
    assert run.trace["closed"] and worklist.load(g["key"])["steps"][1]["state"] == "pending"
    fault = request.node.callspec.params["sample"]
    if points:
        if fault == "current":
            # Only one phase was delivered when the current limit tripped.
            # The already queued suffix stays in the drain, not the curve.
            assert run.trace["exit_sequence"] == "pending"
            assert run.trace["stop"]["excess_bytes"] == 19
            assert run.trace["series"]["rejected"]["component"] == 1
        else:
            assert run.trace["exit_sequence"] == "sent", out
        assert run.trace["series"]["acknowledged"] == 4
        if points == 4:
            assert run.trace["series"]["rejected"]["index"] == 5
        items, _, state = sessions.load(run.path, raw_sample_channels=True)
        assert state == "incomplete" and len(items) == 3
        assert all(len(data[1]) == points for nm, data in items)
    else:
        assert not getattr(wire, "started", False)
        assert {"profile": "仪器配置变化", "id": "编号回读不符", "calibration": "输出校准无效"}[
            fault
        ] in run.error, run.error
        if fault != "calibration":
            assert run.trace["exit_sequence"] == "sent"


@pytest.mark.parametrize("attribute", ["digest", "ack", "table", "aux"])
def test_corrupt_receipt(api, sample, monkeypatch, attribute):
    from voltlab.workflow import sample_receipt

    original = sample_receipt.inspect

    def inspect(g, s, items, settings, state, summary):
        t = items[0][0].metadata["样品采集核查"]
        if attribute == "digest":
            t["wave"]["sha256"] = "0" * 64
        if attribute == "ack":
            t["series"]["acknowledged"] -= 1
        if attribute == "table":
            next(k for k in t["steps"] if k["slot"] == 23)["table_bytes"] += 2
        if attribute == "aux":
            name = items[1][0]
            name.source["采样分量 6 电流 / A"] = np.zeros(len(items[1][1][1]))
        for nm, _ in items:
            nm.metadata["样品采集核查"] = t
        return original(g, s, items, settings, state, summary)

    monkeypatch.setattr(sample_receipt, "inspect", inspect)
    _, p = review(api, sample, experiment("shacv", si="13.5"))
    _, out = finished(api, p, next_(api, p))
    assert out["error"] and out["done"] == 0 and not api.call("deviceQueueAdvance", p)["ok"]


def test_sweep_parameters_independent_of_envelope():
    from voltlab.acquisition.checks.sine import waveform
    from voltlab.experiments.native_program import compile_requests

    for m, hi in (("acv", "10000"), ("shacv", "5000")):
        for code in range(1, 13):
            for f, dt in ((".1", "11"), ("1", "2"), (hi, ".13")):
                _, p, a = sample_route.resolve(
                    experiment(
                        m, ei="-1", ef="1.61", freq=f, period=dt, sens="1e-" + str(code), amp="105"
                    )
                )
                assert (
                    p["channels"] == 3
                    and p["points"] == 580
                    and p["lowV"] <= -1.405
                    and p["highV"] >= 1.415
                )
                assert compile_requests(a)["encoding"] == "calibration"
                actual = compile_requests(a, coeff={"ratio": 1.0, "waveFactor": 1.0})
                assert actual["bodySha256"] == p["requestSha256"] and actual["primarySlots"] == [24]
    with pytest.raises(ValueError, match="跨度"):
        sample_route.resolve(experiment("shacv", ei=".300", ef=".309", si="1"))
    sample_route.resolve(experiment("acv", ei=".300", ef=".3101", si="1"))
    # Fractional amplitudes with the same native ID produce different tables.
    p, q = (sample_route.resolve(experiment("acv", amp=amp))[0] for amp in ("8.89", "8.901"))
    assert (
        p.identifier == q.identifier
        and p.band != q.band
        and waveform(p, 1.0).digest != waveform(q, 1.0).digest
    )
    for kw in (
        dict(auto="invalid"),
        dict(bias="range"),
        dict(bias="bad"),
        dict(amp="44.5"),
        dict(freq="10", period=".15"),
    ):
        with pytest.raises(ValueError):
            sample_route.resolve(experiment("acv", **kw))


@pytest.mark.parametrize("tech", ["acv", "shacv"])
def test_auto_range_trials_are_not_points(api, sample, tech):
    from voltlab.experiments.native_program import describe
    from voltlab.workflow import sine_receipt

    row = experiment(tech, auto="on", qt=".08", sens="1e-6")
    preview = describe(row)
    assert preview["automatic"] and preview["initialRangeCode"] == 3
    assert preview["quietRangeCode"] == (5 if tech == "acv" else 6)
    g, p = review(api, sample, row)
    _, out = finished(api, p, next_(api, p))
    assert out["done"] == 1 and not out["error"], (out, api._session.error)
    g = worklist.load(g["key"])
    step = g["steps"][0]
    items, _, state = sequence_receipt.inspect(g, step, worklist.record_path(step))
    (wire,) = sample[0]
    assert len(wire.words) == 15 and wire.at == len(wire.events)
    assert state == "complete" and len(items) == 3
    for name, (_, x, _, _) in items:
        assert len(x) == 12 and list(name.source["量程码"]) == [3] * 4 + [4] * 8
        assert name.metadata["自动量程"] and "灵敏度 / (A/V)" not in name.metadata
        assert name.metadata["静置灵敏度 / (A/V)"] == (1e-5 if tech == "acv" else 1e-6)
    name = items[0][0]
    trace = name.metadata["样品采集核查"]
    s = trace["series"]
    assert s["acknowledged"] == s["decisions"] == 12 and s["conversions"] == 72
    trials = s["range_trials"]
    assert [t["raw_hex"] for t in trials] == [w.hex() for w in wire.words[4:7]]
    assert [t["code"] for t in trials] == [3, 4, 5] and [t["index"] for t in trials] == [5, 5, 5]
    from voltlab.workflow import sample_bytes

    native, _, audit = sample_route.resolve(row)
    coeff = next(v for v in trace["calibration"]["rows"] if v["channel"] == 1 and v["span"] == 10.0)
    spec = sample_route.channel(native, audit, coeff)
    rows = sample_bytes._words(name, 12, 24)
    assert rows.tobytes() == b"".join(wire.words[:4] + wire.words[7:])

    def check():
        return sine_receipt.range_codes(
            native, spec, name, rows, name.source["主机收到时间 / s"], 0.001, False
        )

    assert check() == [3] * 4 + [4] * 8
    for obj, k, v in (
        (trials[1], "index", 6),
        (trials[1], "code", 3),
        (trials[2], "control_hex", "0103"),
        (trials[0], "raw_hex", wire.words[0].hex()),
        (s, "decisions", 11),
        (s, "trial_sha256", "x"),
    ):
        old = obj[k]
        obj[k] = v
        with pytest.raises(ValueError):
            check()
        obj[k] = old


@pytest.mark.parametrize("sample", ["limit-trial", "railed", "inverted", "short-trial"], indirect=True)
def test_auto_range_reject_bad_trial(api, sample, request):
    g, p = review(api, sample, experiment("acv", auto="on"))
    _, out = finished(api, p, next_(api, p))
    assert out["error"] and out["done"] == 0 and not api.call("deviceQueueAdvance", p)["ok"]
    trace = api._session.trace
    assert trace["exit_sequence"] == "sent" and trace["closed"]
    s = trace["series"]
    assert s["received"] == s["decisions"] == s["acknowledged"] == 4
    assert worklist.load(g["key"])["steps"][1]["state"] == "pending"
    if request.node.callspec.params["sample"] == "short-trial":
        assert s["range_trials"][0]["short_write"] == 1
    else:
        assert s["rejected"]["index"] == 5 and not s["range_trials"]


@pytest.mark.parametrize(
    "sample,prefix,n",
    [("stop-trial", 0, 4), ("partial-trial", 13, 4), ("decision-only", 0, 12)],
    indirect=["sample"],
)
def test_auto_range_stop_during_repeat_or_ack(api, sample, prefix, n):
    g, p = review(api, sample, experiment("shacv", auto="on", period=".23"))
    started = next_(api, p)
    limit = monotonic() + 6
    while not sample[0] and monotonic() < limit:
        sleep(0.003)
    (wire,) = sample[0]
    assert wire.pause.wait(6)
    api._session.request_stop()
    _, out = finished(api, p, started, stop=True)
    assert out["state"] == "stopped" and not out["error"], (out, api._session.error)
    g = worklist.load(g["key"])
    first, second = g["steps"]
    assert second["state"] == "pending" and wire.at == len(wire.events)
    items, _, state = sequence_receipt.inspect(g, first, worklist.record_path(first))
    assert state == "stopped" and {len(d[1]) for _, d in items} == {n}
    s = items[0][0].metadata["样品采集核查"]["series"]
    assert len(s["range_trials"]) == (3 if n == 12 else 1)
    assert s.get("partial_bytes", 0) == prefix and s["decisions"] == n and s["acknowledged"] == min(11, n)


def test_adjusted_relay_cutoffs():
    for f, expected in [(9529, 67), (9900, 67), (9901, 4), (9999, 4), (9999.001, 67), (10000, 67)]:
        for auto in ("on", "off"):
            native, _, _ = sample_route.resolve(experiment("acv", auto=auto, freq=str(f), sens="1e-4"))
            from voltlab.acquisition.checks.sine import _relay

            assert _relay(4, native.range_frequency)[0] == expected
            assert native.setup[-2][0][4] == (3 if auto == "on" else expected)


@pytest.mark.parametrize("sample", ["guard-and-tail"], indirect=True)
def test_primary_trip_survives_unconfirmed_shutdown(api, sample):
    import json

    g, p = review(api, sample, experiment("acv", auto="on"))
    _, out = finished(api, p, next_(api, p))
    (wire,) = sample[0]
    run = api._session
    t = run.trace
    s = t["series"]
    assert out["done"] == run.count == 0 and s["decisions"] == s["acknowledged"] == 0
    assert not s["range_trials"] and not api.call("deviceQueueAdvance", p)["ok"]
    assert worklist.load(g["key"])["steps"][1]["state"] == "pending"
    assert s["state"] == "interrupted" and s["failure"]["stage"] == "receiving"
    assert t["exit_sequence"] == "pending" and t["closed"] and not run.path.exists()
    rejected = s["rejected"]
    assert rejected["reason"] == s["failure"]["message"] and rejected["complete_frame"]
    assert "下限检测" in rejected["reason"] and rejected["component"] == 6
    assert rejected["index"] == 1 and rejected["code"] == 3
    assert bytes.fromhex(rejected["raw_hex"]) == wire.words[0]
    assert t["stop"]["before_esc"] == 0 and t["stop"]["after_esc"] == [0, 24]
    assert t["stop"]["tail_hex"] == bytes(range(24)).hex() and wire.at == wire.finish_at
    assert "停止标记未确认" in t["exit_error"]
    assert out["error"].index("下限检测") < out["error"].index("停止标记未确认")
    side = json.loads(run.path.with_suffix(".sample-usb.json").read_text(encoding="utf8"))
    assert side["count"] == 0 and side["trace"]["series"]["rejected"] == rejected
    assert rejected["reason"] in side["error"] and t["exit_error"] in side["error"]


@pytest.mark.parametrize("method,auto", [("acv", "on"), ("shacv", "off")])
def test_bias_series_and_repeat(api, sample, method, auto):
    from dataclasses import replace

    from voltlab.acquisition.sample_route import LocalBinding
    from voltlab.workflow import pulse_sample, sample_bytes

    if auto == "off":
        current = api._capture.sample_binding
        api._capture.sample_binding = LocalBinding(replace(current.profile, max_current=0.00097))
    row = experiment(method, auto=auto, sens="1e-4", bias="below100")
    g, p = review(api, sample, row)
    _, out = finished(api, p, next_(api, p))
    assert out["done"] == 1 and not out["error"], (out, api._session.error)
    g = worklist.load(g["key"])
    step = g["steps"][0]
    items, opts, state = sequence_receipt.inspect(g, step, worklist.record_path(step))
    assert state == "complete" and opts["conditionsFrom"] == row
    (wire,) = sample[0]
    assert wire.at == len(wire.events) and wire.primary[30:32] == b"\1\0"
    name = items[0][0]
    trace = name.metadata["样品采集核查"]
    series = trace["series"]
    assert trace["closed"] and trace["exit_sequence"] == "sent"
    assert series["acknowledged"] == series["decisions"] == 12
    assert series["range_trials"][-1]["control_hex"] == "02008043"
    assert series["range_trials"][-1]["index"] == 3
    assert [len(y) for _, (_, _, y, _) in items] == [12] * 3
    assert "补偿后分量 1 电流 / A" in name.source
    raw = sample_bytes._words(name, 12, 24).tobytes()
    skip = int(auto == "on")
    assert raw == b"".join(wire.words[skip : skip + 2] + wire.words[skip + 3 :])
    assert bytes.fromhex(series["range_trials"][-1]["raw_hex"]) == wire.words[skip + 2]
    assert "01577f" in series["bias_hex"]
    assert np.allclose(items[0][1][2], np.hypot(items[1][1][2], items[2][1][2]), rtol=2e-7, atol=0)
    native, program, audit = sample_route.resolve(row)
    program["sampleEnvelope"] = dict(maxCurrentA=api._capture.sample_binding.profile.max_current)
    coeff = next(v for v in trace["calibration"]["rows"] if v["channel"] == 1 and v["span"] == 10.0)
    spec = sample_route.channel(native, audit, coeff)
    pulse_sample.verify(native, spec, items, audit, program, False)
    for n, _ in items:
        s = n.metadata["样品采集核查"]["series"]
        s["bias_hex"] = s["bias_hex"].replace("01577f", "01567f")
    with pytest.raises(ValueError, match="偏置"):
        pulse_sample.verify(native, spec, items, audit, program, False)


@pytest.mark.parametrize("sample", ["bias-bound", "bias-short", "bias-stop"], indirect=True)
def test_stop_between_bias_and_relay(api, sample, request):
    fault = request.node.callspec.params["sample"]
    g, p = review(api, sample, experiment("acv", auto="on", bias="on"))
    started = next_(api, p)
    if fault == "bias-stop":
        deadline = monotonic() + 5
        while not sample[0] and monotonic() < deadline:
            sleep(0.01)
        (wire,) = sample[0]
        assert wire.pause.wait(6)
        api._session.request_stop()
        wire.release.set()
    _, out = finished(api, p, started, stop=fault == "bias-stop")
    (wire,) = sample[0]
    g = worklist.load(g["key"])
    first, second = g["steps"]
    assert not out["done"] and second["state"] == "pending"
    t = api._session.trace
    assert t["closed"] and t["exit_sequence"] == "sent" and wire.at == len(wire.events)
    s = t["series"]
    if fault == "bias-stop":
        items, _, state = sequence_receipt.inspect(g, first, worklist.record_path(first))
        assert state == "stopped" and len(items[0][1][1]) == 2
        assert s["range_trials"][-1]["control_hex"] == "020080"
    elif fault == "bias-short":
        assert out["error"] and s["range_trials"][-1]["short_write"] == 1
        assert s["range_trials"][-1]["attempted_hex"] == "020080"
    else:
        assert out["error"] and s["rejected"]["component"] == 5 and s["received"] == 3


@pytest.mark.parametrize(
    "mode,hz,active",
    [
        ("off", 0.1, False),
        ("below1", 0.999, True),
        ("below1", 1, False),
        ("below100", 99.99, True),
        ("below100", 100, False),
        ("on", 5000, True),
    ],
)
def test_bias_request_cutoffs(mode, hz, active):
    from voltlab.experiments.native_program import describe

    row = experiment("shacv", bias=mode, freq=str(hz), period="11")
    native, program, _ = sample_route.resolve(row)
    assert native.compensated is active
    assert native.request[30:32] == bytes([active, 0])
    assert bool(program.get("currentBias")) == active
    assert bool(describe(row).get("currentBias")) == active
