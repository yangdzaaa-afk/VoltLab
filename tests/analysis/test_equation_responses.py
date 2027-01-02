"""Independent 21.02 diagram checks in cm, mol/cm³, A and C."""

import math
from math import exp, log, pi, sqrt

import pytest

from voltlab.analysis.equations import INPUTS, evaluate

F = 96485.33212
RT = 8.314462618 * 303.15


def value(key, **changes):
    inputs = {name: spec.example for name, spec in INPUTS.items()}
    inputs.update(temp=30, n=2, area=0.25, diff=4e-5, conc=3, oxid=4e-5, red=1e-5, formal=-0.15)
    inputs.update(changes)
    return evaluate(key, inputs)["value"]


def test_potentials_and_pulses():
    e = -0.15 + RT / (2 * F) * log(0.5)
    for key in ("half_wave", "quarter"):
        assert value(key) == pytest.approx(e)
    assert value("wave", half=e, current=20) == pytest.approx(e + RT / (2 * F) * log(4))
    assert value("dp_peak", jump=-20) == pytest.approx(e + 0.01)
    assert value("dp_width") == pytest.approx(3520 * RT / (2 * F))
    sigma = exp(2 * F * 0.025 / (2 * RT))
    limit = 2 * F * 0.25 * 3 * sqrt(4e-5 / (pi * 0.05))
    assert value("square") == pytest.approx(limit * (sigma - 1) / (sigma + 1))
    assert value("chrono", transition=4) == pytest.approx(e)
    assert value("chrono", transition=9) == pytest.approx(e + RT / (2 * F) * log(2))
    assert value("chrono_irrev", transition=9) == pytest.approx(
        -0.15 + RT / (0.5 * F) * log(0.04 / sqrt(pi * 4e-5))
    )
    assert value("overpotential") == pytest.approx(1000 * RT / F * log(0.2))
    assert value("linear") == pytest.approx(-10 * 2 * F * 0.001 / RT)
    assert value("log_decay") == pytest.approx(math.log10(exp(-0.01 * 0.25 / 10)))


def test_double_step_and_charge():
    scale = 2 * F * 0.25 * 3 * sqrt(4e-5 / pi)
    assert value("reverse") == pytest.approx(-scale * (sqrt(2) - 1))
    assert value("reverse_ratio") == pytest.approx(sqrt(0.4 / 0.5) - sqrt(0.4))
    assert value("total_charge", charge=-2) == pytest.approx(2 * scale - 2 + 2 * F * 0.25 * 0.0004)
    assert value("total_charge", charge=0, coverage=0) == pytest.approx(2 * scale)
    assert value("charging", jump=-50, elapsed=0) == pytest.approx(-50000 / 180)
    assert value("charging", elapsed=14.4) == pytest.approx(50000 / 180 / math.e)
    assert value("reverse_ratio", time=1e18, forward=1, sample=1) == pytest.approx(5e-28, abs=1e-40)


def test_flow_and_rotation():
    factor = 2 * sqrt(4e-5) * 3 * 1.5 ** (2 / 3) * 3 ** (1 / 6)
    assert value("drop_end", time=3) == pytest.approx(708 * factor)
    assert value("drop_mean") == pytest.approx(607 * factor)
    assert value("koutecky") == pytest.approx(1 / (1 / 80 + 1 / 100))
    scale = 0.620 * 2 * F * 0.25 * 3 * (4e-5) ** (2 / 3) / 0.01 ** (1 / 6)
    amp = scale * sqrt(pi * 100 / 30)
    assert value("mod_amp") == pytest.approx(amp)
    for t, multiple in ((0, 4), (0.025, 5), (0.075, 3)):
        assert value("mod_current", phase_time=t) == pytest.approx(multiple * amp)


def test_sweep_limits():
    assert value("scan_charge") == pytest.approx(0.05 * 80)
    assert value("cv_width") == pytest.approx(2200 * RT / (2 * F))
    assert value("surface_width") == pytest.approx(3530 * RT / (2 * F))
    assert value("irrev_width") == pytest.approx(2440 * RT / (0.5 * F))
    amount = 10 * 3e-6
    assert value("thin") == pytest.approx(1e6 * F**2 * 0.05 * amount / RT)
    coeff = 1e6 * F**2 * 0.05 / (math.e * RT)
    assert value("thin_irrev") == pytest.approx(coeff * amount)
    assert value("surface_irrev") == pytest.approx(coeff * 0.25 * 0.4e-9)
    assert value("cv_irrev") == pytest.approx(2.99e5 * 2 * 0.25 * 3 * sqrt(0.5 * 4e-5 * 0.05))
    s = RT / (0.5 * F)
    assert value("cv_irrev_peak") == pytest.approx(
        -0.15 - s * (0.78 + log(sqrt(4e-5) / 0.01) + 0.5 * log(0.05 / s))
    )
    assert value("thin_peak") == pytest.approx(-0.15 + s * log(0.25 * s * 0.01 / (0.05 * 10)))


