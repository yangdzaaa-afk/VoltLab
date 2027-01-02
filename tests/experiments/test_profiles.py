"""Nominal waveform contracts, separate from hardware tests."""

import json

import numpy as np
import pytest

from tests.experiments.test_station import setup_row
from voltlab.desktop.app import Api
from voltlab.experiments.methods import METHODS, PAGES
from voltlab.experiments.profiles import steps
from voltlab.experiments.station import program, rebase, upgrade_plan, validate
from voltlab.reporting.preview import waveform


def plan(k, **updates):
    r = setup_row(k)
    r["fields"].update(updates)
    return program(r)


@pytest.mark.parametrize("k", list(METHODS))
def test_every_setpoint_survives_scale_roundtrip(k):
    r = setup_row(k)
    before = program(r)
    s = dict(r, fields=rebase(r, "raw"), basis="raw")
    after = program(s)
    t = dict(r, fields=rebase(s, "rhe"), basis="rhe")
    restored = program(t)
    assert PAGES[k] == before["page"]
    for data in [after, restored]:
        np.testing.assert_allclose(data["y"], before["y"], atol=6e-10)
        np.testing.assert_allclose(data["x"], before["x"], atol=1e-8)
        assert before["samples"] == data["samples"]
    assert validate([s])[0]["duration"] == after["duration"]
    json.dumps(waveform(dict(s, detail="zoom")), allow_nan=False)


def test_scale_changes_values_not_steps_or_rates():
    api = Api()
    r = setup_row("ssf")
    s = api._dispatch("rebase", {"row": r, "target": "raw"})
    assert float(s["ei"]) == pytest.approx(-0.411115448)
    first = steps(s["sequence"], 5, 6)[0]
    np.testing.assert_allclose(first, [-0.411115448, 0.088884552, 50, 0.088884552, 3])
    assert s["si"] == r["fields"]["si"]
    assert float(rebase(dict(r, basis="raw", fields=s), "rhe")["ei"]) == 0.2


def test_cv_and_custom_last_segment():
    cv = plan("cv", cl=4, endE=0.2, qt=1, v=100)
    np.testing.assert_allclose(cv["x"], [0, 1, 7, 15, 23, 29])
    assert cv["duration"] == pytest.approx(29)
    assert cv["samples"] == 2800
    assert plan("cv", cl=1, endE=0.6)["duration"] == pytest.approx(10)
    assert plan("tafel", segments=2, hold=15)["duration"] == pytest.approx(1017)
    d = plan("cv", cl=1000000)
    assert len(d["x"]) < 13000 and d["samples"] == 799999800


def test_ladder_sampling_windows_and_reversal():
    s = plan("scv", ei=0, ef=0.02, si=10, segments=2, qt=0)
    np.testing.assert_allclose(s["y"][1::2], [0, 0.01, 0.02, 0.01])
    assert s["samples"] == 4 and s["duration"] == 2
    np.testing.assert_allclose(s["windows"][0], [0.495, 0.5])
    for k, vs in [
        ("dpv", [0.19, 0.185]),
        ("npv", [0.2, 0.19]),
        ("dnpv", [0.2, 0.19, 0.185]),
        ("swv", [0.185, 0.195]),
    ]:
        x = plan(k, ef=0.18, qt=0, si=10)
        np.testing.assert_allclose(x["y"][1 : 2 * len(vs) + 1 : 2], vs)
        assert x["samples"] == 2
    np.testing.assert_allclose(plan("dpv", ef=0.18, qt=0, si=10, amp=-5)["y"][1:5:2], [0.19, 0.195])


def test_double_pulse_pair_uses_both_widths_and_discloses_extended_preview():
    p = plan("dnpv", qt=0, width1=0.04, width2=0.06, period=0.2, sample=0.01)
    np.testing.assert_allclose(p["windows"][:2], [[0.13, 0.14], [0.19, 0.20]])
    assert any("20 ms" in note for note in p["warnings"])
    assert not any("20 ms" in note for note in plan("dnpv")["warnings"])


def test_pulse_time_and_integral():
    a = plan("ddpa", repeat=10, cleanT=0.2, cleanT2=0.3, open1="on")
    assert a["samples"] == 10 and a["duration"] == pytest.approx(11)
    assert len(a["gaps"]) == 10 and len(a["windows"]) == 40
    np.testing.assert_allclose(a["windows"][0], [2.3 - 0.1 / 3, 2.3])
    t = plan("tpa", t1=0, t2=0, ef=0.2, e3=0.1, incr=10)
    assert t["samples"] == 10 and t["duration"] == pytest.approx(3.0)
    assert t["y"][2] == pytest.approx(0.11)
    assert t["y"][-1] == pytest.approx(0.2)
    p = plan("ipad", repeat=10)
    assert p["duration"] == pytest.approx(10)
    np.testing.assert_allclose(p["windows"][0], [2.09, 2.51])
    np.testing.assert_allclose(p["windows"][-1], [9.29, 9.71])
    np.testing.assert_allclose(plan("ca", count=3, pn="n")["y"], [0.2, 0.2, 0, 0, 0.8, 0.8, 0, 0])
    np.testing.assert_allclose(plan("cc", count=2)["y"], [0.2, 0.2, 0.7, 0.7, 0.2, 0.2])


