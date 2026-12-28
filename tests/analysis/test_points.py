"""Geometry and non-destructive point editing in acquisition order."""

import numpy as np
import pytest

from voltlab.analysis.points import keep_slice, moved, nearest
from voltlab.analysis.processing import derive


@pytest.mark.parametrize(
    "x, target, index",
    [
        ([0, 2, 4], 1, 0),
        ([4, 2, 0], 1, 1),
        ([5, 1, 0, 1], 1, 1),
        ([3, 3, 5], 4, 0),
        ([0, 1, 2], 5, 2),
        ([1.000000001, 1.000000002], 1.000000002, 1),
    ],
)
def test_nearest_preserves_acquisition_order(x, target, index):
    assert nearest(x, target) == index


def test_bounded_integer_pixel_change():
    assert moved(0.419, -1, 1, 100, 0) == 0.419
    assert moved(0.419, -1, 1, 100, -5) == 0.5
    assert moved(0.419, -1, 1, 100, 5, upward=False) == 0.5
    assert moved(-0.3, -1, 1, 101, 1_000) == -1
    assert moved(-0.3, -1, 1, 101, 1_000, upward=False) == 1
    with pytest.raises(ValueError):
        moved(0.0, 1, 1, 100, 9)
    for height in (0, -1, 2.5, True):
        with pytest.raises(ValueError):
            moved(0.0, 0, 1, height, 2)
    with pytest.raises(ValueError):
        nearest([], 2.0)
    with pytest.raises(ValueError):
        nearest([1, 2], float("nan"))


@pytest.mark.parametrize("n", [4, 5, 10, 11, 1200])
def test_strict_half_count_is_a_choice(n):
    limit = n // 2
    assert keep_slice(n, 1, limit - 2, True) == slice(1, n - limit + 2)
    with pytest.raises(ValueError, match="CHI"):
        keep_slice(n, 1, limit - 1, True)
    assert keep_slice(n, 1, n - 3) == slice(1, 3)
    with pytest.raises(ValueError):
        keep_slice(n, 1, n - 2)
    with pytest.raises(ValueError):
        keep_slice(n, -1, 0)


def test_change_bound_to_input_does_not_affect_legacy_recipes():
    x = np.arange(6, dtype=float)
    y = x / 4
    items = [("trace", ("t", x, y, None))]
    p = dict(op="replace", kind="t", trace="trace", x=1.0, index="2", before=0.25, value="0")
    expected = y.copy()
    expected[1] = 0.0
    for change in (p, dict(op="replace", index="2", value="0")):
        edited = derive(items, dict(recipe=[change]))
        np.testing.assert_array_equal(edited[0][1][2], expected)
        np.testing.assert_array_equal(y, x / 4)
    for patch in (dict(x=2), dict(kind="E"), dict(before=0.2499999999), dict(trace="other")):
        with pytest.raises(ValueError, match="不一致"):
            derive(items, dict(recipe=[dict(p, **patch)]))
    with pytest.raises(ValueError, match="不一致"):
        derive(items, dict(recipe=[dict(op="multiply", value=2), p]))
    with pytest.raises(ValueError, match="一条"):
        derive(items * 2, dict(recipe=[p]))


def test_impedance_cuts_all_columns_in_lockstep():
    x = np.arange(8, dtype=float)
    items = [("Z", ("Z", x, x + 1, 100 - x))]
    change = dict(op="snip", start=3, end=3)
    trimmed = derive(items, dict(recipe=[change]))
    for a, b in zip(items[0][1][1:], trimmed[0][1][1:], strict=True):
        np.testing.assert_array_equal(a[3:-3], b)
    with pytest.raises(ValueError, match="按 CHI"):
        derive(items, dict(recipe=[dict(change, rule="chi")]))
    with pytest.raises(ValueError, match="复阻抗"):
        derive(items, dict(recipe=[dict(op="replace", index=2, value=1.3)]))
