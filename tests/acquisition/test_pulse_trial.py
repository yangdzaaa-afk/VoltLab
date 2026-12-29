"""Check pulse clocks, independent circuit responses, partial records and derived displays."""

from io import BytesIO

import numpy as np
import pytest
from openpyxl import load_workbook

from tests.acquisition.test_sweep_trial import receive
from tests.experiments.test_station import setup_row
from voltlab.acquisition import pulse_trial as pulses
from voltlab.acquisition.decoders import pulse_clock as clock
from voltlab.acquisition.framing import coordinates
from voltlab.desktop.controllers.trials import create
from voltlab.experiments.station import program, rebase, resolve_trial
from voltlab.reporting.workbook import book
from voltlab.workflow.pipeline import prepare
from voltlab.workflow.prefix import visible_name
from voltlab.workflow.pulse_review import available, review


def source(k, **fields):
    row = setup_row(k)
    row["fields"].update(fields)
    return create("pulses", row)


@pytest.mark.parametrize("k", pulses.METHODS)
@pytest.mark.parametrize(
    "extra",
    [
        {},
        {
            "t1": 0.23,
            "t2": 0.17,
            "t3": 0.128,
            "t4": 0.019,
            "cleanT": 0.123,
            "cleanT2": 0.18,
            "open1": "on",
            "open2": "on",
        },
    ],
)
def test_pulse_record_and_prefix(k, extra):
    z = source(k, repeat=80, **extra)
    raw = dict(z.design, basis="raw", fields=rebase(z.design, "raw"))
    assert create("pulses", raw).data == z.data
    items = receive(z)
    assert len(items) == {"ddpa": 4, "dpa": 3}.get(k, 1)
    plan = program(z.design)
    label, (kind, x, y, _) = items[0]
    assert z.planned == len(x) == plan["samples"] == 80 and kind == "t"
    assert label.source["名义周期末 / s"][-1] == pytest.approx(plan["duration"])
    for (p, (_, u, v, _)), (name, (_, t, i, _)) in zip(receive(z, True), items, strict=True):
        m = len(u)
        np.testing.assert_array_equal(u, t[:m])
        np.testing.assert_array_equal(v, i[:m])
        for key, data in p.source.items():
            np.testing.assert_array_equal(data, name.source[key][:m])
    mode = available(label, kind)
    if mode:
        _, t0 = review(items[:1], dict(mode=mode))
        _, t1 = review([(visible_name(label, 7), ("t", x[:7], y[:7], None))], dict(mode=mode))
        for full, prefix in zip(t0[-1], t1[-1], strict=True):
            np.testing.assert_array_equal(full[:7], prefix)
    if k == "dpa":
        np.testing.assert_array_equal(y, (items[1][1][2] - items[2][1][2]).astype("f4"))


@pytest.mark.parametrize("down", [True, False])
@pytest.mark.parametrize("inc,n", [(1, 20), (1.5, 13), (3, 6), (10, 2)])
def test_tpa_first_full_step_and_no_overrun(down, inc, n):
    sign = -1 if down else 1
    z = source("tpa", e3=0.1, ef=0.1 + sign * 0.02, incr=inc, t1=0, t2=0, t3=0.125)
    (item,) = receive(z)
    name, (kind, x, y, _) = item
    assert z.planned == n and kind == "E"
    plotted = prepare([item], dict(basis="raw", ref=z.design["ref"], mode="raw"))
    np.testing.assert_allclose(plotted[1][0][1], 0.1 + sign * inc * np.arange(1, n + 1) / 1000, atol=1e-9)
    np.testing.assert_allclose(name.source["脉冲 3 结束 / s"], 2 + np.arange(1, n + 1) * 0.125)
    # The initially charged capacitor can oppose the direction of a step.
    f, _ = resolve_trial(z.design, pulses.METHODS)
    v = f["ei"]
    duration = 0.125
    ratio = 1.5 / duration * (np.exp(-duration * 4 / 3) - np.exp(-2 * duration))
    for level, measured in zip(x, y, strict=True):
        assert measured == pytest.approx((level + (level - v) * ratio) / 1e4, abs=1e-10)
        v = level + (v - level) * np.exp(-duration * 2)


def test_tpa_descriptor_rejects_inconsistent_data():
    z = source("tpa", incr=2, ef=0.14, e3=0.1)
    f, n = resolve_trial(z.design, pulses.METHODS)
    spec, axis, *_ = pulses._program("tpa", f, n)
    assert len(list(coordinates(spec, axis))) == n
    for invalid in (
        dict(extra=1),
        dict(third=[0, 0.1, 0.007]),
        dict(durations=[0.1, 0.15, 0.15]),
        dict(durations=[0, -1, 0.01]),
    ):
        with pytest.raises(ValueError):
            coordinates(spec, dict(axis, **invalid))


@pytest.mark.parametrize("step", [True, 0, -1e-3, 1e-99, 1e-9, float("nan"), float("inf"), 0.0101])
def test_tpa_range_guard(step):
    with pytest.raises(ValueError):
        clock.third_count(0.04, 0.05, step)


