"""Verify scalar ideal models in centimetres and amperes, independently of the SI input adapter."""

import itertools
import math

import numpy as np
import pytest

from voltlab.analysis.equations import INPUTS, RULES, evaluate

# Independent constants at the precision required for the comparisons.
F = 96485.33212
R = 8.314462618


def samples(**updates):
    data = {k: v.example for k, v in INPUTS.items()}
    data.update(updates)
    return data


def result(key, **p):
    return evaluate(key, samples(**p))["value"]


@pytest.mark.parametrize("key", list(RULES))
def test_each_equation_requires_finite_inputs(key):
    model = RULES[key]
    d = model.description(key)
    assert d["expression"] and d["name"] and d["unit"] and d["condition"]
    assert (
        result(key) < 0
        if key in {"reverse", "overpotential", "linear", "log_decay", "thin_peak", "tafel_net"}
        else result(key) > 0
    )
    for field in d["fields"]:
        invalid = ["", "zero", float("nan"), "inf", None, False]
        spec = INPUTS[field["key"]]
        if not spec.signed:
            invalid.append(-273.15 if field["key"] == "temp" else (-1 if spec.zero else 0))
        for v in invalid:
            with pytest.raises(ValueError):
                result(key, **{field["key"]: v})
    with pytest.raises(ValueError):
        evaluate(key, {})


def test_physical_domains_and_extremes():
    with pytest.raises(ValueError, match="正整数"):
        result("tafel", n=1.5)
    with pytest.raises(ValueError, match="传递系数"):
        result("tafel", alpha=1.0)
    with pytest.raises(ValueError, match="范围"):
        result("corner", resistance=1e-300, capacitance=1e-260)
    with pytest.raises(ValueError):
        evaluate("unavailable", {})
    assert result("surface", temp=0) > result("surface", temp=25)


def test_centimetre_units_over_a_grid_of_lab_inputs():
    for n, area, mM, D, deg, v in itertools.product(
        (1, 2), (0.071, 0.196), (0.05, 2.0), (1e-6, 2e-5), (0, 25, 55), (10, 250)
    ):
        t = 273.15 + deg
        c = mM * 1e-6  # mol/cm³
        params = dict(n=n, area=area, conc=mM, diff=D, temp=deg, rate=v)
        factor = n * F * area * c * math.sqrt(D)

        def check(key, expected, **extra):
            value = result(key, **params, **extra)
            assert value == pytest.approx(expected, rel=2e-9, abs=1e-14), (key, params)

        check("randles", 1e6 * 0.4463 * factor * math.sqrt(n * F * v * 1e-3 / (R * t)))
        check("surface", 1e6 * n * n * F**2 * area * 3e-10 * v / 1000 / (4 * R * t), surface=0.3)
        check(
            "levich",
            1e6
            * 0.620
            * n
            * F
            * area
            * c
            * D ** (2 / 3)
            * math.sqrt(2 * math.pi * 900 / 60)
            / 0.009 ** (1 / 6),
            rpm=900,
            viscosity=0.009,
        )
        check("tafel", 1e3 * math.log(10) * R * t / (0.35 * n * F), alpha=0.35)
        check("rct", R * t / (n * F * 1.25e-6), exchange=1.25)
        check("faraday", n * F * 17e-6, amount=17)
        check("sand", (factor * math.sqrt(math.pi) / (2 * 70e-6)) ** 2, current=70)
        check(
            "ac",
            1e6 * factor * n * F * math.sqrt(2 * math.pi * 19) * 0.001 / (4 * R * t),
            freq=19,
            amplitude=1,
        )
        for sec in (0.01, 0.25, 2):
            uA = 1e6 * factor / (math.pi * sec) ** 0.5
            check("cottrell", uA, time=sec)
            check("anson", 2 * sec * uA, time=sec)
            check("normal", uA, width=sec * 1000)
            sigma = math.exp(n * F * 0.025 / (2 * R * t))
            check("pulse", uA * abs((1 - sigma) / (1 + sigma)), width=sec * 1000, pulse=25)
            ratio = 10 ** (-0.03 * area * sec / 15 / math.log(10))
            check("decay", 100 * ratio, time=sec, transfer=0.03, bulk=15)


def test_physical_identities_and_reference_values():
    # 21.02's printed coefficient has three significant figures. Recover it
    # from a realistic curve in A, cm², mol/cm³, cm²/s and V/s before rounding.
    peak = result("randles", temp=25, area=0.2, rate=50, diff=1e-5, conc=1) * 1e-6
    coefficient = peak / (0.2 * 1e-6 * math.sqrt(0.05 * 1e-5))
    assert format(coefficient, ".3g") == "2.69e+05"
    assert result("randles", rate=100) / result("randles", rate=25) == pytest.approx(2)
    assert result("surface", rate=100) / result("surface", rate=25) == pytest.approx(4)
    assert result("levich", rpm=900) / result("levich", rpm=100) == pytest.approx(3)
    assert result("decay", transfer=0.1, area=1, bulk=1, time=10) == pytest.approx(100 / math.e)
    assert result("corner", resistance=1000, capacitance=1) == pytest.approx(159.15494309)
    # The maximum of -Im(Z) for a parallel RC follows independently from its circuit response.
    f = result("corner", resistance=180, capacitance=80)
    spectrum = 1 / (1 / 180 + 2j * np.pi * f * np.array([0.5, 1, 2]) * 80e-6)
    assert np.argmax(-spectrum.imag) == 1 and -spectrum[1].imag == pytest.approx(90)
