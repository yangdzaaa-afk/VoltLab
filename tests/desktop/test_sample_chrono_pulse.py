"""Exercise timed and incremented native pulses via ordinary sample review."""

from time import monotonic, sleep

import numpy as np
import pytest

from tests.desktop.sample_steps_peer import experiment
from tests.desktop.test_device_sequence import api as api
from tests.desktop.test_device_sequence import confirmed, finished, next_, ok
from tests.desktop.test_sample_sequence import sample as sample
from voltlab.experiments import sample_route
from voltlab.workflow import sample_bytes, sequence_receipt, sessions, worklist


def prepare(api, sample, row):
    calls, rows = sample
    rows[:] = [row, rows[0]]
    g = ok(api, "deviceQueueReview", dict(title="Current pulses", samples=rows))
    assert not calls and g["steps"][0]["plan"]["program"]["control"] == "pulse-time"
    return g, confirmed(api, g)


@pytest.mark.parametrize(
    ("method", "fields", "n", "channels"),
    [
        ("dpa", dict(cleanT="0"), 12, 3),
        ("dpa", dict(cleanT=".0005", open1="on", t1=".01"), 12, 3),
        ("ddpa", dict(cleanT=".001", cleanT2=".0007", open1="on", open2="on", qt=".06"), 12, 4),
        ("tpa", dict(t1=".0005", t2=".001", open1="on", incr="5", ef=".21"), 10, 1),
        ("dpa", dict(open1="on"), 12, 3),
        ("ddpa", dict(open1="on", open2="on", qt="0.06"), 12, 4),
        ("ddpa", dict(open2="on"), 12, 4),
        ("tpa", dict(open1="on", incr="4"), 20, 1),
        ("ddpa", dict(qt="0.06"), 12, 4),
        ("tpa", dict(t1="0", t2="0"), 12, 1),
        ("tpa", dict(incr="4", qt="0.06"), 20, 1),
        ("tpa", dict(incr="5", ef="0.21"), 10, 1),
    ],
)
def test_phases(api, sample, method, fields, n, channels):
    row = experiment(method, **fields)
    g, p = prepare(api, sample, row)
    reviewed = g["steps"][0]["plan"]["program"]
    _, out = finished(api, p, next_(api, p))
    assert out["state"] == "running" and not out["error"] and out["done"] == 1, out
    wire = sample[0][0]
    assert wire.at == len(wire.events) and bool(wire.monitored) == bool(fields.get("qt"))
    g = worklist.load(g["key"])
    step = g["steps"][0]
    items, o, state = sequence_receipt.inspect(g, step, worklist.record_path(step))
    assert state == "complete" and o["conditionsFrom"] == row
    name, (axis, x, y, _) = items[0]
    assert step["kind"] == axis == ("E" if "incr" in fields else "t") and len(x) == n
    trace = name.metadata["样品采集核查"]
    assert (
        trace["stop"]["sent"] == 2
        and trace["series"]["conversions"] == len(wire.words) * len(wire.words[0]) // 5
    )
    assert len(items) == channels
    expected = [j for j, key in ((1, "open1"), (4, "open2")) if fields.get(key) == "on"]
    zero_repeat = [j for j, dt in enumerate(reviewed["seconds"], 1) if 0 < dt < 0.001]
    assert reviewed.get("zeroRepeatPhases", []) == zero_repeat
    expected = [j for j in expected if j not in zero_repeat]
    assert reviewed.get("openPhases", []) == expected
    assert not set(reviewed["measured"]).intersection(expected)
    for item, _ in items:
        assert item.metadata.get("每周期开路段序号", []) == expected
    for nm, (_, xx, yy, _) in items:
        assert np.array_equal(xx, x)
        if axis == "E":
            assert np.array_equal(nm.source["方案折算电位 / V vs. RHE"], x + 0.30)
            assert x[0] == pytest.approx(-0.036 if fields["incr"] == "4" else -0.045)
        else:
            assert "方案折算电位 / V vs. RHE" not in nm.source
            assert x[0] == pytest.approx(sum(nm.metadata["各段时长 / s"]))
        assert np.array_equal(nm.source["方案折算电流密度 / (mA/cm²)"], yy * 4000)
        assert sample_bytes._words(nm, len(x), len(wire.words[0])).tobytes() == b"".join(wire.words)
    if method == "dpa":
        assert np.array_equal(y, (items[1][1][2] - items[2][1][2]).astype("f"))
    if method == "ddpa":
        from voltlab.workflow.pulse_review import available

        assert available(name, axis) == "pulsePairs"
        for j, (_, d) in enumerate(items, 1):
            assert np.array_equal(name.source[f"采样分量 {j} 电流 / A"], d[2])


@pytest.mark.parametrize("sample", ["part_stop"], indirect=True)
@pytest.mark.parametrize("fields", [{}, dict(cleanT=".0005", cleanT2=".001", open2="on")])
def test_cancel(api, sample, fields):
    g, p = prepare(api, sample, experiment("ddpa", **fields))
    first = next_(api, p)
    until = monotonic() + 5
    while not sample[0] and monotonic() < until:
        sleep(0.01)
    assert sample[0][0].ready.wait(5)
    api._session.request_stop()
    _, out = finished(api, p, first, stop=True)
    assert out["state"] == "stopped" and not out["error"] and len(sample[0]) == 1, out
    g = worklist.load(g["key"])
    step = g["steps"][0]
    items, _, state = sequence_receipt.inspect(g, step, worklist.record_path(step))
    assert state == "stopped" and [len(d[1]) for _, d in items] == [4, 4, 4, 4]
    assert g["steps"][1]["state"] == "pending" and not api.call("deviceQueueAdvance", p)["ok"]


