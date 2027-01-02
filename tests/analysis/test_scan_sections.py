"""Protect native single-precision spacing and the ownership of a CV vertex."""

import numpy as np
import pytest

from voltlab.analysis.measure import peak_sections
from voltlab.analysis.peaks.autopeak import detect
from voltlab.analysis.peaks.plots import segment
from voltlab.data import TraceName


def trace():
    name = TraceName("a")
    name.technique = "CV"
    return name


@pytest.mark.parametrize("sign", (-1, 1))
def test_single_precision_roundoff_and_nonuniform_data(sign):
    x = (sign * (0.6011113 + np.arange(401) * 0.001)).astype(np.float32).astype(float)
    assert not np.allclose(np.diff(x), sign * 0.001, rtol=2e-5, atol=1e-10)
    y = np.zeros_like(x)
    assert detect(x, y) == []
    for change in (1e-6, 0.0001, 0.001, 0.002):
        irregular = x.copy()
        irregular[100] = np.float32(irregular[100] + sign * change)
        with pytest.raises(ValueError, match="单向等间隔"):
            detect(irregular, y)
    missing = np.delete(x, 234)
    with pytest.raises(ValueError):
        detect(missing, y[:-1])
    x[25] = x[24]
    with pytest.raises(ValueError):
        detect(x, y)


@pytest.mark.parametrize("jitter", [-2e-8, 0.0, 2e-8, 0.0007, -0.0007])
def test_legacy_midpoint_grid_assigns_each_reading_once(jitter):
    x = np.r_[np.arange(30) * 0.002, np.arange(29, -1, -1) * 0.002 + jitter]
    n = trace()
    assert peak_sections(n, x) == [slice(0, 30), slice(30, 60)]
    y = np.arange(len(x))
    _, tail, num = segment(n, ("E", x, y, None), 2)
    np.testing.assert_array_equal(tail, y[30:])
    assert num == 2


@pytest.mark.parametrize("duplicate", [False, True])
def test_cycle_view_preserves_vertex_and_detector_ownership(duplicate):
    from voltlab.analysis.sections import cv_cycle

    x = np.arange(31) * 0.002
    pair = np.r_[x, x[::-1]] if duplicate else np.r_[x[:-1], x[:0:-1]]
    x = np.tile(pair, 2)
    first, parts = cv_cycle(trace(), x, "1")
    second, rest = cv_cycle(trace(), x, "2")
    assert first == slice(0, len(pair) + (0 if duplicate else 1))
    assert second == slice(len(pair), len(x))
    owned = [x[view][sl] for view, legs in [(first, parts), (second, rest)] for _, sl in legs]
    np.testing.assert_array_equal(np.concatenate(owned), x)
    assert [n for n, _ in parts + rest] == [1, 2, 3, 4]


def test_shared_vertex_and_labelled_partial_leg():
    x = np.r_[np.arange(31) * 0.002, np.arange(29, -1, -1) * 0.002]
    n = trace()
    assert peak_sections(n, x) == [slice(0, 30), slice(30, 61)]
    n.source = {"扫描段": np.r_[np.ones(30), np.full(31, 2)]}
    n.metadata = {"试读方案": {"tech": "cv"}}
    assert peak_sections(n, x) == [slice(0, 30), slice(30, 61)]
    assert peak_sections(n, x[:20]) == [slice(0, 20)]
    n.source = {"扫描段": np.r_[np.ones(30), 2]}
    assert peak_sections(n, x[:31]) == [slice(0, 30), slice(30, 31)]
    n.source["扫描段"][5] = 8
    assert peak_sections(n, x[:31]) == [slice(0, 31)]
