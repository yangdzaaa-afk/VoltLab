"""Current-control previews should match the checked plan, without instrument access."""

import pytest

from tests.experiments.test_profiles import plan
from tests.experiments.test_station import setup_row
from voltlab.experiments.station import program, upgrade_plan, validate
from voltlab.workflow.projects import _draft


def test_interval_increase_and_skipped_step_preserve_row_numbers():
    row = setup_row("istep")
    row["fields"].update(dt=0.002, currents="1:0.003,10:10,-3:1.002")
    del row["fields"]["clockPolicy"]  # Prior version used a reduced history window.
    p = program(row)
    assert p["samples"] == 2750 and p["duration"] == 11
    assert list(p["x"]) == [0, 10, 10, 11]
    assert list(p["y"]) == [10, 10, -3, -3]
    assert [item[0] for item in p["phases"]] == ["阶跃 2", "阶跃 3"]
    assert dict(p["recording"])["预计间隔"] == "4 ms"
    assert "已跳过" in p["warnings"][1] and "取整" in p["warnings"][2]


def test_multiple_ranges_are_explicit():
    assert plan("istep", currents="0:2")["warnings"]
    p = plan("istep", currents="0:2", dt=0.0001, controlRange="separate")
    assert not p["warnings"] and p["samples"] == 20000
    p = plan("istep", currents="1e-8:1,100:1")
    assert "分辨率" in str(p["warnings"])
    p = plan("istep", currents="1e-8:1,100:1", controlRange="separate")
    assert not p["warnings"]
    with pytest.raises(ValueError, match="电流量程"):
        plan("istep", controlRange="x")


def test_cp_holds_and_unknown_termination_are_distinct():
    p = plan("cp", segments=4, lowT=0.2, highT=0.3)
    assert p["samples"] is None and p["duration"] is None
    assert len(p["gaps"]) == 4 and p["gaps"][-1][-1] == pytest.approx(41)
    signals = dict(p["recording"])
    assert signals["恒流段"] == "电位 · 400 点" and signals["限位保持"] == "电流 · 10 点"
    p = plan("cp", segments=3, lowT=1, highT=2, switch="potential")
    assert all("点" not in s for _, s in p["recording"])
    p = plan("cp", segments=3, dt=0.001, cathTime=80.003)
    assert p["samples"] == 85002
    assert p["duration"] == pytest.approx(170.004)
    assert p["x"][-1] == pytest.approx(p["duration"])
    assert dict(p["recording"])["预计间隔"] == "2 ms"


def test_fast_cp_uses_shared_range_without_overwriting_the_draft():
    r = setup_row("cp")
    r["fields"].update(dt=0.0002, segments=2, controlRange="separate")
    p = program(r)
    assert p["warnings"] and dict(p["recording"])["电流量程"] == "共用"
    assert r["fields"]["controlRange"] == "separate"


@pytest.mark.parametrize(
    "k, fields",
    [
        ("cp", {"segments": 65536}),
        ("cp", {"current": 400}),
        ("cpcr", {"current": 1, "final": 2, "rate": 10}),
        ("istep", {"dt": 0.0010005}),
        ("psa", {"current": 350}),
    ],
)
def test_design_does_not_claim_a_verified_clock_outside_supported_range(k, fields):
    d = plan(k, **fields)
    assert d["warnings"] and dict(d["recording"]) == {"时序": "尚未核对"}


def test_ramp_counts_terminal_sample_and_psa_does_not_promise_a_count():
    p = plan("cpcr", current=-2, final=2, rate=0.1, dt=0.0001)
    assert p["samples"] == 50000 and p["duration"] == 40
    assert dict(p["recording"])["预计间隔"] == "800 µs"
    p = plan("psa", deposit=0)
    assert p["duration"] is p["samples"] is None
    assert "沉积" not in dict(p["recording"])


@pytest.mark.parametrize("k", ("cp", "istep"))
def test_older_projects_and_drafts_load_without_silently_accepting_other_fields(k):
    row = setup_row(k)
    row.update(version=2, area="", ref=dict(kind="ags", ph="7", temp="25", offset=""))
    del row["fields"]["controlRange"]
    _draft(row)
    upgraded = upgrade_plan(row)
    assert upgraded["fields"]["controlRange"] == "shared"
    assert "controlRange" not in row["fields"]
    assert validate([row]) == validate([upgraded])
    del row["fields"]["dt"]
    with pytest.raises(ValueError, match="草稿"):
        _draft(row)


def test_duration_threshold_uses_entry_before_rounding():
    # A 1.2 ms step is accepted, even if a single complete interval is only 0.9 ms.
    d = plan("istep", dt=0.0009, currents="1:.0012,-1:.0009")
    assert d["samples"] == 1 and d["duration"] == pytest.approx(0.0009)
    assert list(d["y"]) == [1, 1]


def test_istep_numerical_design_uses_native_memory_and_extended_seconds():
    p = plan("istep", dt=0.002, currents="1:0.004,10:10,-3:1.002")
    assert p["samples"] == 5503
    assert dict(p["recording"])["预计间隔"] == "2 ms"
    p = plan("istep", currents="1:100000,-1:100000", dt=1, clockPolicy="native")
    assert p["samples"] == 100000 and p["duration"] == 200000
    assert dict(p["recording"])["预计间隔"] == "2 s"
    with pytest.raises(ValueError, match="100000"):
        plan("istep", currents="1:100001", dt=1)
    with pytest.raises(ValueError, match="采样间隔策略"):
        plan("istep", clockPolicy="x")
