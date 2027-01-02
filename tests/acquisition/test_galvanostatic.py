"""Chronopotentiometric current steps never select the bench output route."""

from struct import pack, unpack

import pytest

from voltlab.acquisition import dummy
from voltlab.acquisition.checks import galvanostatic as g

COEFF = dict(zero=0.0, gain=1.0)


def test_shared_and_switched_ranges():
    rows = [(0.005, 150), (-0.5, 100), (0.0, 50)]
    shared = g.istep(rows, 50, 2)
    separate = g.istep(rows, 50, 2, shared=False)
    rows[0] = (0.05, 200)
    assert shared.count == separate.count == 12
    header, length, *w = unpack("<154H", shared.request)
    assert (header, length) == (88, 152)
    assert w[48:51] == [3, 3, 3] and w[84:87] == [32718, 37768, 32768]
    assert w[72:75] == [3, 2, 1] and w[96:99] == [1, 1, 1]
    assert w[122] == 3 and w[124:127] == [601, 2, 77] and w[130] == 12 and w[139] == 2
    assert [(s.code, s.output) for s in separate.steps] == [(5, 27768), (3, 37768), (9, 32768)]
    assert [r for r, _ in shared.finish][:3] == [
        bytes.fromhex(s) for s in ("01000000", "29000000", "01000000")
    ]
    assert not isinstance(shared, dummy.Internal)
    with pytest.raises(ValueError):
        dummy.resolve(dict(method="ISTEP", rows=rows, cycles=2, sample_ms=50))


def test_skipped_step_can_affect_range_and_threshold():
    for v in (20.0, -20.0, 20.01, -20.01):
        p = g.istep([(0.001, 10), (v, 0), (0.002, 10)], 10, 1)
        assert p.steps[1].count == 0 and p.steps[0].code == p.steps[2].code == 2
        assert int.from_bytes(p.setup[6][0][4:], "little") == int(abs(v) > 20.0)
        assert [step.number for _, step in p.schedule()] == [1, 3]


def test_polarity_and_zero():
    p = g.istep([(0.1, 100), (-0.1, 100)], 50, 2, anodic=False)
    assert [s.output for s in p.steps] == [42768, 22768]
    assert g.istep([(0.0, 100)], 50, 2, shared=False).steps[0].output == 32768
    with pytest.raises(ValueError, match="零除"):
        g.istep([(0.0, 100)], 50, 2)
    with pytest.raises(ValueError, match="输出字"):
        g.istep([(324.9, 100)], 50, 1)
    assert g.range_setting(0.1) == (1, pytest.approx(1.01))