@pytest.mark.parametrize("freq", [0.01, 5, 1e5])
def test_impedance_against_expanded_real_equations(freq):
    w = 2 * pi * freq
    assert value("phase", freq=freq) == pytest.approx(1 + sqrt(2e-5 / 2) * sqrt(w) / 0.01)
    sigma = RT / (4 * F**2 * 0.25 * sqrt(2)) * (1e6 / sqrt(4e-5) + 5e5 / sqrt(1e-5))
    assert value("warburg") == pytest.approx(sigma)
    b = sigma / sqrt(w)
    a = 50 + b
    c = w * 20e-6
    den = (1 + c * b) ** 2 + (c * a) ** 2
    args = dict(sigma=sigma, freq=freq)
    assert value("zw", **args) == pytest.approx(b)
    assert value("faradaic", **args) == pytest.approx(sqrt(a * a + b * b))
    assert value("cell_real", **args) == pytest.approx(10 + a / den)
    assert value("cell_imag", **args) == pytest.approx((c * a * a + b * (1 + c * b)) / den)
    assert value("cell_real", ct=0, cd=0, ru=0, **args) == pytest.approx(b)
    assert value("cell_imag", ct=0, cd=0, **args) == pytest.approx(b)


@pytest.mark.parametrize(
    ("key", "changes"),
    [
        ("wave", dict(current=100)),
        ("wave", dict(current=101)),
        ("drop_end", dict(time=4)),
        ("dp_peak", dict(jump=0)),
        ("dp_width", dict(small=10)),
        ("reverse", dict(time=0.5)),
        ("reverse_ratio", dict(time=0.1)),
        ("reverse_ratio", dict(sample=0.6)),
        ("chrono", dict(time=6)),
        ("chrono_irrev", dict(time=7)),
        ("thin_irrev", dict(na=3)),
        ("irrev_width", dict(na=1.2)),
        ("cell_imag", dict(freq=0)),
        ("warburg", dict(red_conc=0)),
        ("mod_current", dict(freq=1e300, phase_time=1e100)),
    ],
)
def test_invalid_domains(key, changes):
    with pytest.raises(ValueError):
        value(key, **changes)


def test_zero_and_near_boundary():
    assert value("half_wave", formal=0, red=4e-5) == 0
    assert value("wave", half=0) == 0
    assert value("mod_amp", modulation=0) == 0
    assert value("charging", jump=0) == 0
    assert value("chrono", time=math.nextafter(6, 0)) < -0.5
    assert value("reverse", time=math.nextafter(0.5, 1)) < -1e8


def test_drop_and_modulation_limits():
    factor = 20 * (-0.1) * (1.5**2 / 3) ** (1 / 3)
    assert value("drop_cap", time=3, bias=0.3) == pytest.approx(0.00567 * factor)
    assert value("drop_cap_mean", bias=0.3) == pytest.approx(0.0085 * factor)
    with pytest.raises(ValueError):
        value("drop_cap", time=4)
    assert value("drop_cap", bias=0.2) == 0
    assert value("mod_speed") == pytest.approx(2500)
    assert value("mod_speed", phase_time=0.075) == pytest.approx(900)
    assert value("mod_speed", phase_time=0.075, modulation=1600) == 0


def test_reaction_models():
    s = RT / (2 * F)
    assert value("cv_half") == pytest.approx(-0.15 + s * (log(2) + 1.09))
    assert value("ads_peak") == pytest.approx(-0.15 - s * log(2))
    assert value("ads_irrev_peak") == pytest.approx(-0.15 + 4 * s * log(4 * s / 0.05))
    assert value("preceding") == pytest.approx(500 * s)
    assert value("following") == pytest.approx(-0.15 + s * (log(2) - 0.78 + 0.5 * log(10 * s / 0.05)))
    assert value("catalytic") == pytest.approx(2 * F * 0.25 * 3 * sqrt(4e-5 * 100 * 0.05))
    assert value("strip") == pytest.approx(4 * F**2 * 0.05 * 0.25 * 2e-4 / (2.7 * RT))
    for eta in (-100, 0, 100):
        x = eta * 1e-3 / s
        assert value("tafel_net", eta=eta, alpha=0.3) == pytest.approx(
            10 * (exp(-0.3 * x) - exp(0.7 * x))
        )
    # Exact SI kB/e avoids truncating the molar constants in this tiny signal.
    thermal = 1.380649e-23 * 303.15 / 1.602176634e-19
    assert value("tafel_net", eta=1e-16) == pytest.approx(-20 * 1e-19 / thermal, abs=1e-30)


def test_recovery_and_scan_approximations():
    assert value("reverse_charge", time=0.5) == 0
    with pytest.raises(ValueError):
        value("reverse_charge", time=0.49)
    scale = 2 * F * 0.25 * 3 * sqrt(4e-5 / pi)
    assert value("reverse_charge") == pytest.approx(2 * scale * (sqrt(2) - 1))
    h = 1e-5
    derivative = (value("reverse_charge", time=1 + h) - value("reverse_charge", time=1 - h)) / (2 * h)
    assert derivative == pytest.approx(-value("reverse"))
    assert value("preceding_half", backward=0.5) == pytest.approx(-0.15 - 0.036 / 2)
    peak = 2.69e5 * 2**1.5 * sqrt(0.05) - 0.725e5 * 2 * sqrt(1e-5) / 0.05
    assert value("mercury_strip") == pytest.approx(0.25 * sqrt(1e-5) * peak)
    with pytest.raises(ValueError):
        value("mercury_strip", radius=0.001)
