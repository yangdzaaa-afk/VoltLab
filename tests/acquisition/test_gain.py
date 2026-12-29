"""Offline checking of diagnostic limits, point selection and saved output codes."""

import pytest

from voltlab.acquisition.checks import gain
from voltlab.acquisition.decoders.adc import single

COEFF = dict(channel=1, span=10.0, zero=0.0, gain=1.0)


def word(v):
    return round(32768 * 50000 * (1 + v / 10))


def ideal():
    return [word(v) for check in gain.CHECKS for v in (0, check.expected)]


@pytest.mark.parametrize("check", gain.CHECKS)
@pytest.mark.parametrize("sign", [-1, 1])
def test_each_limit_and_direction(check, sign):
    for margin in (-0.01, 0.01):
        delta = check.expected * (1 + sign * (check.limit_pct + margin) / 100)
        row = gain.pair([word(0), word(-delta)], COEFF, check)
        assert row["passed"] == (margin < 0) and not row["clipped"]
        assert row["error_pct"] == pytest.approx(sign * (check.limit_pct + margin), abs=0.001)


@pytest.mark.parametrize("retries", [0, 1, 2])
def test_replay_selects_first_usable_pair(retries):
    bad = [word(0), word(-9.46)] * retries
    result = gain.summarize(bad + ideal(), COEFF)
    assert result["passed"] and len(result["skipped"]) == retries
    assert all(x["clipped"] for x in result["skipped"])
    assert [r["limit_pct"] for r in result["readings"]] == [10, 4, 2, 2, 4, 10, 3, 3, 3]


def test_clipped_final_pair_is_not_certified():
    clipped = [word(9.64), word(1.64)]
    info = gain.summarize(clipped * 3 + ideal()[2:], COEFF)
    row = info["readings"][0]
    assert not info["passed"] and row["within"] and row["clipped"] and len(info["skipped"]) == 2


@pytest.mark.parametrize(
    "bad",
    [
        [],
        ideal()[:-1],
        ideal() + [0, 0],
        [0, word(9.46)] + ideal()[2:],
        [True] + ideal()[1:],
        [2**32] + ideal()[1:],
    ],
)
def test_never_shift_misaligned_pairs(bad):
    with pytest.raises(ValueError):
        gain.summarize(bad, COEFF)


@pytest.mark.parametrize("bad", [1.01, 0, False, 1.2, float("inf"), float("nan")])
def test_only_verified_finite_single_precision_factors(bad):
    with pytest.raises(ValueError):
        gain.low_codes(bad)


def test_low_amplitude_words():
    assert gain.low_codes(1) == (30113, 32735)
    assert gain.low_codes(single(0.99544)) == (30101, 32735)
    for factor in (single(0.90001), 1, single(1.099999)):
        left, right = gain.low_codes(factor)
        assert 29818 <= left < right < 32768
        step = single(single(factor * single(0.1)) / 32768)
        assert -0.008104 < (left - 32768) * step <= -0.008099
        assert -0.000104 < (right - 32768) * step <= -0.000099
