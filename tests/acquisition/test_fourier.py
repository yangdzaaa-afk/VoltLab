import struct

import pytest

from voltlab.acquisition.checks.fourier import filter_words, ftacv
from voltlab.acquisition.decoders.adc import single


def plan(**kwargs):
    spec = dict(start=0.015, end=0.055, amplitude=0.010, frequency=2, points=32, total=8192, segments=1)
    return ftacv(**{**spec, **kwargs})


def test_header_table_and_cache():
    p = plan()
    head, count, *w = struct.unpack("<39H", p.request)
    assert (head, count) == (21, 37)
    assert w[:5] == [32768, 32815, 60410, 1048, 0]
    assert w[9:12] == [57398, 1, 0]
    assert w[15:20] == [8192, 0, 512, 256, 1]
    assert w[21:26] == [256, 8, 0, 1, 1] and w[29:31] == [8, 4]
    assert [int.from_bytes(t[:2], "little") for t, _ in p.setup][17:] == [
        74,
        67,
        3,
        4,
        6,
        6,
        63,
        120,
        117,
    ]
    assert p.band == 4 and p.key == 200 and len(p.table) == 1224
    assert p.table[:12].hex() == "00805080a080f18041819181"
    assert struct.unpack("<5H", p.tables[0][0]) == (23, 3, 612, 0, 200)
    assert p.tables[1] == (struct.pack("<5H", 23, 3, 2, 65535, 200), b"\x00\x80" * 2)
    assert p.interval == 1 / 64 and p.potential(0) == single(0.015)
    assert p.potential(8191) == pytest.approx(0.055 - 0.04 / 8192)


def test_divider_reverse_range_and_midpoint():
    p = plan(start=0.3, end=-0.1, frequency=50, points=256, total=65536, segments=2, decade=12)
    w = struct.unpack("<37H", p.request[4:])
    assert w[15:20] == (0, 1, 512, 128, 0)
    assert w[24:26] == (2, 0) and w[29:31] == (1, 1)
    assert p.potential(32768) == pytest.approx(-0.1)
    assert p.potential(32767) == pytest.approx(p.potential(32769))
    assert p.potential(65535) == pytest.approx(0.3 - 0.4 / 32768)
    assert p.sensitivity == single(1e-12)
    for index in (-1, 65536):
        with pytest.raises(ValueError):
            p.potential(index)


@pytest.mark.parametrize(
    "hz,relay,bw", [(0.99, 8, 1), (1, 71, 2), (1.01, 71, 1), (10, 102, 2), (11, 102, 1)]
)
def test_range_and_filter_have_separate_boundaries(hz, relay, bw):
    assert filter_words(8, hz)[::2] == (relay, bw)


def test_observed_gaps_and_float_span_do_not_override_user_inputs():
    p = plan(start=0.5, end=0.51)
    assert abs(single(p.end - p.start)) < 0.01
    with pytest.raises(ValueError, match="档位"):
        plan(amplitude=0.0445)
    assert plan(amplitude=0.0445, native_gap=True).band == 1
    assert plan(amplitude=0.044).band == 4 and plan(amplitude=0.045).band == 3


def test_signed_stream_preserves_clips_and_refuses_truncated_samples():
    p = plan()
    c = dict(channel=1, span=10, zero=0, gain=1)
    raw = struct.pack("<3H", 32768, 33792, 65535)
    a, b, z = p.decode(raw, c)
    assert a[1].values == (0.0,) and b[1].values[0] == pytest.approx(-3.125e-5)
    assert z[1].overflow and z[1].counts == (65535,)
    assert p.decode(b"", c) == ()
    for bad in (raw[:-1], bytes(16386)):
        with pytest.raises(ValueError):
            p.decode(bad, c)
    with pytest.raises(ValueError):
        p.decode(raw, {**c, "channel": 2})


@pytest.mark.parametrize(
    "change",
    [
        dict(start=0.04501),
        dict(end=float("nan")),
        dict(end=-9.991),
        dict(amplitude=0.501),
        dict(amplitude=float("nan")),
        dict(frequency=0.05),
        dict(frequency=50.1),
        dict(points=3),
        dict(points=128.0),
        dict(total=4096),
        dict(segments=True),
        dict(segments=3),
        dict(decade=0),
        dict(ratio=0),
        dict(calibration=2),
        dict(native_gap=1),
    ],
)
def test_rejects_invalid_programs(change):
    with pytest.raises(ValueError):
        plan(**change)
