import pytest

from voltlab.acquisition.checks import be_history as be
from voltlab.acquisition.decoders.adc import single


@pytest.mark.parametrize(
    ("t", "n"),
    [(0, 0), (0.0001, 0), (0.00011, 1), (0.1, 2), (0.4, 5), (0.8, 8), (1, 10), (3.5, 36), (100, 1001)],
)
def test_pre_electrolysis_stops_after_exceeding_float_time(t, n):
    assert be.pre_count(t) == n


@pytest.mark.parametrize("v", [True, float("inf"), float("nan"), -1, 0, 0.001, 100.01, "0.5"])
def test_clock_rejects_bad_intervals(v):
    with pytest.raises(ValueError):
        be.clock(v)


def test_electrolysis_storage_schedule():
    assert be.clock(0.035) == be.Clock(single(0.01), 3, 3, 10)
    assert be.clock(0.0599).spacing == single(6 * single(0.01))
    assert be.clock(0.1) == be.PRE == be.Clock(single(0.1), 1, 4, 47500)
    assert be.clock(0.135, automatic=False).width == 5
    assert be.clock(0.135).width == 4
    assert be.clock(0.2, automatic=False).divider == 99750
    assert be.clock(100).divider == 16777216


def test_current_can_be_averaged_but_charge_must_be_received_incrementally():
    s = be.Storage(be.clock(0.035))
    q = 0.0
    results = []
    for i in [100, 0, -80, 1, 2, 3]:
        p = s.feed(i)
        q = single(q + i * s.timing.interval)
        assert s.charge == q
        if p:
            results.append(p)
    assert results == s.display
    assert results[0].current == single(20 / 3)
    assert results[1].current == 2
    assert results[1].index == 6
    assert results[1].ratio == 30
    assert results[1].charge == q


def test_storage_drops_old_odd_positions_then_averages_new_readings():
    s = be.Storage(be.PRE, capacity=4)
    full = [s.feed(i) for i in range(1, 11)]
    assert [r.current for r in full] == list(range(1, 11))
    assert [r.current for r in s.display] == [4, 7.5]
    assert [r.index for r in s.display] == [4, 8]
    assert s.display[-1].charge == full[7].charge < s.charge
    assert s.spacing == single(0.4)
    assert s.ratio == 1000
    assert s.residual() == (5.75, 2)


def test_zero_in_first_group_has_no_finite_ratio():
    s = be.Storage(be.clock(0.02))
    for i in [2, -2, 0, 0, 7, 5]:
        s.feed(i)
    assert all(point.ratio is None for point in s.display)
    with pytest.raises(ValueError):
        s.feed(float("nan"))
    assert s.total == 6


def test_residual_uses_original_order_and_only_last_complete_groups():
    assert be.residual([1e8, -1e8, 1], 0.1) == (single(1 / 3), 3)
    assert be.residual([10] * 17 + [1e8, -1e8, 1], 0.1) == (7, 10)
    assert be.residual([1] * 1000 + [3] * 11, 0.1) == (3, 10)
    with pytest.raises(ValueError):
        be.residual([], 1)
    with pytest.raises(ValueError):
        be.pre_count(1, limit=9)
    with pytest.raises(ValueError):
        be.Storage(be.PRE, capacity=5)
