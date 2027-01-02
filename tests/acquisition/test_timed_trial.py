"""Check the numerical inputs to time-dependent trials without any device."""

import numpy as np
import pytest

from tests.experiments.test_station import setup_row
from voltlab.acquisition import synthetic, timed_trial
from voltlab.acquisition.checks.be_history import PRE, Storage
from voltlab.acquisition.decoders.adc import Channel, single
from voltlab.acquisition.phased.be_capture import Source as Electrolysis
from voltlab.acquisition.source import Source
from voltlab.data import TraceName, phases
from voltlab.experiments.station import rebase, resolve_timed
from voltlab.experiments.thresholds import check_limit, current_ratios
from voltlab.workflow.phase_report import verify_background


def source(k="be", basis="rhe", **kwargs):
    row = setup_row(k)
    row.update(basis=basis)
    row["fields"].update(kwargs)
    args = resolve_timed(row)
    if k == "be":
        return Electrolysis(row, **args)
    raw, title, note = timed_trial.trial(k, **args)
    assert note
    return Source(data=raw, title=title, design=row)


def read(z):
    with z.open() as (fp, c, _):
        while c.advance(fp):
            pass
        assert c.closed and not c.issue and c.count == z.planned
        items = c.traces(TraceName)
    if getattr(z, "phased", False):
        phases.validate(items)
        verify_background(items)
    for name, d in items:
        assert name.metadata["试读方案"] == z.design
        assert np.all(np.diff(d[1]) > 0)
        assert all(len(v) == len(d[1]) for v in name.source.values())
    return items


@pytest.mark.parametrize(
    "dt,preview,seconds,expected,timed",
    [(1, 60, 10.001, 11, True), (1, 4, 10, 4, False), (0.03, 30, 10, 334, True)],
)
def test_be_preview_and_main_clock_are_independent(dt, preview, seconds, expected, timed):
    z = source(dt=dt, preTime=1.1, duration=preview, beRunTime=seconds, ratio=0)
    pre, main = read(z)
    assert len(pre[1][1]) == 11 and len(main[1][1]) == expected
    assert ("运行时间结束" in z.note) == timed


@pytest.mark.parametrize(
    "dt", [0.01, 0.035, 0.0599, 0.075, 0.099, 0.1, 0.136, 0.14, 0.2, 0.5, 1.0, 10, 30.0, 99.0]
)
def test_grouped_current_charge_and_residual_from_original_words(dt):
    z = source(dt=dt, preTime=1.55, duration=max(60, 6 * dt), ratio=1)
    (pre, (_, t, y, _)), (n, d) = read(z)
    assert len(t) == 16 and t[0] == PRE.spacing
    assert pre.source["接收序号"][0] == 1
    assert check_limit(pre, ("t", t, y, None), z.design) is None
    store = Storage(PRE)
    for current in y:
        store.feed(current)
    bg, count = store.residual()
    s = n.source
    assert np.all(s["残余电流 / A"] == bg) and count == 10
    assert s["累计时间 / s"][0] == t[-1] + d[1][0]
    assert np.array_equal(s["净电量 / C"], s["接收累积电量 / C"] - bg * d[1])
    stage = z.stages[-1]
    rec = Storage(stage.timing)
    expected = []
    spec = stage.spec
    for j, b in enumerate(stage.records()):
        p = spec.sample(b, j + 1, rec.charge)
        r = rec.feed(p.values[0])
        if r:
            expected.append(r)
    assert np.array_equal(current_ratios(d[2], name=n), [p.ratio for p in expected])
    assert np.array_equal(s["接收累积电量 / C"], [p.charge for p in expected])
    assert np.array_equal(d[2], [p.current for p in expected])
    event = check_limit(n, d, z.design)
    if z.maximum > stage.groups:
        assert event["point"] == len(expected) and expected[-1].ratio < 1.0
    else:
        assert event.get("point") in (None, len(expected))


@pytest.mark.parametrize("time", [0.0001, 0.001, 0.1, 5, 200])
def test_ungrouped_voltage_and_compressed_host_residual_keep_all_input(time):
    z = source(preTime=time, duration=1, ratio=0, dt=0.035)
    items = read(z)
    assert z.lengths[-1] == 33
    assert len(items) == (1 if time <= 0.0001 else 2)
    assert ("净电量 / C" in items[-1][0].source) == (len(items) == 2)
    if time == 200:
        assert len(items[0][1][1]) == 2000
        assert items[1][0].source["背景取点数"][0] == 10