@pytest.mark.parametrize("where", [0, 1, 3, 7])
@pytest.mark.parametrize("side", [-1, 1])
def test_limits_keep_diagnostic_separate(side, where):
    p = g.istep([(0.005, 100), (-0.005, 100)], 50, 2, low=-1.25, high=1.25)

    def raw(n):
        return pack("<I", (32768 + n) * 24800)

    normal = raw(4096 * side)
    stop = raw(4097 * side)
    r = p.decode(normal * where + stop, COEFF)
    assert r.state == "limit" and len(r.points) == where and r.trigger.index == where + 1
    assert r.trigger.stop == ("high" if side < 0 else "low")
    assert (r.trigger.cycle, r.trigger.segment) == (where // 4 + 1, where % 4 // 2 + 1)
    assert r.trigger.raw == int.from_bytes(stop, "little")
    assert r.trigger.time == pytest.approx((where + 1) * 0.05)
    assert p.decode(normal * where, COEFF).state == "partial"
    assert p.decode(normal * 8, COEFF).state == "complete"
    with pytest.raises(ValueError):
        p.decode(stop + normal, COEFF)


def test_corrupted_data():
    p = g.istep([(0.005, 100)], 50, 1)
    for data in (b"\x01", b"\x00" * 12, b"\xff" * 4):
        with pytest.raises(ValueError):
            p.decode(data, COEFF)


@pytest.mark.parametrize(
    "rows,ms,cycles",
    [
        ([], 50, 1),
        ([(1, 0)], 50, 1),
        ([(1, 100)] * 13, 50, 1),
        ([(1, 90)], 50, 1),
        ([(1, 500)], 1, 1),
        ([(1, 1)], 10, 0),
        ([(float("nan"), 50)], 50, 2),
        ([(1, 100)], 50, True),
        ([(500.0, 100)], 100, 1),
        ([(1, 100000)], 10, 1),
        ([(1, -1)], 50, 1),
    ],
)
def test_reject_settings(rows, ms, cycles):
    with pytest.raises(ValueError):
        g.istep(rows, ms, cycles)


@pytest.mark.parametrize(
    "us,width,div",
    [(10, 2, 1), (100, 2, 1), (333, 2, 1), (334, 3, 17), (810, 3, 255), (811, 4, 205), (1000, 4, 300)],
)
def test_fast_trace_preserves_violations(us, width, div):
    p = g.sequence([(0.01, 8)], us, 1)
    c = p.channel(COEFF)
    assert (c.size, c.divider) == (width, div)
    normal = (32768 * div).to_bytes(width, "little")
    trip = (40960 * div).to_bytes(width, "little")
    r = p.decode(normal + trip, COEFF)
    if width == 2:
        assert r.state == "partial" and r.trigger is None and len(r.points) == 2
        assert r.violations == (r.points[-1],) and r.violations[0].stop == "low"
        data = p.decode(normal + trip + normal * (p.count - 2), COEFF)
        assert data.state == "complete" and data.violations == r.violations
    else:
        assert r.state == "limit" and len(r.points) == 1 and r.trigger.stop == "low"


def test_interval_adjustment_and_skipped_rows():
    # Keep the original reduced-window regression for old schedules.
    from functools import partial

    replay = partial(g.sequence, legacy=True)
    # 40 s / single(.01) is slightly greater than 4000.
    assert replay([(1, 40000)], 10000, 1).count == 2000
    raw = replay([(1, 39999)], 10000, 1)
    assert raw.count == 3999
    assert replay([(1, 5999)], 100, 1).count == 59990
    assert replay([(1, 6000)], 100, 1).count == 30000
    p = g.sequence([(0.005, 5), (-10, 0.5), (-0.1, 7)], 10, 1)
    assert [r.count for r in p.steps] == [500, 0, 700]
    assert p.steps[0].code == 2
    p = replay([(1, 10000000), (0.2, 1)], 1000, 1)
    assert p.count == 2441 and p.steps[1].count == 0
    assert p.timing.interval == pytest.approx(4.096)
    with pytest.raises(ValueError):
        g.sequence([(1, 0.8)], 10, 1)
    with pytest.raises(ValueError):
        g.sequence([(1, 10000000)], 1000, 10000)


@pytest.mark.parametrize(
    "us,cycles,count", [(10, 5, 250000), (10, 6, 150000), (1000000, 5, 250000), (1000000, 6, 150000)]
)
def test_constructor_windows_and_double_word_count(us, cycles, count):
    p = g.sequence([(1, us * 50)], us, cycles)
    assert p.count == count
    assert int.from_bytes(p.request[4 + 130 * 2 : 4 + 132 * 2], "little") == count
    assert p.steps[0].count == count // cycles


def test_step_length_uses_one_word_even_inside_host_window():
    p = g.sequence([(1, 100_000_000)], 1_000_000, 1)
    assert (p.count, p.timing.interval) == (50_000, 2.0)
    assert g.sequence([(1, 65_535_000)], 1_000_000, 1).count == 65_535
    with pytest.raises(ValueError):
        g.sequence([(1, 100_000_001)], 1_000_000, 1)


def test_adjusted_clock_uses_final_prescaler_capacity():
    rows = [(0.5, 98_304_000), (-0.3, 98_304_000)] * 6
    p = g.sequence(rows, 1_000_000, 100)
    assert p.timing.interval == 512 and p.timing.prescale == 3
    assert p.count == 230400 and all(s.count == 192 for s in p.steps)
    with pytest.raises(ValueError, match="16 位"):
        g.sequence(rows, 1_000_000, 120)
