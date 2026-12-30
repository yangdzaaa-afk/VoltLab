"""Actual plan preview and native byte replay of converted design coordinates."""

from copy import deepcopy

import pytest

from tests.desktop import test_we1_live, test_we1_plan
from tests.desktop.test_planned_capture_we1_bridge import call, review, start
from voltlab.acquisition.we1_record import verify
from voltlab.experiments.operating_plan import compile_operating_plan
from voltlab.experiments.station import rebase
from voltlab.workflow import sessions, we1_data

api = test_we1_live.api


@pytest.mark.parametrize(("tech", "offset"), [("cv", .8), ("lsv", -.2), ("it", .8), ("cp", -.2)])
def test_rhe_design_equivalent_native_bytes(api, monkeypatch, tmp_path, tech, offset):
    raw = test_we1_plan.design(tech)
    raw["ref"] = {"kind": "total", "offset": offset}
    design = dict(raw, basis="rhe", fields=rebase(raw, "rhe"))
    original = deepcopy(design)
    wire, _, _ = test_we1_plan.substitute(monkeypatch, raw)
    offer = review(api, design)
    assert offer["coordinateAudit"]["referenceOffsetV"] == offset
    assert offer["coordinateAudit"]["operationalPlan"]["basis"] == "raw"
    assert not offer["coordinateAudit"]["dispatchable"]
    assert not wire.sent
    reply = start(api, offer)
    api._session.thread.join(4)
    assert call(api, "poll")["state"] == "complete"
    assert not wire.steps
    [(name, (_, x, y, _))], settings, status = sessions.load(tmp_path / reply["record"])
    assert status == "complete" and settings["basis"] == "original" and not settings["area"]
    context = settings["plannedDeviceCheck"]
    assert context["row"] == original and context["coordinateAudit"]["operationalPlan"] == name.metadata["实验方案"]
    assert name.metadata["输入方案标度审核（非样品校正）"]["inputPlan"] == original
    assert name.metadata["WE1 原始记录"]["designCoordinates"] == context["coordinateAudit"]
    checked = verify(name.metadata["WE1 原始记录"])
    assert y.tolist() == [v.value for v in checked.samples]
    assert name.metadata["实验方案"]["basis"] == "raw"
    altered = deepcopy(name.metadata["WE1 原始记录"])
    altered["designCoordinates"]["referenceOffsetV"] = 0.0
    # Even if someone regenerates the outer hash, documentary coordinates
    # still have to reproduce the independently verified raw design.
    with pytest.raises(ValueError, match="输入标度"):
        we1_data.items(verify(altered), live=True)
    assert call(api, "restore", reply["record"])[2] == "complete"


def test_wave_compiles_delta_voltage_and_absolute_current(api):
    row = test_we1_plan.design("cv")
    row.update(ref={"kind": "total", "offset": .8}, area="2")
    row = dict(row, basis="rhe", fields=rebase(row, "rhe"))
    audit = call(api, "wave", row)["coordinateAudit"]
    assert audit["operationalPlan"]["fields"]["ei"] == "0"
    assert audit["operationalPlan"]["fields"]["eh"] == "0.01"
    assert audit["operationalPlan"]["fields"]["si"] == row["fields"]["si"]
    assert audit["operationalPlan"]["fields"]["v"] == row["fields"]["v"]
    assert audit["displayPotentialBasis"] == "rhe" and audit["displayCurrentBasis"] == "density"
    assert review(api, row)["coordinateAudit"] == audit
    cp = test_we1_plan.design("cp")
    cp.update(area="2", currentBasis="density")
    cp["fields"].update(current="-.005", anodic=".005")
    actual = compile_operating_plan(cp)["operationalPlan"]
    assert float(actual["fields"]["current"]) == -.01
    assert float(actual["fields"]["anodic"]) == .01
    assert actual["fields"]["dt"] == cp["fields"]["dt"]
    assert actual["basis"] == "raw"


def test_missing_ref_is_not_zero_and_missing_area_not_density(api):
    row = test_we1_plan.design("cv")
    row["ref"] = {"kind": "ag3", "ph": "7", "temp": ""}
    audit = call(api, "wave", row)["coordinateAudit"]
    assert audit["displayPotentialBasis"] == "original" and audit["referenceOffsetV"] is None
    assert audit["displayCurrentBasis"] == "absolute"
    assert not api.call("wave", dict(row, basis="rhe"))["ok"]
    assert not api.call("instrumentPlanReview", {"row": dict(row, basis="rhe"), "scope": "external-we1-only"})["ok"]



@pytest.mark.parametrize("tech", ["cv", "lsv", "it", "cp"])
def test_geometry_on_we1_from_review_to_record(api, monkeypatch, tmp_path, tech):
    from tools.verify.acquisition.we1_editor import design

    if tech == "cp":
        row = design("density")
    else:
        base = test_we1_plan.design(tech)
        base.update(ref=dict(kind="total", offset=".3"), area="2")
        row = dict(base, basis="rhe", fields=rebase(base, "rhe"))
    audit = compile_operating_plan(row)
    raw = audit["operationalPlan"]
    assert not raw["area"] and raw.get("currentBasis", "absolute") == "absolute"
    if tech == "cp":
        assert [float(raw["fields"][k]) for k in ("current", "anodic", "el", "eh")] == [-.3, .2, -.5, .5]
    wire, _, _ = test_we1_plan.substitute(monkeypatch, raw)
    offer = review(api, row)
    assert not wire.sent and offer["coordinateAudit"] == audit
    reply = start(api, offer)
    api._session.thread.join(6)
    assert call(api, "poll")["state"] == "complete"
    [(name, (kind, x, y, _))], settings, state = sessions.load(tmp_path / reply["record"])
    assert state == "complete" and not wire.steps
    assert settings["plannedDeviceCheck"]["row"] == row
    assert name.metadata["WE1 原始记录"]["designCoordinates"] == audit
    if tech == "cp":
        assert name.source["方案设定电流密度 / (mA/cm²)"] == pytest.approx(name.source["设定电流 / mA"] / 2)
    else:
        assert name.source["方案折算电流密度 / (mA/cm²)"] == pytest.approx(y * 500)
    if kind in ("E", "V"):
        assert name.source["方案折算电位 / V vs. RHE"] == pytest.approx((x if kind == "E" else y) + .3)


def test_reject_density_after_real_current_conversion(api):
    from tools.verify.acquisition.we1_editor import design

    for area in ("", "0", "-1", "nan", "12"):
        row = dict(design("density"), area=area)
        assert not api.call("instrumentPlanReview", {"row": row, "scope": "external-we1-only"})["ok"]