def test_zero_initial_current_and_strict_group_limit():
    z = source(ei=0, basis="raw", ratio=100, duration=3)
    [(n, d)] = read(z)
    assert len(d[1]) == 30 and not np.any(d[2])
    assert current_ratios(d[2], name=n) is None
    assert "初始电流为零" in check_limit(n, d, z.design)["text"]
    first = source(ei=0.2, basis="raw", ratio=100, duration=4)
    assert first.lengths == (2,)
    assert first.stages[-1].spec.length == 2


def test_timed_plan_is_invariant_to_reference_input_scale():
    z = source("it", dt=0.02, duration=1)
    raw = rebase(z.design, "raw")
    alt = source("it", basis="raw", **raw)
    assert alt.data == z.data
    [(n, (_, t, y, _))] = read(z)
    level = float(raw["ei"])
    assert y[0] == pytest.approx(level * (1e-6 + (-np.expm1(-0.01)) / 0.01 / 1000), rel=1e-6)
    assert len(y) == 50 and t[-1] != 1
    assert t[-1] == np.full(50, 0.02, dtype="f4").cumsum()[-1]
    assert n.source["接收累积电量 / C"][0] == single(y[0] * single(0.02))


def test_current_saturation_is_visible_and_flagged():
    [(n, (_, _, y, _))] = read(source("it", ei=0.5, sens=1e-9, basis="raw", duration=1))
    assert n.metadata["溢出点数"] == len(y) and all(n.source["溢出标志"])
    assert all(abs(y) < 1e-8)


@pytest.mark.parametrize("gain", ["1", "10", "100", "1000"])
def test_noise_input_polarity_and_gain_in_single_and_paired_channels(gain):
    both = read(source("ecn", gain=gain))
    for i, k in enumerate(("i", "e")):
        [(n, d)] = read(source("ecn", signal=k, gain=gain))
        paired = both[i][1]
        assert d[0] == paired[0] == ("t", "U")[i]
        assert np.array_equal(d[1], paired[1]) and np.array_equal(d[2], paired[2])
        if i:
            assert n.metadata["电压放大倍数"] == int(gain)


def test_open_circuit_trial_uses_full_selected_periods_without_float_drift():
    from voltlab.acquisition.framing import coordinates

    z = source("ocp", basis="raw", el=-1, eh=1, duration="2.097152", dt="0.000008", clockPolicy="native")
    [(name, (_, x, _, _))] = read(z)
    assert name.metadata["试读方案"]["fields"]["dt"] == "0.000008"
    assert np.array_equal(x, np.arange(1, 131073) * 16e-6)
    with z.open() as (_, capture, _):
        old = np.fromiter(coordinates(capture.spec, {}), float)
    assert old[-1] == np.cumsum(np.full(len(x), 16e-6, dtype="f"))[-1] != x[-1]


@pytest.mark.parametrize(("lo", "hi", "edge"), [(-0.18, 0, "低限"), (-1, -0.2, "高限"), (-1, 1, "")])
def test_open_circuit_alert_continues_to_end(lo, hi, edge):
    z = source("ocp", basis="raw", el=lo, eh=hi, duration=10, dt=0.1)
    [(n, d)] = read(z)
    event = check_limit(n, d, z.design)
    assert len(d[1]) == 100
    if edge:
        assert event["point"] == 1 and edge in event["text"]
    else:
        assert "未达限" in event["text"]


@pytest.mark.parametrize(
    ("k", "kw"),
    [
        ("it", dict(duration=0.1, dt=0.1)),
        ("it", dict(duration=60, dt=1e-6)),
        ("be", dict(duration=0.1, dt=0.1)),
        ("be", dict(duration=100000, dt=0.01)),
        ("ocp", dict(duration=1, dt=1)),
    ],
)
def test_invalid_timing_never_allocates_a_full_trial(k, kw):
    with pytest.raises(ValueError):
        source(k, **kw)


@pytest.mark.parametrize(
    "cols", [[[1]], [[1, 65536]], [[-1, 0]], [[1, 1.5]], [[float("inf"), 1]], [[0, 1], [0, 1]]]
)
def test_synthetic_adc_writer_rejects_unequal_or_overflowing_columns(cols):
    channel = Channel("OCPT", 2, 2, 2.5, 0, 1, 2.4, 0.1)
    with pytest.raises(ValueError):
        synthetic.records(channel, {}, [cols])
