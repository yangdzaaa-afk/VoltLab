from struct import pack, unpack_from

import pytest

from voltlab.acquisition import dummy
from voltlab.acquisition.checks import stripping as ps


def plan(d=0.1, q=0.0, us=50000):
    return ps.psa(-0.1, 0.1, 0.005, d, q, us)


C = dict(channel=1, span=2.5, zero=0.003, gain=0.998, hold_gain=1.02564)
M = dict(channel=1, span=10, zero=0.007, gain=0.993)


def test_native_origin_and_channel():
    p = plan()
    w = unpack_from("<37H", p.request(C), 4)
    assert w[5:8] == (27768, 27768, 5)
    assert w[24:31] == (2, 1, 0, 0, 0, 5, 5)
    assert w[32:36] == (62976, 17364, 52416, 7464)
    assert p.monitor_range == 4 and p.amp == 10
    rev = ps.psa(0.1, -0.1, 0.005, 0.1, 0.0, 50000)
    assert rev.drive == 37768 and unpack_from("<37H", rev.request(C), 4)[25] == 0
    with pytest.raises(ValueError):
        p.request(M)
    assert not isinstance(p, dummy.Internal)
    with pytest.raises(ValueError):
        dummy.resolve(dict(method="PSA"))


def test_separate_deposition_observations():
    p = plan()
    captured = pack("<I", 32768 * 9999)
    readings = [(t, captured) for t in (39, 65, 91)]
    seen = p.monitor(readings, M)
    assert [x.current for x in seen] == [-7.049345640552929e-7] * 3
    assert [x.native_charge for x in seen] == [0.0, -2.7492447429722233e-8, -4.582074808467951e-8]
    assert p.monitor([], M) == ()
    for bad in ([(99, b"")], [(101, captured)], [(1, captured), (1, captured)], [(50, b"\xff" * 4)]):
        with pytest.raises(ValueError):
            p.monitor(bad, M)
    with pytest.raises(ValueError):
        p.monitor(readings, C)
    with pytest.raises(ValueError):
        plan(0).monitor(readings, M)
    with pytest.raises(ValueError):
        plan(0).setup(C, 1)


def test_no_phantom_monitor_reads():
    for d, count in [(0, 0), (0.01, 0), (0.1, 3)]:
        for q in (0, 0.1):
            p = plan(d, q)
            seq = p.setup(C, count)
            slots = [int.from_bytes(t[:2], "little") for t, w in seq]
            assert slots.count(7) == count and slots.count(91) == (2 if d else 0)
            assert slots.count(5) == bool(q)
            assert slots.count(84) == (2 if d else 0)
            assert not {2, 12}.intersection(slots)
            assert slots[-4:] == [48, 93, 92, 40]


@pytest.mark.parametrize(
    "us,mode,div",
    [
        (100, 1, 1),
        (250, 1, 1),
        (333, 1, 1),
        (334, 3, 17),
        (500, 3, 100),
        (811, 4, 205),
        (50000, 4, 24800),
        (50000000, 4, 65535),
    ],
)
def test_stripping_series_stops_only_at_tag(us, mode, div):
    p = plan(us=us)
    assert p.timing.mode == mode
    body = (32768 * div).to_bytes(max(mode, 2), "little")
    raw = (b"\x01\x63" if mode == 1 else b"\x01") + body
    data = raw * 15
    assert not p.decode(data, C).complete
    r = p.decode(data + b"\x63", C, capacity=8)
    assert r.complete and len(r.points) == 15 and r.voltage.factor == 2 and r.voltage.pending == 1
    assert r.points[0].time == pytest.approx(us / 1e6)
    assert r.points[0].value == pytest.approx(0.003 / 0.998 / 10)
    assert not r.current.points
    for bad in [data[:-1], b"\x63" + raw, b"\x02" + raw[1:]]:
        with pytest.raises(ValueError):
            p.decode(bad, C)


def test_threshold_and_wide_dac():
    assert ps.psa(-0.1, 0.1, 1.0e-8, 1, 0, 1000).drive == 32768
    assert ps.psa(-0.1, 0.1, 1.1e-8, 1, 0, 1000).drive == 32658
    assert ps.psa(-0.1, 0.1, 1, 1, 0, 1000).monitor_range == 2
    assert ps.wide_dac(-0.1, C) == 32448
    p = ps.psa(-5, 0.2, 0.1, 0.1, 0, 1000)
    assert [int.from_bytes(x[4:], "little") for x, _ in p.setup(C, 2)[9:11]] == [32768, 16794]


@pytest.mark.parametrize(
    "args",
    [
        (1, 1, 0, 0, 0, 1000),
        (-11, 0, 1, 1, 0, 1000),
        (0, 1, -0.1, 1, 0, 1000),
        (0, 1, 400, 1, 0, 1000),
        (0, 1, 0.1, 1, -1, 1000),
        (0, 1, 0.1, -1, 0, 1000),
        (0, 1, 0.1, 1, 0, 99),
    ],
)
def test_reject_invalid_settings(args):
    with pytest.raises(ValueError):
        ps.psa(*args)


def test_monitor_prefixes_and_two_distinct_charge_definitions():
    p = plan(d=1)
    stream = ps.DepositionMonitor(p, M)
    rows = [(e, pack("<I", n * 9999)) for e, n in ((40, 33000), (100, 33500), (215, 33400), (630, 32800))]
    expected = p.monitor(rows, M)
    integral = 0.0
    for j, (elapsed, data) in enumerate(rows):
        obs = stream.append(elapsed, data)
        assert obs == expected[j]
        if j:
            old = expected[j - 1]
            integral += (old.current + obs.current) / 2 * (elapsed - old.elapsed_ms) / 1000
        assert stream.integral == pytest.approx(integral, abs=1e-16)
    assert abs(integral - expected[-1].native_charge) > 1e-9
    for elapsed, data in [(630, bytes(4)), (640, bytes(3)), (1001, bytes(4))]:
        with pytest.raises(ValueError):
            stream.append(elapsed, data)
        assert stream.count == 4 and stream.prior == 630
        assert stream.integral == pytest.approx(integral, abs=1e-16)