@pytest.mark.parametrize("sample", ["overcurrent", "exit"], indirect=True)
@pytest.mark.parametrize("fields", [{}, dict(cleanT2=".0005", open2="on", qt=".06")])
def test_no_next(api, sample, fields):
    g, p = prepare(api, sample, experiment("ddpa", **fields))
    _, out = finished(api, p, next_(api, p))
    assert out["error"] and len(sample[0]) == 1
    assert worklist.load(g["key"])["steps"][1]["state"] == "pending"


@pytest.mark.parametrize(
    ("duration", "sens", "bandwidth", "first", "second", "relay", "boost"),
    [
        (".0005", "1e-8", 2, 5, 5, 8, 0),
        (".001", "1e-7", 2, 3, 3, 6, 1),
        (".00101", "1e-7", 1, 3, 3, 7, 0),
        (".00449", "1e-8", 1, 3, 3, 7, 1),
        (".0045", "1e-8", 2, 3, 4, 7, 1),
    ],
)
def test_short_conditioning(duration, sens, bandwidth, first, second, relay, boost):
    from struct import unpack

    native, program, _ = sample_route.resolve(experiment("tpa", t1="0", t2=duration, sens=sens))
    setup = [packet for packet, _ in native.setup]
    assert unpack("<3H", setup[0][4:]) == (1, bandwidth, first)
    assert unpack("<2H", setup[1][4:]) == (0, second)
    assert unpack("<H", setup[2][4:]) == (relay,)
    assert unpack("<3H", setup[3][4:]) == (0, 0, boost)
    words = unpack("<56H", native.request[4:])
    assert words[33:37] == (0, 0, int(duration != ".0005"), 0)
    assert words[13] and program["measured"] == [3]
    assert program["connectedV"] == program["levelsV"][1]


def test_reject_boundary(api, sample):
    for row in (
        experiment("ddpa", clean2="1.101"),
        experiment("ddpa", clean2="1.101", cleanT2=".0007", open2="on"),
        experiment("tpa", e1="1.101", t1=".0005", open1="on"),
        experiment("tpa", e2="-.21"),
        experiment("ddpa", open2="on", clean2="1.101"),
        experiment("dpa", open1="on", clean="1.101", qt="0"),
        experiment("ddpa", open2="other"),
    ):
        assert not api.call("deviceQueueReview", dict(title="limit", samples=[row]))["ok"], row["fields"]
    assert not sample[0]
    with pytest.raises(ValueError, match="越过终点"):
        sample_route.resolve(experiment("tpa", incr="3", ef=".34"))


@pytest.mark.parametrize("method", ["swv", "ddpa"])
@pytest.mark.parametrize("sample", ["part_trip"], indirect=True)
def test_check_first_word_before_next_phase(api, sample, method):
    calls, rows = sample
    rows[:] = [experiment(method), rows[0]]
    g = ok(api, "deviceQueueReview", dict(title="First", samples=rows))
    p = confirmed(api, g)
    _, out = finished(api, p, next_(api, p))
    assert out["error"] and len(calls) == 1
    step, after = worklist.load(g["key"])["steps"]
    items, _, state = sessions.load(worklist.record_path(step), raw_sample_channels=True)
    assert state == "incomplete" and after["state"] == "pending"
    trace = items[0][0].metadata["样品采集核查"]
    assert trace["series"]["rejected"]["raw_hex"] == calls[0].fragment.hex()
    assert trace["series"]["rejected"]["component"] == 1
    assert trace["exit_sequence"] == "sent" and trace["closed"] and trace["stop"]["sent"] == 2


@pytest.mark.parametrize("method", ["dpa", "ddpa", "tpa"])
def test_live_scale_count_has_no_effect_on_electrode_or_adc(method):
    normal, _, _ = sample_route.resolve(experiment(method))
    for scales in ("2", "3"):
        native, program, _ = sample_route.resolve(experiment(method, scales=scales))
        assert program["currentScales"] == int(scales)
        assert program["nominalFullScaleA"] == 0.01
        assert native.request == normal.request and native.setup == normal.setup
    with pytest.raises(ValueError):
        sample_route.resolve(experiment(method, scales="4"))


def test_scale_monitor_keeps_reversed_potential_and_latest_sample():
    from voltlab.reporting.live_current import snapshot

    _, p, _ = sample_route.resolve(experiment("tpa", scales="3", incr="5", ef=".21"))
    x = np.array([-0.045, -0.050, -0.055])
    y = np.array([0.00001, -0.00007, 0.0002])
    live = snapshot(p, ("", ("E", x, y, None)), 0)
    assert live["limits"] == pytest.approx([-0.09, -0.04])
    assert np.array_equal(live["x"], x[::-1])
    assert np.array_equal(live["y"], y[::-1])
    assert live["last"] == [x[-1], y[-1]]
