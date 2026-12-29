"""End-to-end signal, phase and time checks for editable scanning trials."""

import numpy as np
import pytest

from tests.experiments.test_station import setup_row
from voltlab.acquisition import sweep_trial
from voltlab.data import TraceName
from voltlab.desktop.controllers.trials import create
from voltlab.experiments.station import program, rebase
from voltlab.workflow.pipeline import prepare


def source(k, **fields):
    row = setup_row(k)
    row["fields"].update(fields)
    return create("sweeps", row)


def receive(z, partial=False):
    with z.open() as (fp, c, _):
        while c.advance(fp):
            if partial and c.count >= z.planned // 2:
                break
        items = c.traces(TraceName)
        assert not c.issue and c.count <= z.planned
        if not partial:
            assert c.closed and c.count == z.planned
        else:
            assert 0 < c.count < z.planned
    for label, (_, x, _, _) in items:
        assert label.metadata["试读方案"] == z.design
        assert label.metadata["试读说明"] == z.note
        assert all(len(col) == len(x) for col in label.source.values())
    return items


def analysis(z, item):
    return prepare(
        [item],
        dict(currentSign="record", basis="raw", ref=z.design["ref"], mode="autopeak"),
        preview=True,
    )[1].metrics


@pytest.mark.parametrize("k", sweep_trial.METHODS)
@pytest.mark.parametrize("down", [False, True])
def test_record_and_restore_raw_coordinates(k, down):
    args = {} if not down else (dict(ei=0.6, pn="n") if k == "cv" else dict(ei=0.7, ef=0.2))
    z = source(k, si=1, cl=2, segments=2, **args)
    raw = dict(z.design, basis="raw", fields=rebase(z.design, "raw"))
    assert z.data == create("sweeps", raw).data
    items = receive(z)
    assert len(items) == (3 if k in ("swv", "acv", "shacv") else 1)
    plan = program(z.design)
    name, (_, x, y, _) = items[0]
    assert plan["samples"] == z.planned == len(x)
    assert np.sign(x[1] - x[0]) == (-1 if down else 1)
    assert np.all(np.diff(name.source["名义采样结束 / s"]) > 0)
    assert name.source["名义采样结束 / s"][-1] == pytest.approx(plan["duration"])
    metrics = analysis(z, items[0])
    if k in ("cv", "dpv", "swv", "dnpv", "npv"):
        assert metrics
    prefix = receive(z, True)
    end = len(prefix[0][1][1])
    for (label, d), (other, u) in zip(prefix, items, strict=True):
        np.testing.assert_array_equal(d[1], u[1][:end])
        np.testing.assert_array_equal(d[2], u[2][:end])
        for key, col in other.source.items():
            np.testing.assert_array_equal(label.source[key], col[:end])


@pytest.mark.parametrize("si", [1.0, 1.1, 1.5, 2, 3, 4, 7, 1.057])
@pytest.mark.parametrize("down", [False, True])
def test_cv_autopeaks_survive_reversals(si, down):
    z = source("cv", si=si, ei=0.6 if down else 0.2, pn="n" if down else "p", cl=3)
    (item,) = receive(z)
    metrics = analysis(z, item)
    assert [m["扫描段"] for _, m in metrics] == [1, 2, 3]
    assert metrics[0][1]["ip / A"] * (-1 if down else 1) > 0
    assert abs(metrics[0][1]["Ep / V"] - (0.344 if down else 0.456)) <= si / 1000
    n, (_, x, y, _) = item
    assert len(x) == len(y) and n.source["扫描段"][-1] == 3
    assert ("理想步长" in z.note) == (si == 1.057)


def test_tafel_resets_clock_after_incomplete_last_step_and_dwell():
    z = source("tafel", ei=-0.01, ef=0.01, si=3, segments=2, hold=7, qt=2)
    ((name, (_, x, y, _)),) = receive(z)
    assert len(x) == 12 and np.ptp(x) < 0.020001 and y[0] < 0 < y[6]
    np.testing.assert_allclose(
        name.source["名义采样结束 / s"], [5, 8, 11, 14, 17, 20, 32, 35, 38, 41, 44, 47]
    )
    np.testing.assert_array_equal(name.source["扫描段"], [1] * 6 + [2] * 6)


def test_operator_fields_change_the_observable_and_report_overload():
    low = source("cv", v=50)
    high = source("cv", v=200)
    amp = lambda z: max(receive(z)[0][1][2])
    assert amp(high) / amp(low) == pytest.approx(2, rel=0.003)
    assert amp(source("scv", sample=0.03)) > amp(source("scv", sample=0.002))
    tiny = source("lsv", sens=1.0e-9)
    assert "削顶" in tiny.note and np.max(receive(tiny)[0][0].source["溢出标志"]) == 1
    auto = source("lsv", sens=1.0e-9, auto="on")
    assert "中途换挡" in auto.note and "削顶" not in auto.note
    assert amp(auto) > amp(tiny) * 100


def test_pulses_and_ac_phase_combinations():
    (_, (_, _, d, _)), (_, (_, _, a, _)), (_, (_, _, b, _)) = receive(source("swv", freq=32))
    np.testing.assert_allclose(d, a - b, rtol=1e-6)
    pos, neg = [receive(source("dpv", amp=v))[0][1][2] for v in (5, -5)]
    assert np.argmax(pos) < np.argmax(neg) and min(max(pos), max(neg)) > 1e-6
    for k in ("acv", "shacv"):
        (_, (_, _, mag, _)), (_, (_, _, i, _)), (_, (_, _, q, _)) = receive(source(k, freq=50))
        np.testing.assert_allclose(mag, np.hypot(i, q), rtol=1.0e-6)
        p = np.argmax(mag)
        assert q[p] / i[p] == pytest.approx(-0.5 if k == "acv" else -1.0, abs=0.0001)


def test_fine_step_and_limits():
    (item,) = receive(source("lsv", ei=0.123, ef=0.133, si=0.001))
    np.testing.assert_allclose(np.diff(item[1][1]), 1e-6, atol=1e-14)
    for k, fields in [
        ("cv", dict(cl=1000000)),
        ("lsv", dict(si=0.001, ef=3)),
        ("dpv", dict(ei=0.2, ef=0.21, si=10)),
        ("ca", {}),
    ]:
        with pytest.raises(ValueError):
            source(k, **fields)
