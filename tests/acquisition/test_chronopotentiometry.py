from struct import pack, unpack_from

import pytest

from voltlab.acquisition import dummy
from voltlab.acquisition.checks import chronopotentiometry as cp


def plan(**kw):
    return cp.cp(1, -0.2, 0.25, 0.4, 3, 50000, shared=False, **kw)


CAL = dict(span=10, channel=1, zero=0.0, gain=1.0, hold_gain=1.02564)


def sample(tag, k=4096):
    return pack("<BI", tag, (32768 + k) * 24800)


def test_time_polarity_and_fields():
    p = plan(low_hold=0.1, high_hold=0.2)
    assert (p.voltage_count, p.current_count) == (18, 8)
    assert p.timing.count == 26
    assert p.codes == (3, 4) and p.outputs == (42768, 12768)
    w = unpack_from("<37H", p.request(CAL), 4)
    assert w[:2] == (35962, 29573) and w[5:8] == (42768, 12768, 4)
    assert w[13:23] == (2, 4, 1, 0, 5, 8, 4, 1, 24800, 0)
    assert w[24:26] == (3, 0) and w[29:31] == (3, 4)
    p2 = plan(first="a", timed=False, low_hold=0.1, high_hold=0.2)
    assert (p2.voltage_count, p2.current_count) == (21, 10)
    w2 = unpack_from("<37H", p2.request(CAL), 4)
    assert (w2[20], w2[25]) == (0, 1)
    with pytest.raises(ValueError):
        p.request(dict(CAL, hold_gain=0))
    with pytest.raises(ValueError):
        p.request(dict(CAL, span=2.5))
    assert not isinstance(p, dummy.Internal)
    with pytest.raises(ValueError):
        dummy.resolve(dict(method="CP"))


def test_shared_range_and_signed_current():
    p = cp.cp(1, -0.2, 0.25, 0.4, 3, 50000)
    assert p.codes == (3, 3) and p.outputs == (42768, 30768)
    assert p.initial == 4
    zero = cp.cp(0, 0, 1, 1, 1, 50000)
    assert zero.outputs == (32768, 32768)
    for us, clock in [(100, 32), (129, 32), (130, 64), (257, 64), (258, 128), (333, 128)]:
        fast = cp.cp(1, -0.2, 0.25, 0.4, 3, us, shared=False)
        assert fast.codes == p.codes and fast.timing.low == clock
        c = dict(CAL, span=2.5)
        assert fast.channel(c).divider == 1
        r = fast.decode(bytes.fromhex("00 63 00 80 63"), c)
        assert r.complete and len(r.points) == 1 and r.points[0].extra == b"\x63"


@pytest.mark.parametrize("sign", ["anodic", "cathodic"])
def test_tags_use_reversed_range_indices_and_separate_clocks(sign):
    p = plan(low_hold=0.1, high_hold=0.1, positive=sign)
    raw = b"".join(sample(k) for k in (0, 0, 2, 2, 1, 1, 3, 3))
    r = p.decode(raw + b"\x63", CAL)
    assert len(r.points) == 8 and r.complete
    assert [pt.time for pt in r.points] == pytest.approx([0.05, 0.1, 0.05, 0.1, 0.15, 0.2, 0.15, 0.2])
    assert r.points[-1].elapsed == pytest.approx(0.4)
    assert [x for x, y in r.voltage.points] == pytest.approx([0.05, 0.1, 0.15, 0.2])
    assert [y for x, y in r.voltage.points] == [-1.25] * 4
    s = 1 if sign == "anodic" else -1
    assert [y for x, y in r.current.points] == pytest.approx([s * 0.000125] * 2 + [s * 0.00125] * 2)
    assert not p.decode(raw, CAL).complete
    assert not p.decode(b"", CAL).complete
    assert not p.decode(b"\x63", CAL).points


