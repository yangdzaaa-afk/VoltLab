"""Record boundaries, non-divisible steps and signed multi-leg scans."""

import numpy as np
import pytest

from tests.experiments.test_profiles import plan
from voltlab.acquisition.decoders.adc import Channel, single
from voltlab.acquisition.decoders.pulse_adc import Pulse
from voltlab.acquisition.decoders.scan_axis import PULSED
from voltlab.acquisition.framing import coordinates


def axis(**updates):
    return dict(dict(start=-0.01, stop=0.01, increment=0.003, legs=1), **updates)


@pytest.mark.parametrize("k", PULSED)
@pytest.mark.parametrize("sign", (-1, 1))
def test_pulse_starts_after_one_increment(k, sign):
    a, b = sign * -0.01, sign * 0.01
    opts = dict(cycles=12) if k in ("ACV", "SHACV") else dict(pulse=0.005) if k == "DPV" else {}
    spec = Pulse(k, 0 if "cycles" in opts else 4, 6, 10, 0, 1, 9.8, 0.5, "anodic", 1e-4, **opts)
    recording = list(coordinates(spec, axis(start=a, stop=b)))
    assert recording == [single(single(a) + j * single(sign * 0.003)) for j in range(1, 7)]
    p = plan(k.lower(), ei=a, ef=b, si=3)
    assert p["samples"] == 6 and any("没有额外补点" in s for s in p["warnings"])


def scv(n):
    return Channel("SCV", 4, n, 10, 0, 1, 9.8, 0.5, 1e-4, "anodic")


def test_scv_owns_the_turn_on_the_next_leg():
    p = plan("scv", ei=0.01, ef=-0.01, si=3, segments=2, qt=0)
    expected = np.array([10, 7, 4, 1, -2, -5, -8, -5, -2, 1, 4, 7]) * 0.001
    np.testing.assert_allclose(p["y"][1::2], expected, atol=1e-12)
    assert p["samples"] == 12 and p["duration"] == 6
    actual = list(coordinates(scv(12), axis(start=0.01, stop=-0.01, legs=2)))
    np.testing.assert_allclose(actual, expected, atol=3e-9)
    assert list(coordinates(scv(5), dict(segments=[[-0.01, 0.004, 5]]))) == list(
        coordinates(scv(5), axis(increment=0.004))
    )


@pytest.mark.parametrize(
    "patch",
    [
        {"increment": 0},
        {"increment": True},
        {"start": float("nan")},
        {"stop": 11.0},
        {"stop": 0.005},
        {"legs": True},
        {"legs": 0},
        {"legs": 2},
        {"extra": 1},
    ],
)
def test_bad_axis_cannot_change_payload_size(patch):
    with pytest.raises(ValueError):
        list(coordinates(scv(6), axis(**patch)))


def test_tafel_no_cross_leg_remainder_and_no_extra_dwell_points():
    p = plan("tafel", ei=-0.01, ef=0.01, si=3, segments=2, hold=7, qt=0)
    assert p["samples"] == 12 and p["duration"] == pytest.approx(47)


def test_sub_grid_trial_is_explicit():
    spec = Channel("LSV", 5, 10, 10, 0, 1, 9.8, 1e-6, 1e-4, "anodic", step=1e-6, rate=1)
    desc = dict(start=0, low=0, high=0.01, up=True)
    with pytest.raises(ValueError):
        list(coordinates(spec, desc))
    assert list(coordinates(spec, dict(desc, grid="ideal"))) == [i * 1e-6 for i in range(10)]
    with pytest.raises(ValueError):
        list(coordinates(spec, dict(desc, grid="other")))
