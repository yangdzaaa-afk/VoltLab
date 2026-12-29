import io

import numpy as np
import pytest

from tests.experiments.test_station import setup_row
from voltlab.acquisition import framing
from voltlab.acquisition.examples import modulation_trial
from voltlab.acquisition.modulated_stream import description
from voltlab.acquisition.rx_capture import read
from voltlab.data import TraceName
from voltlab.data.fourier import Sampling
from voltlab.experiments.station import program, rebase, resolve_modulation


def setup(method, **fields):
    row = setup_row(method)
    row["fields"].update(fields)
    return row


@pytest.mark.parametrize(
    "tech,changes",
    [
        ("ftacv", dict(total=8193)),
        ("ftacv", dict(points=12)),
        ("ftacv", dict(amp=44.5)),
        ("ftacv", dict(sens=0.0003)),
        ("hmv", dict(rpm=9000, modulation=100)),
        ("hmv", dict(cycles=11)),
        ("hmv", dict(si=20, ei=0.5, ef=0.51)),
        ("hmv", dict(modulation=1700, rpm=1600)),
    ],
)
def test_invalid_form(tech, changes):
    row = setup(tech, **changes)
    for calculate in (program, resolve_modulation):
        with pytest.raises(ValueError):
            calculate(row)


def test_modulation_does_not_invent_short_final_step():
    row = setup("hmv", ei=0.15, ef=0.114, si=10, cycles=3)
    details = program(row)
    assert details["samples"] == 3 and details["duration"] == pytest.approx(6.5)
    np.testing.assert_allclose(details["y"], [0.15, 0.14, 0.13, 0.12], atol=5.0e-8)
    assert "6 mV" in details["warnings"][0]
    zoom = program(dict(row, detail="zoom"))
    assert len(zoom["y"]) == 601 and min(zoom["y"]) == 900 and max(zoom["y"]) == 2500
    assert zoom["x"][-1] == 1.5


@pytest.mark.parametrize(
    "tech,changes",
    [
        ("ftacv", dict(segments=2, points=16, total=65536, freq=50)),
        ("ftacv", dict(segments=1, points=256, total=8192, freq=0.1)),
        ("hmv", dict(cycles=7, si=4, ef=0.09, modfreq=4)),
        ("hmv", dict(si=1, ef=0.455, modfreq=1)),
    ],
)
def test_trial_acquisition_order_and_reference_roundtrip(tech, changes):
    row = setup(tech, **changes)
    p = resolve_modulation(row)
    other = resolve_modulation(dict(row, basis="raw", fields=rebase(row, "raw")))
    assert p.request == other.request
    raw, label = modulation_trial(p)
    ((name, (kind, x, y, _)),) = read(io.BytesIO(raw), label, TraceName)
    assert kind == "E" and len(x) == p.count
    assert name.metadata["来源"] == "合成自检"
    assert name.metadata["溢出点数"] == 0
    if tech == "ftacv":
        expect = [p.potential(j) for j in range(p.count)]
        assert Sampling.from_metadata(name.metadata).points == changes["points"]
    else:
        expect = [p.coordinate(j + 1) for j in range(p.count)]
        assert name.metadata["每步调制周期数"] == p.cycles
        assert max(y) == pytest.approx(0.00014, rel=0.03)
        assert min(y) == pytest.approx(-0.000065, rel=0.03)
    np.testing.assert_array_equal(x, expect)


@pytest.mark.parametrize(
    "tech,malformed",
    [
        ("ftacv", dict(points=128)),
        ("ftacv", dict(frequency=0.01)),
        ("ftacv", dict(segments=True)),
        ("ftacv", dict(end=float("nan"))),
        ("hmv", dict(increment=-0.001)),
        ("hmv", dict(cycles=7)),
        ("hmv", dict(rpm=11000)),
        ("hmv", dict(other=1)),
    ],
)
def test_inconsistent_clock_or_axis(tech, malformed):
    plan = resolve_modulation(setup(tech))
    payload, _ = modulation_trial(plan)
    spec, axis, _ = framing.descriptor(io.BytesIO(payload))
    assert axis == description(plan)
    with pytest.raises(ValueError):
        framing.coordinates(spec, dict(axis, **malformed))
