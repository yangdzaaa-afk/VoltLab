"""The charge cutoff is an offline evidence comparison, not an instrument stop."""

import numpy as np
import pytest

from tests.experiments.test_station import setup_row
from voltlab.data import TraceName
from voltlab.experiments.macro_import import parse_macro
from voltlab.experiments.methods import FIELDS, LABELS
from voltlab.experiments.station import program, validate
from voltlab.experiments.thresholds import check_limit
from voltlab.workflow.pipeline import prepare


def plan(charge="965"):
    row = setup_row("it")
    row["fields"].update(charge=charge, duration="86400", dt="2", qt="2")
    return row


def trace(x, y, *, q=None, overflow=None, **meta):
    name = TraceName("synthetic-charge")
    name.technique = "i-t"
    name.metadata = meta
    name.source = {}
    if q is not None:
        name.source["接收累积电量 / C"] = np.asarray(q)
    if overflow is not None:
        name.source["溢出标志"] = np.asarray(overflow)
    return name, ("t", np.asarray(x, dtype=float), np.asarray(y, dtype=float), None)


def test_direct_ui_field_and_plan_describe_upper_limits_not_measured_completion():
    row = plan()
    preview = program(row)
    assert FIELDS["charge"][0] == "累计电量截止 / C"
    assert LABELS["it"]["duration"] == "最长采集时长 / s"
    assert preview["duration"] == 86402  # includes quiet, not actual stop time
    assert preview["samples"] == 43200
    expected = dict(
        chargeC=965.0,
        timeLimitS=86400.0,
        previewMaxDurationS=86402.0,
        previewMaxSamples=43200,
        verifiedHardwareStop=False,
    )
    assert preview["stopCondition"] == expected
    assert validate([row])[0]["stopCondition"] == expected
    assert "|Q| ≥ 965 C" in preview["note"]
    assert "以先出现为目标" in " ".join(preview["notes"])
    assert "未验证" in " ".join(preview["notes"])
    assert "stopCondition" not in program(plan(""))
    be = setup_row("be")
    be["fields"]["charge"] = "100"
    d = program(be)
    assert d["stopCondition"]["timeLimitS"] is None
    assert d["duration"] is None  # BE preview horizon is not a fixed run duration


@pytest.mark.parametrize("value", ["0", 0, "-1", "nan", "inf", "100001", True, False])
def test_direct_invalid_limit_rejected_not_silently_disabled(value):
    with pytest.raises(ValueError):
        program(plan(value))
    n, d = trace([2, 4], [-1, -1], q=[-1, -2])
    with pytest.raises(ValueError, match="累计电量截止"):
        check_limit(n, d, plan(value))
    assert check_limit(n, d, plan("")) is None


@pytest.mark.parametrize("sign", (-1.0, 1.0))
def test_recorded_abs_charge_first_equal_value_is_a_hit_but_not_a_stop(sign):
    n, d = trace([2, 4, 6], [sign] * 3, q=np.array([500, 965, 1200]) * sign)
    before = d[2].copy()
    event = check_limit(n, d, plan())
    assert event["status"] == "reached" and event["quality"] == "recorded"
    assert event["point"] == 2 and event["time"] == 4
    assert event["value"] == 965 * sign and event["hardwareStopConfirmed"] is False
    assert "不代表仪器已自动停止" in event["text"]
    np.testing.assert_array_equal(d[2], before)
    assert len(d[1]) == 3  # retain later readings; don't pretend to truncate


def test_missing_charge_is_visible_and_distinguished_from_not_reached():
    row = plan("5")
    n, d = trace([2, 3, 7], [-1, -1, -1])
    missing = check_limit(n, d, row)
    assert missing["status"] == "unavailable" and "point" not in missing
    assert "无法核对" in missing["text"]
    report = prepare([(n, d)], dict(conditionsFrom=row))
    assert any("无法核对" in s and "累计电量" in s for s in report.checks)
    valid = check_limit(*trace([2, 4, 6], [-1] * 3, q=[-1, -2, -3]), row)
    assert valid["status"] == "not_reached" and valid["lastValue"] == -3
    assert valid["quality"] == "recorded" and "point" not in valid
    assert "记录值未达限" in valid["text"]


def test_incomplete_or_invalid_accumulator_no_false_not_reached():
    n, d = trace([2, 3, 7], [-1, -1, -1], q=[1, 2, float("nan")])
    assert check_limit(n, d, plan("5"))["status"] == "unavailable"
    wrong = check_limit(*trace([2, 3, 7], [-1] * 3, q=["a", "b", "c"]), plan("5"))
    assert wrong["status"] == "unavailable"


def test_current_integration_is_marked_estimated_without_assuming_missing_prefix():
    row = plan("4")
    event = check_limit(*trace([2, 4, 6], [-1] * 3), row)
    assert event["point"] == 2 and event["quality"] == "estimated"
    assert "估算" in event["text"] and event["hardwareStopConfirmed"] is False
    assert check_limit(*trace([4, 6, 8], [-1] * 3), row)["status"] == "unavailable"


@pytest.mark.parametrize(
    "overflow,q,wanted_quality,status",
    [
        ([1, 0, 0], [1, 5, 8], "clipped", "reached"),
        ([0, 0, 1], [1, 5, 8], "recorded", "reached"),
        ([0, 0, 1], [1, 2, 3], "clipped", "not_reached"),
    ],
)
def test_overflow_only_invalidates_evidence_before_hit(overflow, q, wanted_quality, status):
    event = check_limit(*trace([2, 4, 6], [1] * 3, q=q, overflow=overflow), plan("5"))
    assert (event["quality"], event["status"]) == (wanted_quality, status)
    assert ("真实电量不确定" in event["text"]) == (wanted_quality == "clipped")


def test_mismatched_method_does_not_apply_it_stop_rule_to_other_trace():
    n, d = trace([2, 4, 6], [-1] * 3, q=[1, 5, 8])
    n.technique = "CA"
    event = check_limit(n, d, plan("5"))
    assert event["status"] == "unavailable" and "方法" in event["text"]


def test_macro_abortq_and_noabort_have_same_direct_charge_contract():
    raw = b"tech:i-t\nei=-0.8\nsi=1\nst=3600\nabortq=965\nrun\nsave:a\nnoabort\nrun\nsave:b"
    report = parse_macro(raw, "synthetic.txt", {})
    a, b = [e["row"] for e in report["runs"]]
    assert a["fields"]["charge"] == "965" and b["fields"]["charge"] == ""
    assert program(a)["stopCondition"]["chargeC"] == 965
    assert "stopCondition" not in program(b)