def test_frequency_plans():
    s = plan("ftacv", total=16384, points=64, freq=2, segments=2)
    assert s["duration"] == 130 and s["y"][8194] == pytest.approx(0.7)
    np.testing.assert_allclose(s["y"][-1], 0.2)
    p = plan("eis", high=1e4, low=3, ppd=10)
    assert p["y"][0] == 1e4 and p["y"][-1] == 3
    np.testing.assert_allclose(p["y"][:-2] / p["y"][1:-1], 10**0.1)
    assert plan("impt", zdt=2, duration=50)["samples"] == 25
    assert plan("impe", si=10)["samples"] == 51
    assert plan("hmv")["samples"] == 500
    assert plan("acv", freq=2, period=1)["duration"] == 502


def test_multistep_and_stop_rules():
    s = plan("ssf", sequence="0:0.2:20:0.2:2,0.2:0.205:50:0.3:1")
    assert s["duration"] == pytest.approx(15) and s["samples"] == 230
    assert s["warnings"]
    assert plan("step", cycles=4)["duration"] == 62
    assert plan("istep", cycles=4)["duration"] == 40
    assert plan("cp", segments=3, anTime=20, initial="a")["duration"] == 50
    assert plan("cp", switch="potential")["duration"] is None
    assert plan("cpcr", rate=0.01)["duration"] == 100
    assert plan("be", ratio=0.5)["duration"] is None
    assert plan("psa", deposit=120)["duration"] is None
    assert plan("ecn", duration=100, dt=0.5)["samples"] == 200
    assert plan("ecn", duration=10, dt=0.02)["samples"] == 500
    assert plan("ecn", duration=10, dt=0.01)["samples"] == 1000
    assert plan("ocp", duration=12, dt=0.1)["samples"] == 120
    assert plan("ocp", duration=0.001, dt=1e-6)["samples"] == 1000


@pytest.mark.parametrize(
    "k,values",
    [
        ("cv", dict(cl=1.5)),
        ("ca", dict(pulse=0)),
        ("cc", dict(fast=2)),
        ("dpv", dict(amp=0)),
        ("dpv", dict(sample=0.045)),
        ("dnpv", dict(width2=0.1, period=0.18)),
        ("dnpv", dict(width2=10.001, period=25)),
        ("scv", dict(period=0.2, sample=0.15)),
        ("swv", dict(freq=0)),
        ("tafel", dict(slow=11)),
        ("dpa", dict(repeat=5)),
        ("ddpa", dict(t3=0)),
        ("tpa", dict(t3=0)),
        ("ipad", dict(peak=9)),
        ("eis", dict(ppd=0)),
        ("impe", dict(zcycles=101)),
        ("step", dict(steps="0:0")),
        ("istep", dict(currents="401:10")),
        ("ssf", dict(sequence="0:0:0:0:0")),
        ("ct", dict()),
        ("cp", dict(current=-401)),
        ("cpcr", dict(final=1)),
        ("impt", dict(zdt=0.1)),
        ("ftacv", dict(points=1)),
        ("be", dict(ratio=101)),
        ("ocp", dict(el=1)),
        ("ecn", dict(dt=0.00999)),
        ("ocp", dict(dt=9.9e-7)),
        ("ocp", dict(duration=0.00099, dt=0.0001)),
        ("psa", dict(current=-2)),
    ],
)
def test_invalid_parameters(k, values):
    if k == "ct":
        with pytest.raises(ValueError):
            program(dict(tech=k, fields={}))
    else:
        with pytest.raises(ValueError):
            plan(k, **values)


def test_legacy_retains_original_values():
    a = setup_row("ca")
    a["fields"] = dict(ei=0.5, ef=0.1, duration=0.2, dt=0.001, qt=2, sens=0.001)
    b = upgrade_plan(a)
    assert b["legacyFields"] == a["fields"] and b["fields"]["pn"] == "n"
    d = program(b)
    assert d["warnings"] and d["duration"] == pytest.approx(2.2)
    assert d["y"][-1] == pytest.approx(0.1)
