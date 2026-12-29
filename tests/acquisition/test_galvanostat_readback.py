import pytest

from voltlab.acquisition.checks import galvanostat_readback as gal

from .test_gain import COEFF, ideal, word


@pytest.mark.parametrize("sign", [-1, 1])
@pytest.mark.parametrize(
    "value,expected",
    [
        (0, False),
        (1.75, False),
        (1.8, False),
        (1.8000003, False),
        (1.8000008, True),
        (2.0, True),
        (2.1999992, True),
        (2.1999997, False),
        (2.2, False),
        (2.25, False),
    ],
)
def test_compare_the_stored_difference_before_rounding_the_report(value, expected, sign):
    raw = [word(0), word(sign * value)]
    row = gal.readback(raw, COEFF)
    assert row["within"] is expected and row["passed"] is expected
    assert row["delta_V"] == pytest.approx(sign * value)
    assert row["factor"] == abs(row["delta_V"]) / 2
    assert row["raw"] == raw and row["kind"] == "galvanostat"


def test_saturation_does_not_get_hidden_by_correct_pair_difference():
    info = gal.analyze(ideal(), [word(7.5), word(9.5)], COEFF)
    assert not info["passed"]
    assert info["galvanostat"]["within"] and info["galvanostat"]["clipped"]
    assert info["galvanostat"]["delta_V"] == 2.0
    assert len(info["readings"]) == 9


@pytest.mark.parametrize("retries", [0, 1, 2])
def test_keep_first_range_retries_separate_from_the_last_pair(retries):
    adc = [word(0), word(-9.6)] * retries + ideal()
    ok = gal.analyze(adc, [word(1), word(-1)], COEFF)
    assert ok["passed"] and len(ok["skipped"]) == retries
    assert ok["galvanostat"]["delta_V"] == -2
    adc[-1] = word(0)
    assert not gal.analyze(adc, [word(1), word(-1)], COEFF)["passed"]


@pytest.mark.parametrize(
    "bad", [[], None, [1], [1, 2, 3], [True, 0], [1.0, 2], [-1, 2], [0, 65535 * 50000 + 1]]
)
def test_do_not_recover_a_missing_pair_from_the_previous_gain(bad):
    with pytest.raises(ValueError):
        gal.analyze(ideal(), bad, COEFF)