def test_storage_rollover_leaves_every_original_point():
    p = plan(low_hold=0.1, high_hold=0.1)
    data = (sample(0) * 3 + sample(2) * 2 + sample(1) * 3 + sample(3) * 2) * 6 + b"\x63"
    r = p.decode(data, CAL, capacity=16)
    assert len(r.points) == 60
    assert (r.voltage.factor, r.voltage.pending) == (8, 4)
    assert (r.current.factor, r.current.pending) == (4, 0)
    assert [t for t, v in r.voltage.points] == pytest.approx([0.4, 0.8, 1.2, 1.6])
    assert [t for t, v in r.current.points] == pytest.approx([0.2, 0.4, 0.6, 0.8, 1, 1.2])
    assert all(value == -1.25 for x, value in r.voltage.points)
    dual = (sample(0, 2048) + sample(0, 4096)) * 4
    assert p.decode(dual, CAL, capacity=16).voltage.points[0][1] == -0.9375


def test_interval_doubling_across_all_four_stages():
    for pos in range(4):
        s = [0.2, 0.2, 0, 0]
        s[pos] = 3600
        p = cp.cp(1, -1, *s[:2], 2, 1000, low_hold=s[2], high_hold=s[3])
        assert p.timing.interval == pytest.approx(0.064)
        # The resulting single-precision interval is 0.06400000303983688.
        assert p.counts[pos] == 56249
        assert all(c <= 65535 for c in p.counts)


@pytest.mark.parametrize("data", [b"\x63\x00", b"\x01", sample(97), bytes.fromhex("01 ff ff ff ff")])
def test_reject_corrupted_traffic(data):
    with pytest.raises(ValueError):
        plan(low_hold=0.1).decode(data, CAL)


def test_hold_status_without_a_hold_stops():
    with pytest.raises(ValueError):
        plan().decode(sample(2), dict(CAL, span=2.5))


@pytest.mark.parametrize(
    "args",
    [
        (1, -1, 1, 1, 65536, 1000),
        (1, -1, 1, 1, 0, 1000),
        (1, -1, 0.004, 1, 1, 1000),
        (1, 401, 1, 1, 2, 50000),
        (1, -1, 1, 1, 1, 9),
    ],
)
def test_bounds(args):
    with pytest.raises(ValueError):
        cp.cp(*args)


@pytest.mark.parametrize("us", [100, 334, 510, 10000, 50000])
def test_every_split_keeps_order_and_embedded_terminators(us):
    p = cp.cp(1, -0.2, 0.25, 0.25, 2, us, low_hold=0.12, high_hold=0.1)
    voltage = p.channel(CAL)
    current = p.channel(CAL, True)
    # 0x63 inside an ADC word or the extra fast-mode byte is payload.
    body = ((32768 * voltage.divider & ~255) | 0x63).to_bytes(max(2, voltage.mode), "little")
    if voltage.mode == 1:
        body = b"\x63" + body
    data = b"".join(bytes([tag]) + body for tag in (0, 1, 2, 3, 0, 2, 1)) + b"\x63"
    whole = p.decode(data, CAL)
    for stop in range(len(data) + 1):
        reader = cp.TaggedReader(voltage, current)
        points = reader.feed(data[:stop])
        points.extend(reader.feed(data[stop:]))
        reader.finish()
        assert tuple(points) == whole.points
        assert reader.complete and reader.counts == [4, 3] and reader.offset == len(data)
        assert not reader.pending


def test_bad_status_keeps_only_the_preceding_complete_prefix():
    p = plan(low_hold=0.1)
    for suffix in (b"\x00\x41", b"\xff", b"\x63\x00", b"\x02\xff\xff\xff\xff", b""):
        reader = cp.TaggedReader(p.channel(CAL), p.channel(CAL, True))
        got = reader.feed(sample(0) + sample(2) + suffix)
        assert len(got) == 2
        with pytest.raises(ValueError):
            reader.finish()
        if reader.error:
            assert not reader.feed(sample(0))


@pytest.mark.parametrize(
    "us,shift", [(10, 2), (17, 2), (18, 3), (33, 3), (34, 4), (65, 4), (66, 5), (99, 5)]
)
def test_native_fast_clock_subtracts_one_tick_before_accumulation(us, shift):
    p = cp.cp(1, -1, 0.005, 0.005, 1, us)
    assert (p.timing.mode, p.timing.high, p.timing.low) == (1, shift, 1 << shift)
