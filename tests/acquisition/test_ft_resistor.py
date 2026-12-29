"""Synthetic, closed-loop checks. Never opens a serial port."""

import struct
from dataclasses import replace

import pytest

from tools.verify.acquisition.ft_resistor import programs
from voltlab.acquisition.checks import ft_resistor as ft
from voltlab.acquisition.decoders.adc import single

from .test_calibration import full_record


def settings():
    return dict(method="FTACV", width=12, up=True, segments=2, frequency=5, period_points=128)


def words():
    return list(struct.unpack("<18I", full_record()))


def test_bounded_plans():
    cases = list(programs())
    assert len(cases) == 48
    observed = set()
    for p in cases:
        assert ft.resolve(p.settings()) == ft.canonical(p) == p
        observed.add(tuple(p.settings().values()))
        assert 320 <= 1 / p.interval <= 1280
        assert p.count == 8192 and p.native.start == p.mv == 0
        assert abs(p.native.end) == single(p.width / 1000) and p.native.amplitude == single(0.005)
        assert p.channel(dict(zero=0.0, gain=1.0)).size == 2 and p.pulse
        assert all(int.from_bytes(b[:2], "little") != 2 for b, _ in (*p.setup, *p.finish))
        assert min(p.coordinates()) >= -0.015 and max(p.coordinates()) <= 0.015
    assert len(observed) == len(cases)


@pytest.mark.parametrize(
    "bad",
    [
        dict(width=True),
        dict(width=10),
        dict(width=16),
        dict(up=1),
        dict(segments=3),
        dict(frequency=2),
        dict(frequency=10, period_points=256),
        dict(frequency=50),
        dict(period_points=True),
        dict(period_points=128.0),
        dict(amplitude=5),
        dict(count=8192),
        dict(method="ACV"),
        dict(table=b""),
    ],
)
def test_unbounded_programs_never_reach_a_serial_request(bad):
    with pytest.raises(ValueError):
        ft.resolve({**settings(), **bad})


def test_verify_from_same_actual_calibration():
    data = words()
    p = ft.resolve(settings())
    data[17] += 1200000
    real = ft.calibrated(p, single(0.999), data)
    report = ft.verification(real)
    assert real.native.table != p.native.table and p.native.key == real.native.key == 100
    assert ft.recheck(p, report, data) == real
    assert real.channel(dict(zero=0.01, gain=1)) == p.channel(dict(zero=0.01, gain=1))
    for k in report:
        with pytest.raises(ValueError):
            ft.recheck(p, dict(report, **{k: None}), data)
    for bad in (words(), [True] * 18, data[:-1], data[:-1] + [data[16]]):
        with pytest.raises(ValueError):
            ft.recheck(p, report, bad)
    assert ft.canonical(replace(real, request=b"")) != replace(real, request=b"")


@pytest.mark.parametrize("before,after", [(0, 100), (100, 100), (100, 0)])
def test_fresh_table_even_if_key_matches(before, after):
    p = ft.calibrated(ft.resolve(settings()), 1.0, words())

    class Link:
        trace = {}
        calls = []

        def request(self, pkt, *, size, table=None, timeout=None):
            self.calls.append((pkt, table))
            if size == 2:
                return (before if len(self.calls) == 1 else after).to_bytes(2, "little")
            assert size == 1 and timeout and table
            return b"\0"

    link = Link()
    if after != p.native.key:
        with pytest.raises(ValueError):
            ft.prepare(link, p)
    else:
        ft.prepare(link, p)
        ft.check_wave(p, link.trace["wave"])
        for key in link.trace["wave"]:
            with pytest.raises(ValueError):
                ft.check_wave(p, dict(link.trace["wave"], **{key: None}))
    assert link.calls == [(ft.WAVE_QUERY, None), *p.native.tables, (ft.WAVE_QUERY, None)]
