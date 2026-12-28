import io
import json

import numpy as np
import pytest
from openpyxl import load_workbook

from voltlab.analysis import baselines as base
from voltlab.analysis.processing import derive
from voltlab.desktop.app import Api
from voltlab.reporting.workbook import book
from voltlab.workflow.pipeline import prepare
from voltlab.formats.dataio import TraceName


def sweep():
    x = np.arange(-100, 101) * 0.002
    y = (1.5 + 0.1 * x + 0.3 * x * x + np.exp(-np.square(x / 0.014))) * 1.0e-5
    return x, y


def cycle():
    x, y = sweep()
    name = TraceName("Two sweeps")
    name.technique = "CV"
    return [(name, ("E", np.r_[x[:-1], x[::-1]], np.r_[y[:-1], -y[::-1]], None))]


@pytest.mark.parametrize("method", ["orthogonal", "grouped", "stable"])
@pytest.mark.parametrize("direction", [1, -1])
def test_quadratic_and_endpoint_policy(method, direction):
    x, y = sweep()
    x, y = x[::direction], y[::direction]
    fit = base.polynomial(x, y, [(-0.08, 0.08)], 2, method)
    assert fit.included[60] == (method != "stable")
    assert fit.included[140] == (method != "stable")
    assert not fit.included[61]
    assert abs(fit.difference[100] - 1.0e-5) < 3.0e-11
    expected = (1.5 + 0.1 * x + 0.3 * x * x) * 1.0e-5
    np.testing.assert_allclose(fit.values, expected, rtol=1.0e-6)
    base.require_stable(fit, x, y, 2, method)


def test_interleaved_selection_and_zero_weight():
    rng = np.random.default_rng(22)
    x = np.arange(-15, 16) * 0.01
    y = 1.0e-4 * (x * x * 0.3 + 0.2 * x + 1.5 + rng.normal(0, 0.005, len(x)))
    fit = base.polynomial(x, y, [(-0.05, 0.07)], 2, "grouped")
    np.testing.assert_array_equal(fit.anchors, [2, 8, 25])
    assert fit.included.sum() == 20
    y[1] = 0
    assert np.isfinite(base.polynomial(x, y, [(-0.05, 0.07)], 2, "grouped").values).all()


def test_ill_conditioned_fit_guards():
    x = np.linspace(0.50, 0.52, 110)
    y = 1.0e-5 * (1 + 0.06 * np.sin(np.arange(len(x))))
    fit = base.polynomial(x, y, [(x[22], x[57])], 4, "grouped")
    with pytest.raises(ValueError, match="不稳定"):
        base.require_stable(fit, x, y, 4, "grouped")
    with pytest.raises(ValueError, match="零"):
        base.polynomial(x, 0 * y, [(x[22], x[57])], 2, "grouped")
    with pytest.raises(ValueError, match="5 组"):
        base.polynomial(x, y, [(x[22], x[57])] * 6, 2, "orthogonal")


def test_long_relative_fit():
    x = np.linspace(-1.0, 1.0, 20001)
    y = 0.001 * (1 + 0.2 * x + 0.4 * x * x + 0.01 * np.cos(30 * x))
    fit = base.polynomial(x, y, [(-0.2, 0.2)], 2, "grouped")
    assert len(fit.anchors) == 3
    assert np.max(abs(fit.difference)) < 5.0e-5
    base.require_stable(fit, x, y, 2, "grouped")


@pytest.mark.parametrize("direction", [1, -1])
def test_drag_and_hold(direction):
    x = np.arange(7, dtype=float)[::direction]
    y = x + 10.0
    reference = base.drawn(x, y, [2.0, 3.0, 4.0, 7.0], "chi")
    backwards = base.drawn(x, y, [4.0, 7.0, 2.0, 3.0], "chi")
    local = base.drawn(x, y, [2.0, 3.0, 4.0, 7.0], "local")
    zero = base.drawn(x, y, [2.0, 3.0, 4.0, 3.0], "chi")
    np.testing.assert_array_equal(y - reference.difference, np.array([0, 0, 0, 2, 4, 4, 4])[::direction])
    np.testing.assert_array_equal(
        y - backwards.difference, np.array([-4, -4, -4, -2, 0, 0, 0])[::direction]
    )
    np.testing.assert_array_equal(y - local.difference, np.array([0, 0, 3, 5, 7, 0, 0])[::direction])
    np.testing.assert_array_equal(y - zero.difference, np.full_like(y, 3.0))


@pytest.mark.parametrize("method", ["orthogonal", "grouped", "stable"])
def test_rebase_and_untouched_segments(method):
    items = cycle()
    raw = items[0][1][2].copy()
    step = dict(op="baseline", algorithm=method, degree=2, ignore="0.52:0.68", segment=1, xShift=0.6)
    o = dict(shift=0.6, recipe=[step])
    first = derive(items, o)[0][1][2]
    later = derive(items, dict(o, shift=0.72))[0][1][2]
    np.testing.assert_array_equal(first, later)
    np.testing.assert_array_equal(first[200:], raw[200:])
    np.testing.assert_array_equal(items[0][1][2], raw)
    assert np.max(np.abs(first[:200] - raw[:200])) > 1.0e-5
    with pytest.raises(ValueError, match="仅保留基线"):
        derive(items, dict(o, recipe=[dict(step, output="baseline")]))


def test_preview_does_not_change_original_and_export_preserves_coordinates():
    api = Api()
    data = cycle()
    original = data[0][1][2].copy()
    api._add(data)
    p = dict(
        ids=[0],
        step=dict(op="baseline", algorithm="orthogonal", segment="1", degree=2),
        o=dict(basis="rhe"),
    )
    first = api._dispatch("baselinePreview", p)
    assert not first["ready"] and first["segments"] == 2 and first["gain"] == 1.0e6
    p["step"]["ignore"] = "-0.08:0.08"
    for style in ("compare", "difference", "baseline"):
        s = api._dispatch("baselinePreview", dict(p, view=style))
        assert s["ready"] and s["used"] == 121 and s["view"] == style
        assert s["shift"] == 0.0 and len(s["axes"]["box"]) == 4
        json.dumps(s, allow_nan=False)
    np.testing.assert_array_equal(data[0][1][2], original)
    opts = dict(basis="rhe", mode="raw", recipe=[dict(p["step"], xShift=0.0)])
    result = prepare(data, opts)
    excel = load_workbook(io.BytesIO(book(result, data, opts)), read_only=True)
    assert json.loads(excel["处理步骤"]["C2"].value)["xShift"] == 0.0
    assert "原始1" in excel.sheetnames
    excel.close()