def test_identical_levels_sample_equilibrium_load():
    z = source("ipad", repeat=10, **dict.fromkeys(("ei", "peak", "ret", "stay", "ox", "red"), 0.81))
    (item,) = receive(z)
    label, (_, _, y, _) = item
    f, _ = resolve_trial(z.design, pulses.METHODS)
    np.testing.assert_allclose(y, f["ei"] / 1e4, atol=1e-10)
    _, table = review([item], dict(mode="pulseCharge"))
    np.testing.assert_allclose(table[-1][-2], np.cumsum(y * 0.42))
    np.testing.assert_allclose(table[-1][-1], np.cumsum(y * 0.8), rtol=1e-6)
    np.testing.assert_allclose(label.source["积分结束 / s"] - label.source["积分开始 / s"], 0.42)


def test_cleaning_and_open_circuit_do_not_reset_charge():
    # C discharges through 20 kΩ under open circuit. At the next
    # potential step the transient relaxes through 10 kΩ only.
    z = source("dpa", open1="on", cleanT=0.4, t1=0.3, t2=0.21, repeat=10)
    f, n = resolve_trial(z.design, pulses.METHODS)
    _, (_, _, first, _) = receive(z)[1]
    v = f["ei"]
    expected = []
    for _ in range(n):
        v *= np.exp(-0.4)
        e = f["e1"]
        expected.append((e + (e - v) * 5 * (np.exp(-0.4) - np.exp(-0.6))) / 1e4)
        v = e + (v - e) * np.exp(-0.6)
        v = f["e2"] + (v - f["e2"]) * np.exp(-0.42)
    np.testing.assert_allclose(first, expected, atol=1e-10)


def test_integration_follows_linear_ramps():
    # Independent trapezoidal integration of the applied waveform and
    # the capacitor's state in the selected portion of the first cycle.
    z = source("ipad", forward=0.232, backward=0.308, stay=0.09, repeat=10)
    f, _ = resolve_trial(z.design, pulses.METHODS)
    v = f["ei"]
    charge = 0.01 * v / 1e4
    for start, end, seconds in (("ei", "peak", 0.232), ("peak", "ret", 0.308), ("stay", "stay", 0.01)):
        a, b = f[start], f[end]
        t = np.linspace(0, seconds, 1001)
        signal = a + (b - a) * t / seconds
        vc = signal - (b - a) * 0.5 / seconds + (v - a + (b - a) * 0.5 / seconds) * np.exp(-2 * t)
        charge += np.trapezoid((2 * signal - vc) / 1e4, t)
        v = vc[-1]
    label, (_, _, y, _) = receive(z)[0]
    assert y[0] * 0.56 == pytest.approx(charge, abs=1e-10)
    assert label.metadata["积分窗 / ms"] == pytest.approx(560)


def test_trial_saturation_is_visible():
    z = source("ipad", repeat=10, sens=1e-10, forward=1, backward=1)
    name, (_, _, y, _) = receive(z)[0]
    assert "65535" in z.note and "削顶" in z.note
    assert np.all(np.abs(y) < 1.001e-9)
    assert np.all(name.source["溢出标志"])


@pytest.mark.parametrize("k,mode", [("ddpa", "pulsePairs"), ("ipad", "pulseCharge")])
def test_pulse_workbook_and_area_conversion(k, mode):
    records = receive(source(k, repeat=10))
    for item in records:
        args = dict(mode=mode, area="0.5")
        (axes, rows, _), table = review([item], args)
        prepared = prepare([item], args)
        workbook = load_workbook(BytesIO(book(prepared, [item], args)), data_only=True)
        assert workbook.active.title == table[0]
        values = list(workbook.active.values)
        assert list(values[1]) == table[-2]
        np.testing.assert_allclose(np.asarray(values[2:], float), np.asarray(table[-1]).T, rtol=2e-15)
        if k == "ddpa":
            assert "density" in axes[1]
            for part, (_, _, y, _) in enumerate(rows):
                first = records[part * 2][1][2]
                second = records[part * 2 + 1][1][2]
                np.testing.assert_allclose(y, 2000 * (first - second))
                np.testing.assert_array_equal(table[-1][part - 2], first - second)
        else:
            assert axes[1] == "Charge (C)"


@pytest.mark.parametrize(
    "change",
    ["current", "voltage", "width", "charge", "period", "time", "clock", "short", "area", "gain"],
)
def test_reject_mismatched_original_columns(change):
    k = "ddpa" if change in ("current", "voltage", "gain", "area") else "ipad"
    name, (kind, x, y, _) = receive(source(k, repeat=10))[0]
    name.source = {k: v.copy() for k, v in name.source.items()}
    mode = available(name, kind)
    opts = dict(mode=mode)
    if change == "current":
        y = y * 1.01
    elif change == "voltage":
        name.source["换算电压 1 / V"][1] += 0.01
    elif change == "width":
        name.metadata["积分窗 / ms"] += 1
    elif change == "charge":
        name.source["接收累积电量 / C"][5] += 1e-9
    elif change == "period":
        name.metadata["周期 / ms"] = 10
    elif change == "time":
        x = x + 0.1
    elif change == "clock":
        name.metadata["采样间隔 / s"] = 1
    elif change == "short":
        name.source["接收累积电量 / C"] = y[:-1]
    elif change == "gain":
        name.source["灵敏度 / (A V⁻¹)"][0] = 0
    else:
        opts["area"] = "-1"
    with pytest.raises(ValueError):
        review([(name, (kind, x, y, None))], opts)
