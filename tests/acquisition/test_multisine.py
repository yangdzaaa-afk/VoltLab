"""Synthetic FT segments, independent of the PE and live acquisition."""

import struct

import numpy as np
import pytest

from voltlab.acquisition.checks import multisine as ft
from voltlab.acquisition.requests import packet


def test_native_whole_bands():
    bands = ft.segments(250, 80000, 5, 4, 5, mode="multisine")
    freqs = [f for s in bands for f in s.frequencies]
    assert len(freqs) == 36 and all(a > b for a, b in zip(freqs, freqs[1:]))
    assert freqs[::12] == [96679.6796875, 9667.96875, 966.7968139648438]
    assert freqs[-1] == 117.18749237060547
    assert [s.n for s in bands] == [512, 1024, 1024]
    assert [s.divisors for s in bands] == [(5040, 882), (315, 63), (75, 15)]
    assert [s.band for s in ft.segments(1000, 10000, 5, 4, 5, mode="multisine")] == [2]


def test_segment_requests():
    bands = ft.segments(100, 80000, (5, 2, 4, 8) + (5,) * 7, (4, 3, 7, 9) + (4,) * 7, 5, mode="multisine")
    for s, word, n in zip(bands, (34, 101, 118), (16, 4, 8), strict=True):
        steps = s.steps(-25, 1)
        assert steps[2] == (packet(120, word), (5, 20), 0)
        assert steps[-4] == (packet(120, word & ~16), (5,), 0)
        requests = [struct.unpack("<37H", p[4:]) for p, _, size in steps if size]
        assert [r[18] for r in requests] == [n, s.repeats[1]]
        assert all(r[25] == 1 for r in requests)
        assert sum(size for _, _, size in steps) == 8 * s.n
    assert ft.finish(stopped=True)[1] == (packet(1), (17, 100), 0)
    assert ft.finish(stopped=False)[3] == (packet(1), (17,), 0)


@pytest.mark.parametrize("band", [1, 2, 3])
def test_complex_ratio_uses_fixed_bins(band):
    s = ft.Segment(band, 5, 4, 5)
    t = np.arange(s.n) * 2 * np.pi / s.n
    # A larger adjacent line in the current must never replace bin 99.
    x = sum(np.cos(k * t) for k in ft.BINS)
    y = sum(np.sin(k * t) for k in ft.BINS)
    i = -x - 3 * np.cos(100 * t)
    v = x + 0.5 * y
    raw = b"".join(
        np.rint((32768 + 500 * z) * d).astype("<u4").tobytes()
        for z, d in zip((i, v), s.divisors, strict=True)
    )
    f, re, im = np.array(s.decode(raw, 1)).T
    np.testing.assert_array_equal(f, s.frequencies)
    np.testing.assert_allclose(re, 1000, atol=0.04)
    np.testing.assert_allclose(im, -500, atol=0.04)
    for bad in (raw[: 4 * s.n], raw[:-1], raw + b"\0", b"\xff" * 4 + raw[4:], bytes(len(raw))):
        with pytest.raises(ValueError):
            s.decode(bad, 1)


def test_stop_preserves_partial_segment():
    bands = ft.segments(100, 10000, 5, 4, 5, mode="multisine")
    rng = np.random.default_rng(1)
    blocks = tuple(
        (rng.integers(32000, 33500, s.n) * d).astype("<u4").tobytes() for s in bands for d in s.divisors
    )
    full, pending = ft.replay(bands, blocks, 1, stopped=False)
    assert len(full) == 24 and not pending
    for parts in (blocks[:2] + (blocks[2][:4],), blocks[:3] + (blocks[3][:4],), blocks):
        points, pending = ft.replay(bands, parts, 1, stopped=True)
        assert points == full[:12] and pending == parts[2:]
    for parts, stop in ((blocks[:3], False), (blocks + (b"",), True), ((b"",) + blocks[1:], True)):
        with pytest.raises(ValueError):
            ft.replay(bands, parts, 1, stopped=stop)


def test_table_banks():
    tables = ft.tables(5, (0.987, 1.012, 0.996, 1.017))
    assert [(head, len(data)) for head, data in tables] == [
        (packet(23, n, offset, 495), 2 * n)
        for n, offset in ((5121, 0), (5220, 23232), (2, 65534), (4, 32766))
    ]
    assert tables[0][1][:8] == bytes.fromhex("5e866a868386a986")
    assert tables[1][1][:8] == bytes.fromhex("fd7ffa7ff77ff47f")
    assert tables[0][1] != ft.tables(5, (1, 1, 1, 1))[0][1]


@pytest.mark.parametrize(
    "args",
    [
        (10, 100, 5, 4, 5),
        (100, 100, 5, 4, 5),
        (100, 1000, 0, 4, 5),
        (100, 1000, 5, 0, 5),
        (100, 1000, 5, 4, 3.95),
        (100, 1000, 5, 4, float("nan")),
        (100, 1000, 5, (4, 5), 5),
    ],
)
def test_reject_unverified(args):
    with pytest.raises(ValueError):
        ft.segments(*args, mode="multisine")


def test_no_other_dispatch():
    for mode in ("single", "galvanostatic", 0, None):
        with pytest.raises(ValueError):
            ft.segments(100, 1000, 5, 4, 5, mode=mode)
