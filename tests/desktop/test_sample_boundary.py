"""Ordinary measurements must work with every diagnostic target unavailable."""

from copy import deepcopy

import pytest

from tests.desktop import sample_impedance_peer, sample_ocp_peer, sample_steps_peer
from tests.desktop.sample_current_peer import experiment, transcript
from tests.desktop.test_sample_route import Replay, call, design
from tests.desktop.test_sample_scan import peer, scan
from voltlab.desktop.app import Api
from voltlab.desktop.controllers import planned_capture, planning
from voltlab.experiments import sample_route


@pytest.fixture
def isolated(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("A sample action queried the diagnostic fixture list")

    monkeypatch.setattr(planned_capture, "_fixture_targets", forbidden)
    monkeypatch.setattr(planning, "waveform", lambda _: {})
    api = Api()
    try:
        yield api
    finally:
        api._shutdown()


@pytest.mark.parametrize(
    "method,auto",
    [(m, "off") for m in sorted(sample_route.METHODS_SUPPORTED)] + [(m, "on") for m in ("acv", "shacv")],
)
def test_review_has_no_fixture_prerequisite(isolated, method, auto):
    if method == "be":
        from tests.desktop import sample_be_peer

        row = sample_be_peer.experiment()
        generator = sample_be_peer.transcript
    elif method == "ecn":
        from tests.desktop import sample_ecn_peer

        row = sample_ecn_peer.experiment()
        generator = sample_ecn_peer.transcript
    elif method == "psa":
        from tests.desktop import sample_psa_peer

        row = sample_psa_peer.experiment()
        generator = sample_psa_peer.transcript
    elif method == "hmv":
        from tests.desktop import sample_hmv_peer

        row = sample_hmv_peer.experiment()
        generator = sample_hmv_peer.transcript
    elif method in ("acv", "shacv", "ftacv"):
        from tests.desktop import sample_sine_peer

        fields = {} if method == "ftacv" else dict(auto=auto)
        row = sample_sine_peer.experiment(method, **fields)
        generator = sample_sine_peer.transcript
    elif method in ("scv", "tafel"):
        from tests.desktop import sample_linear_peer

        row = sample_linear_peer.experiment(method)
        generator = sample_linear_peer.transcript
    elif method == "ocp":
        row = sample_ocp_peer.experiment()
        generator = sample_ocp_peer.transcript
    elif method in ("ca", "cc", "step", "dpv", "npv", "swv", "dnpv", "dpa", "ddpa", "tpa", "ipad", "ssf"):
        row = sample_steps_peer.experiment(method)
        generator = sample_steps_peer.transcript
    elif method in ("eis", "impt", "impe"):
        row = sample_impedance_peer.experiment(method)
        generator = sample_impedance_peer.transcript
    else:
        row = (
            design()
            if method == "it"
            else scan(method)
            if method in ("cv", "lsv")
            else experiment(method)
        )
        generator = {"it": Replay, "cv": peer, "lsv": peer}.get(method, transcript)
    original = deepcopy(row)
    preview = planning.preview_wave(None, None, dict(row, paper={}))["nativeProgram"]
    assert preview["samplePlan"]["matches"] and not preview["sampleAllowed"]
    assert not preview["dispatchable"] and "token" not in preview
    assert call(isolated, "instrumentSampleStatus", {"method": method}) == {
        "supported": True,
        "configured": False,
    }
    request = {"row": row, "scope": "sample"}
    assert not isolated.call("instrumentPlanReview", request)["ok"]
    assert isolated._capture.plan_offer is None
    binding = generator(row, None)
    isolated._capture.sample_binding = binding
    assert call(isolated, "instrumentSampleStatus", {"method": method})["configured"]
    offer = call(isolated, "instrumentPlanReview", request)
    assert offer["scope"] == "sample" and offer["row"] == row == original
    assert offer["program"]["points"] == preview["samplePlan"]["points"]
    assert binding.wire.at == 0


def test_rejected_samples_never_switch_target_or_reuse_previous_token(isolated):
    row = design()
    isolated._capture.sample_binding = binding = Replay(row, None)
    call(isolated, "instrumentPlanReview", {"row": row, "scope": "sample"})
    invalid = deepcopy(row)
    invalid["fields"].update(aux="on", dt="0.005")
    plan = planning.preview_wave(None, None, dict(invalid, paper={}))["nativeProgram"]
    assert not plan["samplePlan"]["matches"] and "同步辅助输入" in plan["samplePlan"]["reason"]
    denied = isolated.call("instrumentPlanReview", {"row": invalid, "scope": "sample"})
    assert not denied["ok"] and "同步辅助输入" in denied["error"]
    assert isolated._capture.plan_offer is None and invalid["fields"]["aux"] == "on"
    assert not call(isolated, "instrumentSampleStatus", {"method": "unknown"})["supported"]
    unsupported = dict(row, tech="unknown")
    assert not isolated.call("instrumentPlanReview", {"row": unsupported, "scope": "sample"})["ok"]
    assert isolated._capture.plan_offer is None and binding.wire.at == 0
