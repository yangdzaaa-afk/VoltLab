"""Previews only. The sample compiler and historical plan stay unmodified."""

from copy import deepcopy

import pytest

from tests.desktop.sample_steps_peer import experiment
from tests.desktop.test_sample_route import design
from voltlab.acquisition.checks import ohmic
from voltlab.acquisition.requests import packet
from voltlab.experiments import sample_route
from voltlab.experiments.methods import FIELDS, METHODS
from voltlab.experiments.ohmic import MENU_DISABLED, REPLAYED, preview

MANUAL = dict(enabled=True, mode="manual", scope="once", resistanceOhm=50)
AUTO = dict(
    enabled=True,
    mode="auto",
    scope="always",
    testPotentialV=0.55,
    stepV=0.05,
    levelPercent=100,
    overshootPercent=2,
)
CAP = dict(capacitor=False, compensated_capacitor=True)


def plan(tech):
    if tech in ("ca", "cc", "step"):
        return experiment(tech, qt="0")
    row = design()
    if tech != "it":
        row["tech"] = tech
        row["fields"] = {k: FIELDS[k][1] for k in METHODS[tech][1]}
        row["fields"].update(sens="1e-4", qt="0", auto="off")
    return row


@pytest.mark.parametrize("tech", sorted(REPLAYED))
def test_offline_insertions_preserve_the_unmodified_plan(tech):
    row = plan(tech)
    before = deepcopy(row)
    native = sample_route.resolve(row)[0]
    view = preview(row, MANUAL, **CAP)
    assert view["dispatchable"] is view["enabledAfterRun"] is False
    assert view["storedResistanceOhm"] == 50
    assert preview(row, dict(MANUAL, scope="always"), **CAP)["enabledAfterRun"]
    assert view["relay"] == (4 if tech in ("cv", "lsv") else 3)
    assert view["feedbackWord"] == (3276 if view["relay"] == 4 else 32767)
    settings = [entry for entry in view["packets"] if entry["stage"] == "setup"]
    assert [(p["order"], p["slot"]) for p in settings[:3]] == [(8, 38), (14, 57), (15, 46)]
    assert settings[1]["packetHex"] == packet(57, view["feedbackWord"]).hex()
    assert settings[2]["delayMS"] == native.setup[14][1]
    assert [p["slot"] for p in settings[3:]] == ([6] if tech == "cv" else [])
    assert [(p["order"], p["packetHex"]) for p in view["packets"][-2:]] == [
        (6, packet(39).hex()),
        (8, packet(46, 0).hex()),
    ]
    off = preview(row, dict(MANUAL, enabled=False), **CAP)
    assert off["feedbackBand"] == off["feedbackWord"] == 0
    assert not off["enabledAfterRun"] and off["storedResistanceOhm"] == 50
    assert [v["slot"] for v in off["packets"]] == [39, 57, 46, 39, 46]
    assert row == before and sample_route.resolve(row)[0].setup == native.setup


@pytest.mark.parametrize(
    ("code", "resistance", "band", "word"),
    [
        (3, 100, 1, 6553),
        (4, 0.5, 0, 32),
        (4, 1000, 0, 65535),
        (4, 1000.25, 1, 6555),
        (4, 4000, 1, 26214),
        (4, 10000, 1, 65535),
    ],
)
def test_two_feedback_bands_and_x87_boundaries(code, resistance, band, word):
    applied = ohmic.manual(code, resistance)
    assert (applied.band, applied.word) == (band, word)


@pytest.mark.parametrize(
    ("code", "resistance"),
    [(3, 1000), (4, -1), (4, float("inf")), (4, float("nan")), (4, 1e-6), (9, 20), (12, 50)],
)
def test_no_clamping_or_zeroed_positive_resistance(code, resistance):
    with pytest.raises(ValueError):
        ohmic.manual(code, resistance)


@pytest.mark.parametrize(
    ("rate", "expected"),
    [("0.1", (7, 5, 7)), ("100", (5, 5, 3)), ("1000", (3, 4, 3)), ("10000", (3, 3, 2))],
)
def test_cv_only_changes_final_filter(rate, expected):
    row = plan("cv")
    row["fields"].update(v=rate, si="5" if rate == "10000" else "1")
    packets = preview(row, MANUAL, **CAP)["packets"]
    assert packets[3]["packetHex"] == packet(6, *expected).hex()


def test_auto_checks_original_basis_and_cannot_claim_stability():
    row = design()
    data = preview(row, AUTO, **CAP)
    assert data["test"]["testPotentialV"] == pytest.approx(0.25)
    assert data["test"]["stepV"] == 0.05
    assert not data["dispatchable"] and not data["packets"]
    data = preview(dict(row, basis="raw"), AUTO, **CAP)
    assert data["test"]["testPotentialV"] == 0.55
    for change in (
        dict(testPotentialV=10.31),
        dict(levelPercent=201),
        dict(overshootPercent=-1),
        dict(stepV=0.009),
        dict(resistanceOhm=50),
    ):
        with pytest.raises(ValueError):
            preview(row, dict(AUTO, **change), **CAP)


def test_blocked_combinations_cannot_borrow_another_method():
    for tech in MENU_DISABLED:
        with pytest.raises(ValueError, match="禁用"):
            preview(dict(tech=tech), MANUAL, **CAP)
    for settings in (dict(CAP, hold=True), dict(CAP, profile=3), dict(CAP, capacitor=None)):
        with pytest.raises(ValueError):
            preview(design(), MANUAL, **settings)
    row = plan("cv")
    row["fields"].update(v="10000", si="1")
    with pytest.raises(ValueError, match="缓冲回读"):
        preview(row, MANUAL, **CAP)
    row["fields"].update(auto="on", v="5")
    with pytest.raises(ValueError):
        preview(row, MANUAL, **CAP)
    with pytest.raises(ValueError):
        preview(design(), dict(MANUAL, levelPercent=100), **CAP)
