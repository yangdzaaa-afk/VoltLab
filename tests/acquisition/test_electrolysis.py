"""Offline model, coordinate reconstruction, integration and actual device exclusion."""

import struct
from dataclasses import replace
from unittest.mock import Mock

import numpy as np
import pytest

from voltlab.acquisition import dummy
from voltlab.acquisition.checks import electrolysis as be
from voltlab.acquisition.decoders.adc import single
from voltlab.experiments.thresholds import check_limit, current_ratios, ratio_limit
from voltlab.formats.dataio import TraceName


@pytest.mark.parametrize("automatic", [False, True])
@pytest.mark.parametrize("interval", be.INTERVALS)
def test_fixed_clock_and_differential_range(automatic, interval):
    p = be.build(-5, interval, 12, automatic=automatic)
    s = p.channel(dict(zero=0, gain=1))
    assert s.mode == (4 if interval <= 0.125 else 5)
    assert s.size == s.mode + int(automatic)
    assert s.divider == round(500000 * interval) - (2500 if automatic else 50 * s.mode)
    assert p.request[:2] == b"\x1b\x00"
    words = struct.unpack_from("<37H", p.request, 4)
    assert (words[7], words[19], words[25], words[30]) == (
        3 if automatic else 4,
        s.mode,
        1,
        int(automatic),
    )
    assert words[21] + 65536 * words[22] == s.divider
    assert list(p.times())[-1] == single(12 * single(interval))
    assert be.calibrated(p, single(0.99)).request != p.request
    assert be.calibrated(p, single(0.99)).automatic == automatic

    previous = 0
    dec = dummy.Decoder(s)
    for i in range(12):
        code = i + 1 if automatic else 4
        prefix = bytes([code]) if automatic else b""
        count = s.divider * (32768 + (-1) ** i * 32)
        raw = prefix + count.to_bytes(s.mode, "little")
        point = dec(raw, i)
        assert point.current == point.value
        assert point.value == pytest.approx((-1) ** i * 32 * 10 / 32768 * 10 ** (-code), rel=1e-4)
        assert point.charge == single(previous + point.value * single(interval))
        previous = point.charge
    with pytest.raises(ValueError):
        dec(raw[:-1], 11)
    if automatic:
        with pytest.raises(ValueError):
            dec(b"\xff" + raw[1:], 11)


@pytest.mark.parametrize(
    "args", [(False, 0.1, 2), (5, 0.11, 2), (20, 1, 2), (0, 1, True), (0, 1, 31), (0, 0.1, 301)]
)
def test_be_boundaries(args):
    with pytest.raises(ValueError):
        be.build(*args)


def test_be_has_no_device_route():
    p = be.build(5, 0.1, 10)
    with pytest.raises(ValueError):
        dummy.resolve({"method": "BE", "mv": 5}, 0.1, 10)
    link = Mock()
    other = dummy.amperometry(5, 0.1, 10)
    for plan in (p, replace(other, method="BE"), replace(other, request=p.request)):
        with pytest.raises(ValueError, match="未核对"):
            dummy.execute(link, plan, {}, None, None, None)
    assert not link.mock_calls


def test_be_ratio_matches_native_strict_test_and_zero_baseline():
    x = np.arange(1, 6)
    y = np.array([0.5, -0.25, 0.125, -0.0625, 0])
    assert current_ratios(y).tolist() == [100, 50, 25, 12.5, 0]
    assert ratio_limit(x, y, 12.5)["point"] == 5
    assert ratio_limit(x, y, 20)["point"] == 4
    assert ratio_limit(x, y, 100)["point"] == 2
    assert "point" not in ratio_limit(x, y, 0)
    assert "初始电流为零" in ratio_limit(x, y[::-1], 5)["text"]
    assert "未达限" in ratio_limit(x[:4], y[:4], 12.5)["text"]
    assert current_ratios([1, np.nan, 2]) is None
    for invalid in (-2, 101, np.nan):
        with pytest.raises(ValueError):
            ratio_limit(x, y, invalid)
    name = TraceName("BE")
    name.technique = "BE"
    plan = dict(tech="be", fields=dict(ratio="12.5"))
    d = ("t", x, y, None)
    assert check_limit(name, d, plan)["point"] == 5
    name.source = {"原表电流 / A": y}
    assert check_limit(name, ("C", x, np.cumsum(y), None), plan)["point"] == 5
    assert check_limit(name, ("C", x[:4], np.cumsum(y)[:4], None), plan).get("point") is None
    name.technique = "CA"
    assert check_limit(name, d, plan) is None
