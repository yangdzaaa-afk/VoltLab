"""Only qualified, repeatable turn words are eligible for an aligned derivative."""

from copy import deepcopy
from math import sin, tau

import pytest

from tools.verify.acquisition.ft_resistor import programs
from voltlab.acquisition.checks import ft_boundary as boundary
from voltlab.acquisition.checks import ft_resistor as ft

from .test_ft_resistor import settings


def sweep(n=128):
    raw = [
        32768 + round(160 * sin(tau * i / n) + 360 * min(i, ft.TOTAL - i) / boundary.MID)
        for i in range(ft.TOTAL)
    ]
    wire = raw.copy()
    wire.insert(boundary.MID, raw[boundary.MID - 1])
    return wire


def ending(v):
    return dict(
        sent=2,
        marker_bytes=11,
        trailing_bytes=13,
        excess_bytes=2,
        quiet_ms=400.1,
        replies=["e0e0e0e0e055", "aa"],
        tail_hex=(v.to_bytes(2, "little") + boundary.MARKER).hex(),
    )


def sample_plan():
    p = ft.resolve(settings())
    w = sweep()
    return p, p.channel(dict(zero=0.0, gain=1.0)), "22.02", ending(w[-1]), w[:-1]


def test_each_supported_interval_and_direction():
    n = 0
    for p in programs():
        if p.segments != 2:
            continue
        w = sweep(p.native.points)
        spec = p.channel(dict(zero=0, gain=1))
        st = ending(w[-1])
        check = boundary.inspect(p, spec, "22.02", st, w[:-1])
        assert check["repeat_at"] == 4097 and check["tail"] == w[-1]
        assert check["native_lag"] == pytest.approx(1, abs=0.05)
        assert abs(check["aligned_lag"]) < 0.05
        assert "ft_turn" not in st
        st["ft_turn"] = check
        boundary.recheck(p, spec, "22.02", st, w[:-1])
        n += 1
    assert n == 24


@pytest.mark.parametrize(
    "field,invalid",
    [
        ("sent", 1),
        ("quiet_ms", 399),
        ("quiet_ms", float("nan")),
        ("marker_bytes", 10),
        ("trailing_bytes", 12),
        ("excess_bytes", 1),
        ("tail_hex", "f" * 26),
        ("tail_hex", "0000" + boundary.MARKER.hex()),
        ("tail_hex", "ff7e" + boundary.MARKER.hex()),
        ("tail_hex", "    " + boundary.MARKER.hex()),
        ("replies", ["aa"]),
        ("replies", ["00", "aa"]),
    ],
)
def test_corrupt_trailer(field, invalid):
    p, s, fw, st, words = sample_plan()
    st[field] = invalid
    with pytest.raises(ValueError):
        boundary.inspect(p, s, fw, st, words)


def test_ambiguous_or_mixed_streams_are_never_realigned():
    p, s, fw, st, w = sample_plan()
    orig = deepcopy(st)
    a = boundary.MID
    real = w[:a] + w[a + 1 :] + [sweep()[-1]]
    fake = real.copy()
    fake[a] = fake[a - 1]
    for bad in (
        w[:-1],
        w + [0],
        w[:-1] + [False],
        [-1] + w[1:],
        real,
        fake,
        [32768] * ft.TOTAL,
        [32768 + (v - 32768) // 2 for v in w],
        w[: a + 1] + [w[a]] + w[a + 2 :],
    ):
        with pytest.raises(ValueError):
            boundary.inspect(p, s, fw, st, bad)
    for plan, version in ((p, "22.01"), (ft.resolve(dict(settings(), segments=1)), fw)):
        with pytest.raises(ValueError):
            boundary.inspect(plan, s, version, st, w)
    assert st == orig
    with pytest.raises(ValueError, match="两端"):
        boundary.recheck(p, s, fw, st, w)
    st["ft_turn"] = boundary.inspect(p, s, fw, st, w)
    st["ft_turn"]["tail"] += 1
    with pytest.raises(ValueError, match="两端"):
        boundary.recheck(p, s, fw, st, w)
    with pytest.raises(ValueError, match="尾部计数"):
        boundary.recheck(p, s, fw, dict(excess_bytes=0, trailing_bytes=13, marker_bytes=11), w)
