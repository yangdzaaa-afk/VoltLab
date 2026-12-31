"""Daily sample preparation follows the same validated editor coordinates."""

import json

import pytest

from voltlab.experiments.methods import FIELDS, METHODS
from voltlab.experiments.operating_plan import compile_operating_plan
from voltlab.experiments.sample_preparation import prepare_sample_summary
from voltlab.experiments.station import program


def row(method, **fields):
    values = {k: FIELDS[k][1] for k in METHODS[method][1]}
    values.update(fields)
    return dict(
        version=2,
        name="sample",
        tech=method,
        basis="rhe",
        ref={"kind": "total", "offset": 0.8},
        area="0.25",
        fields=values,
    )


def prep(plan):
    return prepare_sample_summary(compile_operating_plan(plan), program(plan))


@pytest.mark.parametrize(
    "up,segments,end", [("p", 3, 0.2), ("n", 3, -0.2), ("p", 2, -0.2), ("n", 2, 0.2)]
)
def test_cv_final_vertex_uses_direction_and_segment_count(up, segments, end):
    plan = row("cv", ei=".8", el=".6", eh="1", pn=up, cl=str(segments), v="50", si="1", endE="")
    result = prep(plan)
    assert result["startV"] == 0 and result["endV"] == end
    assert result["sampleCount"] == 200 + (segments - 1) * 400
    assert result["intervalS"] == 0.02
    assert result["actualHardwareCountVerified"] is False
    assert prep(json.loads(json.dumps(plan))) == result


def test_reverse_lsv_and_area_do_not_shift_rate_or_step():
    plan = row("lsv", ei="1", ef=".6", v="50", si="1", qt="2")
    result = prep(plan)
    assert (result["startV"], result["endV"]) == (0.2, -0.2)
    assert result["direction"] == "decreasing"
    assert (result["sampleCount"], result["acquisitionDurationS"], result["durationS"]) == (400, 8, 10)
    assert result["scanRateVPerS"] == 0.05 and result["stepV"] == 0.001
    assert prep(dict(plan, area="")) == result


def test_it_charge_time_cutoff_is_a_nominal_target_not_hardware_confirmation():
    plan = row("it", ei=".5", duration="60", dt=".1", qt="2", charge="1.5")
    result = prep(plan)
    assert result["setpointV"] == -0.3
    assert result["sampleCount"] == 600 and result["durationS"] == 62
    assert result["cutoff"] == dict(
        timeS=60, chargeC=1.5, firstConditionTarget=True, verifiedHardwareStop=False
    )
    plan["fields"]["charge"] = ""
    assert prep(plan)["cutoff"]["chargeC"] is None


def test_cv_explicit_last_vertex_and_zoom_preserve_nominal_timing():
    plan = row("cv", ei=".8", el=".6", eh="1", pn="p", cl="2", endE=".75", qt="3")
    result = prep(plan)
    assert result["endV"] == -0.05
    assert result["sampleCount"] == 450
    assert prep(dict(plan, detail="zoom")) == result
