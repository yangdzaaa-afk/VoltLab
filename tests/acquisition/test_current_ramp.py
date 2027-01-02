"""Realistic synthetic streams only. No device access."""

from struct import pack, unpack_from

import pytest

from voltlab.acquisition import dummy
from voltlab.acquisition.checks import current_ramp as cr

CAL = dict(span=2.5, channel=1, zero=0.0, gain=1.0)


def test_measured_words_and_route():
    p = cr.ramp(-1, 1, 2, 50000)
    w = unpack_from("<39H", p.request(dict(CAL, zero=0.003, gain=0.998)))
    assert w[:7] == (68, 37, 22768, 32768, 0, 2, 1000)
    assert w[34:38] == (62976, 17364, 52416, 7464)
    assert w[26:28] == (2, 1)
    assert p.count == 20 and p.timing.low == 24800 and p.code == 3
    rev = cr.ramp(-1, 1, 2, 50000, anodic=False)
    assert rev.initial == 42768 and divmod(rev.increment, 65536) == (64535, 65533)
    assert not isinstance(p, dummy.Internal)
    with pytest.raises(ValueError):
        dummy.resolve(dict(method="CPCR"))
    for field in (dict(span=10), dict(channel=2)):
        with pytest.raises(ValueError):
            p.request({**CAL, **field})


@pytest.mark.parametrize(
    "us,mode,divider",
    [
        (10, 1, 1),
        (99, 1, 1),
        (100, 1, 1),
        (208, 1, 1),
        (209, 2, 1),
        (333, 2, 1),
        (334, 3, 17),
        (350, 3, 24),
        (810, 3, 255),
        (811, 4, 205),
        (1000, 4, 300),
        (50000, 4, 24800),
        (200000, 4, 65535),
        (32000000, 4, 65535),
    ],
)
def test_four_clocks(us, mode, divider):
    t = cr.schedule(-0.01, 0.01, 1000 / us, us)
    assert (t.mode, t.low, t.count) == (mode, divider, 20)


def test_long_and_fractional():
    t = cr.schedule(-1, 0, 0.001, 1000)
    assert t.count == 62500 and t.interval == pytest.approx(0.016)
    assert cr.schedule(-1, 0, 1.95, 50000).count == 10
    with pytest.raises(ValueError, match="10"):
        cr.schedule(-1, 0, 2.1, 50000)


@pytest.mark.parametrize(
    "v,span,amp",
    [
        (0.095, 10, 100),
        (0.096, 2.5, 10),
        (0.22, 2.5, 10),
        (0.221, 10, 10),
        (0.95, 10, 10),
        (0.951, 2.5, 1),
        (2.19, 2.5, 1),
        (2.2, 10, 1),
    ],
)
def test_amplifier(v, span, amp):
    assert cr.input_range(-v, 0) == cr.input_range(0, v) == (span, amp)


@pytest.mark.parametrize("us", [100, 250, 400, 1000, 50000])
def test_termination_differs_from_truncation(us):
    p = cr.ramp(-0.01, 0.01, 1000 / us, us, low=-1.25, high=1.25)
    size = max(2, p.timing.mode)

    def row(code):
        return (code * p.timing.low).to_bytes(size, "little")

    good = row(16384) + row(49152)
    high = row(16383)
    low = row(49153)
    result = p.decode(good * 10, CAL)
    assert len(result.points) == 19 and result.state == "complete"
    assert (result.trigger.stop, result.trigger.index, result.trigger.potential) == ("end", 20, -1.25)
    assert p.decode((good * 10)[:-size], CAL).state == "partial"
    assert p.decode((good * 10)[:-size] + high, CAL).trigger.stop == "end"
    for data, why in ((high, "high"), (low, "low")):
        for prefix in (b"", good * 3):
            r = p.decode(prefix + data, CAL)
            assert r.trigger.stop == why and r.state == "limit" and len(r.points) == len(prefix) // size
        for bad in (data + good, good * 11, good[:-1]):
            with pytest.raises(ValueError):
                p.decode(bad, CAL)
    if size == 4:
        with pytest.raises(ValueError):
            p.decode(pack("<I", 65535 * p.timing.low + 1), CAL)


@pytest.mark.parametrize("extra", [dict(low=1), dict(high=float("nan")), dict(anodic=0), dict(low=-11)])
def test_invalid_limits(extra):
    with pytest.raises(ValueError):
        cr.ramp(-1, 1, 2, 50000, **extra)


@pytest.mark.parametrize(
    "args",
    [
        (0, 0, 1, 1000),
        (1, 1.0000001, 1, 1000),
        (0, 1, 0, 1000),
        (10, 11, float("inf"), 1000),
        (0, 1, 101, 100),
        (0, 1, 1, 0),
        (0, 1, 1, 9),
        (0, 1, 1, 1000.0),
        (-400, 400, 100, 1000),
    ],
)
def test_invalid_plan(args):
    with pytest.raises(ValueError):
        cr.ramp(*args)


def test_host_interval_can_double_beyond_input_limit_with_valid_prescaler():
    t = cr.schedule(-1, 1, 2 / (512 * 38000), 1_000_000)
    assert t.interval == 512 and t.prescale == 3 and t.count == 38000
    with pytest.raises(ValueError, match="16 位"):
        cr.schedule(-2, 2, 1e-7, 1_000_000)
