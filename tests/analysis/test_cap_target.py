"""Geometric target suggestions must preserve the selected scientific coordinate system."""

from copy import deepcopy

import numpy as np
import pytest

from voltlab.analysis.capacitance import branch_windows, candidate
from voltlab.data import TraceName
from voltlab.desktop.app import Api
from voltlab.workflow.pipeline import prepare


def curves(offsets=(0.8, 0.8, 0.8), starts=(-0.2, -0.1, 0.0), ends=(0.4, 0.3, 0.5)):
    items = []
    for i, (rate, ref, lo, hi) in enumerate(zip((20, 50, 100), offsets, starts, ends, strict=True)):
        n = TraceName(f"sample_{i}.csv")
        n.technique, n.scan = "CV", rate
        if ref is not None:
            n.metadata = dict(测量条件=dict(basis="raw", ref=dict(kind="total", offset=ref), area=0.5))
        x = np.r_[np.linspace(lo, hi, 11), np.linspace(hi, lo, 11)]
        y = np.r_[np.ones(11), -np.ones(11)] * rate * 1e-6
        items.append((n, ("E", x, y, None)))
    return items


def request(api, items, options):
    api._add(items)
    return api._dispatch("capTarget", dict(ids=list(range(len(items))), o=options))


def test_geometric_midpoint_does_not_depend_on_current_or_fit():
    data = curves()
    options = dict(mode="cap", conditionMode="recorded", basis="original", target="")
    original = deepcopy(options)
    d = request(Api(), data, options)
    assert options == original
    assert d["axis"] == "Potential (V vs. RHE)"
    assert d["count"] == 3
    assert [d["low"], d["high"], d["target"]] == pytest.approx([0.8, 1.1, 0.95])
    # Exact recommendation can be used directly by the real cap pipeline.
    labels, rows, notes = prepare(data, dict(options, target=d["target"]))
    assert "Cdl 1 mF" in notes[0]
    assert labels[1] == "Δj / 2 (mA cm⁻²)"
    np.testing.assert_allclose(rows[0][1], [20, 50, 100])
    # Vary current profiles wildly while preserving traversal geometry.
    changed = [(n, (k, x, np.sin(y * 9e5), f)) for n, (k, x, y, f) in data]
    assert request(Api(), changed, options) == d


def test_explicit_original_common_reference_uses_native_potential():
    d = request(Api(), curves(), dict(mode="cap", conditionMode="confirmed", basis="original"))
    assert d["axis"] == "Potential (V, raw ref)"
    assert [d["low"], d["high"], d["target"]] == pytest.approx([0, 0.3, 0.15])


@pytest.mark.parametrize("offsets", [(None, 0.8, 0.8), (0.8, 0.7, 0.8)])
def test_unknown_or_different_reference_is_not_automatically_recommended(offsets):
    if offsets[0] is None:
        with pytest.raises(ValueError, match="参比"):
            request(Api(), curves(offsets), dict(mode="cap", conditionMode="recorded"))
    else:
        # Independently recorded offsets can bring each trace to one RHE basis.
        o = dict(mode="cap", conditionMode="recorded")
        d = request(Api(), curves(offsets), o)
        assert d["axis"] == "Potential (V vs. RHE)"
        assert [d["low"], d["high"], d["target"]] == pytest.approx([0.8, 1.0, 0.9])
        assert "Cdl 1 mF" in prepare(curves(offsets), dict(o, target=d["target"]))[2][0]
    # Explicit common confirmation can fill missing metadata, not overwrite a known conflicting source.
    o = dict(mode="cap", conditionMode="confirmed", basis="raw", ref=dict(kind="total", offset=0.8))
    if offsets[0] is None:
        assert request(Api(), curves(offsets), o)["target"] == pytest.approx(0.95)
    else:
        with pytest.raises(ValueError, match="参比"):
            request(Api(), curves(offsets), o)


def test_two_branches_overlap_and_plateaus():
    x = np.array([0.0, 0.0, 0.1, 0.3, 0.3, 0.2, 0.1, 0.0])
    assert branch_windows(x) == [(0.0, 0.3)]
    assert branch_windows(x[::-1]) == [(0.0, 0.3)]
    assert branch_windows(np.r_[x, x]) == []
    assert branch_windows(np.array([0, 1, 2])) == []
    assert candidate([x, x + 0.2])["target"] == pytest.approx(0.25)
    with pytest.raises(ValueError, match="共同"):
        candidate([x, x + 0.3])


def test_disjoint_scans_multicycle_or_partial_view_decline():
    o = dict(mode="cap", conditionMode="recorded")
    with pytest.raises(ValueError, match="共同"):
        request(Api(), curves(starts=(0.0, 0.5, 0.6), ends=(0.4, 0.9, 0.8)), o)
    data = [(n, (k, np.r_[x, x[1:]], np.r_[y, y[1:]], f)) for n, (k, x, y, f) in curves()]
    with pytest.raises(ValueError, match="单圈"):
        request(Api(), data, o)
    # Existing cycle selection logic is shared with the cap extraction.
    selected = request(Api(), data, dict(o, cycle="1"))
    assert selected["target"] == pytest.approx(0.95)
    with pytest.raises(ValueError, match="全程"):
        request(Api(), curves(), dict(o, limit=50))
    with pytest.raises(ValueError, match="iR"):
        request(Api(), curves(), dict(o, r="10"))


def test_different_recorded_area_never_recommends_joint_cap():
    items = curves()
    items[1][0].metadata["测量条件"]["area"] = 0.25
    with pytest.raises(ValueError, match="面积不同"):
        request(Api(), items, dict(mode="cap", conditionMode="recorded"))
    with pytest.raises(ValueError, match="面积不同"):
        request(
            Api(),
            items,
            dict(
                mode="cap",
                conditionMode="confirmed",
                basis="raw",
                ref=dict(kind="total", offset=0.8),
                area="",
            ),
        )
