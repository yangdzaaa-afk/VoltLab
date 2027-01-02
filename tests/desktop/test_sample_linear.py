"""End-to-end ordinary SCV and Tafel, with a synthetic serial transcript."""

from time import monotonic, sleep

import numpy as np
import pytest

from tests.desktop.sample_linear_peer import experiment
from tests.desktop.test_device_sequence import api as api
from tests.desktop.test_device_sequence import confirmed, finished, next_, ok
from tests.desktop.test_sample_sequence import sample as sample
from voltlab.experiments import sample_route
from voltlab.experiments.station import program
from voltlab.workflow import sessions, worklist


def prepare(api, sample, row):
    calls, rows = sample
    rows[:] = [row, rows[0]]
    group = ok(api, "deviceQueueReview", dict(title="Synthetic sweep", samples=rows))
    assert group["steps"][0]["plan"]["program"]["control"] == "linear-scan"
    assert not calls
    return group, confirmed(api, group)


@pytest.mark.parametrize(
    "method,fields",
    [
        ("scv", dict(sample=".00051")),
        ("scv", dict(sample=".000511", qt=".07")),
        ("scv", dict(period=".7", sample=".131071", segments="4")),
        ("scv", dict(period="515.39", sample="50", segments="2")),
        ("tafel", dict(segments="1", hold="0", slow="10", auto="off")),
        ("tafel", dict(auto="off", qt=".08")),
        ("tafel", dict(qt=".06")),
    ],
)
def test_sequence(api, sample, method, fields):
    calls, _ = sample
    row = experiment(method, **fields)
    g, p = prepare(api, sample, row)
    _, receipt = finished(api, p, next_(api, p))
    assert receipt["state"] == "running" and receipt["done"] == 1 and not receipt["error"], receipt
    assert len(calls) == 1 and calls[0].at == len(calls[0].events)
    step = worklist.load(g["key"])["steps"][0]
    items, o, state = sessions.load(worklist.record_path(step))
    name, (kind, x, y, _) = items[0]
    native, pr, _ = sample_route.resolve(row)
    assert state == "complete" and kind == "E" and len(x) == pr["points"] and o["conditionsFrom"] == row
    assert np.array_equal(name.source["方案折算电位 / V vs. RHE"], x + 0.3)
    assert np.array_equal(name.source["方案折算电流密度 / (mA/cm²)"], y * 4000)
    assert "接收累积电量 / C" not in name.source
    per = pr["pointsPerLeg"]
    assert np.array_equal(name.source["扫描段号"], 1 + np.arange(len(x)) // per)
    assert x[0] == pytest.approx(0.15176) and (pr["segments"] == 1 or x[per] == pytest.approx(0.09176))
    trace = name.metadata["样品采集核查"]
    assert trace["stop"]["sent"] == (2 if method == "tafel" else 0)
    assert trace["exit_sequence"] == "sent" and trace["closed"]
    if fields.get("period") == "515.39":
        assert pr["periodS"] == 515.39 and pr["sampleWindowS"] == 50
        assert pr["sampleWindowLimited"] and pr["effectiveSampleWindowS"] == 33.55392
        assert pr["timerPeriodS"] == pytest.approx(515.3882112)
        assert native.request[22:30] == bytes.fromhex("0100 0300 0000 0100")
        assert native.request[46:50] == bytes.fromhex("00ff ff00")
    if native.turnaround:
        assert calls[0].returned and trace["vertex"]["count"] == calls[0].vertex_count > 0
        turn = trace["series"]["tafel_turn"]
        assert turn["at"] == per and turn["stop"]["sent"] == 2
        if pr["automatic"]:
            assert turn["first_range"] == 5
            assert bytes.fromhex(turn["commands"][2])[18] == 5


@pytest.mark.parametrize(
    "sample,method,got,fields",
    [
        ("stop", "scv", 4, {}),
        ("stop", "scv", 4, dict(period="120", sample="31")),
        ("stop", "tafel", 4, {}),
        ("hold-stop", "tafel", 60, {}),
        ("range-hold-stop", "tafel", 60, {}),
        ("return-stop", "tafel", 64, {}),
    ],
    indirect=["sample"],
)
def test_stop(api, sample, method, got, fields):
    calls, _ = sample
    row = experiment(method, **fields)
    if method == "tafel":
        row["fields"]["hold"] = "3" if got == 60 else "0"
    g, p = prepare(api, sample, row)
    started = next_(api, p)
    before = monotonic() + 5
    while not calls and monotonic() < before:
        sleep(0.005)
    assert calls and calls[0].ready.wait(5)
    api._session.request_stop()
    _, out = finished(api, p, started, stop=True)
    assert out["state"] == "stopped" and not out["error"], out
    steps = worklist.load(g["key"])["steps"]
    assert steps[1]["state"] == "pending" and len(calls) == 1
    items, _, state = sessions.load(worklist.record_path(steps[0]))
    assert state == "stopped" and len(items[0][1][1]) == got
    assert calls[0].at == len(calls[0].events) and calls[0].returned == (got > 60)
    if got == 60:
        assert items[0][0].metadata["停止阶段"] == "首段已结束，返程未启动"


@pytest.mark.parametrize("period", ["515.4", "600", "2500"])
def test_scv_timer_wrap_is_visible_before_start(period):
    row = experiment("scv", period=period, sample="50", qt="0")
    preview = program(row)
    assert any("时钟溢出" in message for message in preview["warnings"])
    assert any("33.55392" in message for message in preview["warnings"])
    np.testing.assert_allclose(preview["windows"][0], [float(period) - 33.55392, float(period)])
    with pytest.raises(ValueError, match="时钟溢出"):
        sample_route.resolve(row)
    with pytest.raises(ValueError, match="2500"):
        program(experiment("scv", period="2500.01"))


@pytest.mark.parametrize(
    "sample,method",
    [
        ("turn-extra", "tafel"),
        ("hold-current", "tafel"),
        ("overcurrent", "scv"),
        ("overcurrent", "tafel"),
    ],
    indirect=["sample"],
)
def test_fault(api, sample, method):
    calls, _ = sample
    row = experiment(method, **({"auto": "off"} if method == "tafel" else {}))
    g, p = prepare(api, sample, row)
    _, out = finished(api, p, next_(api, p))
    assert out["error"] and out["done"] == 0 and not calls[0].returned, out
    assert len(calls) == 1 and not api.call("deviceQueueAdvance", p)["ok"]
    assert worklist.load(g["key"])["steps"][1]["state"] == "pending"


@pytest.mark.parametrize(
    "window,expected,width",
    [
        (".000494", 246, 3),
        (".000511", 255, 4),
        (".001002", 500, 4),
        (".002006", 1002, 4),
        (".131071", 65535, 5),
    ],
)
def test_window_width_selected_before_division(window, expected, width):
    p, _, _ = sample_route.resolve(experiment("scv", sample=window, period=".3"))
    assert p.timing.mode == width and p.timing.low == expected
    assert int.from_bytes(p.request[46:50], "little") == expected


def test_decade_and_limits_are_independent_of_load():
    for i in range(1, 13):
        p, pg, a = sample_route.resolve(
            experiment(
                "scv",
                ei="1.5213",
                ef="-.7287",
                period=".001",
                sample=".0003",
                sens="1e-" + str(i),
                segments="5",
            )
        )
        assert pg["points"] == 4500 and pg["lowV"] <= -1.0287 and pg["highV"] >= 1.2213
        assert p.request[18] == (7 if i == 8 else min(9, i))
        if i == 8:
            assert p.setup[3][0][8:] == bytes((1, 0))
        assert sample_route.channel(p, a, dict(zero=0.0, gain=1.0)).sensitivity == pytest.approx(10**-i)
    with pytest.raises(ValueError, match="合并"):
        sample_route.resolve(experiment("scv", segments="1000", si="1", ef=".09576"))


@pytest.mark.parametrize("damage", ["turn", "range", "vertex", "segment", "setup"])
def test_corrupt_transition_stops_queue(api, sample, monkeypatch, damage):
    from voltlab.workflow import sample_receipt

    original = sample_receipt.inspect

    def inspect(g, s, items, settings, state, summary):
        name = items[0][0]
        t = name.metadata["样品采集核查"]
        turn = t["series"]["tafel_turn"]
        if damage == "turn":
            turn["stop"]["sent"] = 1
        if damage == "range":
            turn["commands"][-1] = "00"
        if damage == "vertex":
            t["vertex"]["peak_abs_A"] += 1
        if damage == "segment":
            name.source["扫描段号"] = name.source["扫描段号"].copy()
            name.source["扫描段号"][60] = 1
        if damage == "setup":
            t["steps"][11]["request_hex"] = "00"
        return original(g, s, items, settings, state, summary)

    monkeypatch.setattr(sample_receipt, "inspect", inspect)
    _, p = prepare(api, sample, experiment("tafel"))
    _, receipt = finished(api, p, next_(api, p))
    assert receipt["error"] and receipt["done"] == 0 and len(sample[0]) == 1
    assert not api.call("deviceQueueAdvance", p)["ok"]


@pytest.mark.parametrize("sample", ["echo-range"], indirect=True)
@pytest.mark.parametrize("legs", ["1", "2"])
def test_fully_observed_slot13_tag(api, sample, legs):
    from voltlab.workflow import sequence_receipt

    g, p = prepare(api, sample, experiment("tafel", segments=legs, hold="0"))
    _, out = finished(api, p, next_(api, p))
    assert not out["error"] and out["done"] == 1, out
    group = worklist.load(g["key"])
    s = group["steps"][0]
    items, _, state = sequence_receipt.inspect(group, s, worklist.record_path(s))
    nm, (_, x, _, _) = items[0]
    t = nm.metadata["样品采集核查"]
    series = t["series"]
    assert state == "complete" and series["received"] == len(x) == 60 * int(legs)
    assert series["post_stop_range"] == nm.source["量程码"][-1]
    assert t["stop"]["before_esc"] == 0 and t["stop"]["after_esc"] == [1, 12]
    if legs == "2":
        first = series["tafel_turn"]
        assert first["last_conversion_hex"] == sample[0][0].words[59].hex()
        assert first["stop"]["after_esc"] == [1, 12]
        assert int(first["commands"][-1][36:38], 16) == first["first_range"] == 5
        assert series["post_stop_range"] != first["first_range"]
        from voltlab.acquisition.trailer import tafel_segment
        from voltlab.workflow import linear_receipt

        native, _, audit = sample_route.resolve(experiment("tafel", segments=legs, hold="0"))
        assert tafel_segment(t, native)
        for record, key, bad in (
            (first["stop"], "before_esc", None),
            (first["stop"], "after_esc", [0, 12]),
            (first["stop"], "replies", ["55", "aa", "55"]),
            (first["stop"], "quiet_ms", 199),
            (first, "first_range", 4),
            (t["firmware"], "version", "0.1"),
        ):
            good = record[key]
            record[key] = bad
            assert not tafel_segment(t, native)
            record[key] = good
        first["last_conversion_hex"] = "050000"
        spec = sample_route.channel(native, audit, dict(zero=0.0, gain=1.0))
        with pytest.raises(ValueError, match="末次转换"):
            linear_receipt.verify(t, native, spec, nm.source, 0.001, False)


@pytest.mark.parametrize("sample", ["turn-wrong", "turn-late", "turn-fixed"], indirect=True)
def test_tag_requires_auto_mode_correct_value_and_timing(api, sample, request):
    fixed = request.node.callspec.params["sample"] == "turn-fixed"
    g, p = prepare(api, sample, experiment("tafel", auto="off" if fixed else "on"))
    _, out = finished(api, p, next_(api, p))
    assert out["error"] and out["done"] == 0 and not sample[0][0].returned
    assert not api.call("deviceQueueAdvance", p)["ok"]
    assert worklist.load(g["key"])["steps"][1]["state"] == "pending"
