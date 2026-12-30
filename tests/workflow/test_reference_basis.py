"""Reference conversion is a presentation choice, not a change to acquired data."""

import numpy as np
import pytest

from voltlab.data import TraceName
from voltlab.workflow import sessions, worklist
from voltlab.workflow.pipeline import prepare


@pytest.mark.parametrize("kind,method", [("E", "LSV"), ("V", "CP"), ("ZE", "IMPE")])
def test_original_and_rhe_views_and_batch_roundtrip(tmp_path, kind, method):
    name = TraceName("unassigned-reference")
    name.technique = method
    e = np.array([-0.2, -0.1, 0.0])
    v = np.array([1.0, 2.0, 3.0])
    x, y = (v, e) if kind == "V" else (e, v)
    items = [(name, (kind, x, y, None))]
    opts = dict(mode="raw", basis="original", paper={"unit": "A"})
    axis = 1 if kind == "V" else 0
    col = axis + 1
    result = prepare(items, opts)
    assert "raw ref" in result[0][axis]
    np.testing.assert_allclose(result[1][0][col], e)
    converted = prepare(items, dict(opts, basis="raw", ref={"kind": "total", "offset": 0.8}))
    assert "RHE" in converted[0][axis]
    np.testing.assert_allclose(converted[1][0][col], e + 0.8)
    np.testing.assert_array_equal(x, v if kind == "V" else e)
    np.testing.assert_array_equal(y, e if kind == "V" else v)
    config = worklist.normalize(
        None,
        dict(id=0, sample="raw", basis="original"),
        items,
        worklist.new_group("g"),
        0,
        1,
        dict(ref={"kind": "total", "offset": 5}),
        prepare,
    )["settings"]
    assert config["basis"] == "original" and "ref" not in config
    saved = sessions.Session(items, config, 1, folder=tmp_path)
    saved.save_analysis()
    restored, settings, state = sessions.load(saved.path)
    assert state == "complete" and settings["basis"] == "original"
    assert "raw ref" in prepare(restored, settings)[0][axis]


def test_tafel_fit_invariant_for_common_reference_shift():
    name = TraceName("LSV")
    name.technique = "LSV"
    x = np.array([-0.06, -0.12, -0.18])
    y = -0.5 * np.array([0.001, 0.01, 0.1])
    items = [(name, ("E", x, y, None))]
    base = dict(mode="tafel", basis="original", area="0.5", low=-0.19, high=-0.05, eq=0)
    raw = prepare(items, base)
    rhe = prepare(
        items, dict(base, basis="raw", ref={"kind": "total", "offset": 0.2}, low=0.01, high=0.15, eq=0.2)
    )
    np.testing.assert_allclose(raw[1][0][1], [0, 1, 2])
    np.testing.assert_allclose(raw[1][0][2], [-60, -120, -180])
    np.testing.assert_allclose(rhe[1][0][2], raw[1][0][2])
    assert "-60 mV/dec" in raw[2][0] and "-60 mV/dec" in rhe[2][0]


def test_manual_preview_uses_actual_reference_label():
    name = TraceName("LSV")
    name.technique = "LSV"
    x = np.linspace(-0.2, 0.2, 41)
    items = [(name, ("E", x, x * 1e-5, None))]
    original = prepare(items, dict(mode="manual", basis="original"), preview=True)
    rhe = prepare(items, dict(mode="manual", basis="rhe"), preview=True)
    assert original[1].hand["axis"] == "V (raw ref)"
    assert rhe[1].hand["axis"] == "V vs. RHE"


def test_cdl_target_invariant_for_common_reference_shift():
    items = []
    x = np.array([-0.1, 0.1, 0.2, 0.1, -0.1])
    for rate in (20, 40, 60, 80, 100):
        name = TraceName(str(rate))
        name.technique = "CV"
        name.scan = rate
        current = 1e-3 * rate / 1000
        items.append((name, ("E", x, np.array([current, current, 0, -current, -current]), None)))
    opts = dict(mode="cap", basis="original", target=0.04, area="0.5", cs="40")
    raw = prepare(items, opts)
    rhe = prepare(items, dict(opts, basis="raw", ref={"kind": "total", "offset": 0.8}, target=0.84))
    np.testing.assert_allclose(raw[1][0][2], rhe[1][0][2])
    assert raw[2][0] == rhe[2][0]
    assert "Cdl 1 mF" in raw[2][0] and "ECSA 25 cm²" in raw[2][0]
