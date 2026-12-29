import struct

import pytest

from voltlab.acquisition.checks.hydrodynamic import hmv
from voltlab.acquisition.decoders.adc import single


def test_two_hundred_word_table_and_native_timing():
    p = hmv(0.015, 0.055, 0.005, 1600, 100, 2, 1)
    assert min(p.speeds) == 900 and max(p.speeds) == 2500
    assert p.speeds[49] == 2500 and p.speeds[149] == 900
    assert len(p.table) == 400 and p.table[:12].hex() == "48949994eb943d958f95e195"
    head, count, *w = struct.unpack("<39H", p.request)
    assert (head, count) == (51, 37)
    assert w[:5] == [32768, 32815, 60410, 63859, 15]
    assert w[9:11] == [44703, 1]
    assert w[15:19] == [8, 0, 1, 1]
    assert w[21] == 1244 and w[24:26] == [1, 1]
    assert p.divider == 124400 and len(p.setup) == 20
    assert [int.from_bytes(t[:2], "little") for t, _ in p.setup][17:] == [50, 6, 6]
    assert all(t[:2] != b"\x02\0" for t, _ in p.setup)


@pytest.mark.parametrize(
    "hz,ticks,reload", [(1, 2494, 23870), (2.5, 995, 48870), (4, 619, 55120), (5, 495, 57203)]
)
def test_modulation_ticks_and_descending_coordinates(hz, ticks, reload):
    p = hmv(0.04, 0.005, 0.01, 0, 0, hz, 5, decade=12)
    assert p.ticks == ticks and p.count == 3
    assert p.coordinate(p.count) == pytest.approx(0.01)
    assert p.divider == ticks * 500
    w = struct.unpack("<37H", p.request[4:])
    assert w[7:11] == (9, 1, reload, 1)
    assert w[25] == 0 and w[17] == 5
    assert p.channel().sensitivity == single(1e-12)


@pytest.mark.parametrize("direction,sign", [("anodic", 1), ("cathodic", -1)])
def test_signed_current_status_and_lossless_prefix(direction, sign):
    p = hmv(0, 0.0499998, 0.005, 1600, 100, 2, 1, positive=direction)
    assert p.count == 10 and p.coordinate(10) == single(0.0499998)

    def sample(v):
        return (p.divider * v).to_bytes(5, "little")

    raw = sample(32768 + 1024) + sample(32768 - 1024) + bytes([128])
    ((x, point),) = p.decode(raw)
    assert x == single(0.005) and point.overflow and point.auxiliary == (128,)
    assert point.values[0] == pytest.approx(sign * 3.125e-5)
    assert p.decode(b"") == ()
    for bad in [raw * 11, raw[:-1], sample(65536) + raw[5:]]:
        with pytest.raises(ValueError):
            p.decode(bad)


@pytest.mark.parametrize(
    "change",
    [
        dict(start=0.051),
        dict(end=float("nan")),
        dict(step=0.0001),
        dict(rpm=10001),
        dict(modulation=1601),
        dict(rpm=9000),
        dict(frequency=5.01),
        dict(cycles=True),
        dict(cycles=11),
        dict(positive="+"),
        dict(decade=13),
        dict(ratio=2),
    ],
)
def test_rejects_invalid_or_overspeed_programs(change):
    fields = dict(start=0.015, end=0.055, step=0.005, rpm=1600, modulation=100, frequency=2, cycles=1)
    with pytest.raises(ValueError):
        hmv(**{**fields, **change})
