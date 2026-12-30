"""Selected analysis conditions must be explicit and source-bound."""

import shutil
import subprocess
from copy import deepcopy
from pathlib import Path

import numpy as np
import pytest

from voltlab.data import TraceName
from voltlab.data.conditions import analysis_defaults, comparison
from voltlab.workflow.pipeline import prepare


def curve(name, settings=None, kind="E"):
    n = TraceName(name)
    n.technique = "LSV"
    n.metadata = {} if settings is None else {"测量条件": deepcopy(settings)}
    return n, (kind, np.array([-0.2, -0.1, 0.0]), np.array([0.002, 0.003, 0.005]), None)


def ref(offset="0.8"):
    return dict(kind="total", offset=offset)


def known(offset="0.8", area="0.5"):
    return dict(basis="raw", ref=ref(offset), area=area)


def settings(**kw):
    # Simulates stale UI parameters that happened to remain from another run.
    return dict(
        dict(
            mode="raw",
            basis="raw",
            ref=ref("0.7"),
            area="2",
            paper={"unit": "mA"},
            conditionMode="recorded",
        ),
        **kw,
    )


def test_unrelated_sample_conditions_never_reused_on_unknown_import():
    item = curve("old CHI")
    original = deepcopy(item)
    o = settings()
    labels, rows, notes = prepare([item], o)
    assert o["basis"] == "original" and o["shift"] == "" and o["area"] == "" and "ref" not in o
    assert labels == ("Potential (V, raw ref)", "Current (mA)")
    np.testing.assert_array_equal(rows[0][1], original[1][1])
    np.testing.assert_allclose(rows[0][2], original[1][2] * 1000)
    assert any("缺失的参比" in n for n in notes)
    assert any("未记录的电极面积" in n for n in notes)
    np.testing.assert_array_equal(item[1][1], original[1][1])
    assert item[0].metadata == {}


def test_complete_matching_native_conditions_default_rhe_and_density():
    items = [curve("one", known()), curve("two", known("0.8", 0.5))]
    d = analysis_defaults(items)
    assert not d["warnings"] and d["settings"]["basis"] == "raw"
    assert d["settings"]["area"] == "0.5"
    assert comparison(items)["plot"] == d
    o = settings()
    labels, rows, _ = prepare(items, o)
    assert labels == ("Potential (V vs. RHE)", "Current density (mA cm⁻²)")
    assert o["shift"] == "0.8" and o["area"] == "0.5"
    for (_, (_, x, y, _)), (_, xx, yy, _) in zip(items, rows, strict=True):
        np.testing.assert_allclose(xx, x + 0.8)
        np.testing.assert_allclose(yy, y * 1000 / 0.5)
    assert items[0][0].metadata["测量条件"] == known()


@pytest.mark.parametrize(
    "other",
    [None, known("0.7", 2), {"basis": "rhe", "area": "2"}],
)
def test_mixed_or_missing_conditions_never_fake_one_scale(other):
    items = [curve("one", known()), curve("other", other)]
    o = settings()
    labels, rows, notes = prepare(items, o)
    assert labels == ("Potential (V, source scales)", "Current (mA)")
    assert o["shift"] == "" and o["area"] == ""
    assert any("叠图不代表" in n for n in notes)
    for (_, (_, x, y, _)), (_, xx, yy, _) in zip(items, rows, strict=True):
        np.testing.assert_array_equal(xx, x)
        np.testing.assert_allclose(yy, y * 1000)
    with pytest.raises(ValueError, match="不能确认一致"):
        prepare(items, settings(mode="tafel"))


def test_explicit_common_conditions_can_fill_missing_but_not_conflicting_values():
    items = [curve("one", known()), curve("unknown")]
    o = settings(conditionMode="confirmed", ref=ref(), area="0.5")
    labels, rows, notes = prepare(items, o)
    assert labels == ("Potential (V vs. RHE)", "Current density (mA cm⁻²)")
    assert any("未被补写" in n for n in notes)
    assert items[1][0].metadata == {}
    with pytest.raises(ValueError, match="参比偏移"):
        prepare(
            [curve("a", known()), curve("b", known("0.7"))],
            settings(conditionMode="confirmed", ref=ref(), area="0.5"),
        )
    with pytest.raises(ValueError, match="电极面积不同"):
        prepare(
            [curve("a", known()), curve("b", known(area=1))],
            settings(conditionMode="confirmed", ref=ref(), area="0.5"),
        )
    with pytest.raises(ValueError, match="不能再次换算"):
        prepare(
            [curve("a", known()), curve("b", {"basis": "rhe", "area": 0.5})],
            settings(conditionMode="confirmed", ref=ref(), area="0.5"),
        )


def test_reference_and_area_defaults_are_independent():
    items = [curve("a", {"basis": "rhe", "area": "0.5"}), curve("b", {"basis": "rhe"})]
    o = settings()
    labels, rows, _ = prepare(items, o)
    assert labels == ("Potential (V vs. RHE)", "Current (mA)")
    assert o["shift"] == "0"
    np.testing.assert_array_equal(rows[0][1], items[0][1][1])
    items = [curve("a", {"basis": "original", "area": "0.5"}), curve("b", {"area": 0.5})]
    o = settings()
    labels, _, _ = prepare(items, o)
    assert labels == ("Potential (V, source scales)", "Current density (mA cm⁻²)")


def test_legacy_explicit_script_options_not_reinterpreted():
    o = settings()
    del o["conditionMode"]
    labels, rows, _ = prepare([curve("script")], o)
    assert labels == ("Potential (V vs. RHE)", "Current density (mA cm⁻²)")
    np.testing.assert_allclose(rows[0][1], [-0.2 + 0.7, -0.1 + 0.7, 0.7])


def test_frontend_selection_and_plan_conditions_are_independent():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is optional; Windows WebView validation covers the complete interface")
    root = Path(__file__).resolve().parents[2]
    test = root / "tests" / "workflow" / "overlay_conditions.js"
    subprocess.run([node, str(test), str(root)], check=True)


def test_project_roundtrip_keeps_analysis_separate_from_measurement_draft(tmp_path):
    from tests.fixtures.projects import state
    from voltlab.workflow import projects

    items = [curve("analysis a"), curve("analysis b")]
    s = state(2)
    s["analysisConditions"] = [
        [
            "0,1",
            dict(
                ref=dict(kind="total", ph="", temp="", offset=".8"),
                area="0.5",
                basis="raw",
                conditionMode="confirmed",
            ),
        ]
    ]
    path = tmp_path / "overlay.vlproj"
    projects.save(path, items, s)
    loaded, reopened, _ = projects.load(path)
    assert reopened["analysisConditions"] == s["analysisConditions"]
    assert reopened["draft"] == s["draft"] and reopened["draft"]["area"] != "0.5"
    assert all(not n.metadata for n, _ in loaded)
    broken = deepcopy(s)
    broken["analysisConditions"][0][0] = "0,2"
    with pytest.raises(ValueError, match="曲线"):
        projects.review(items, broken)


def test_total_offset_does_not_require_unused_ph_or_temperature():
    item = curve(
        "recorded total offset",
        dict(basis="raw", area="0.5", ref={"kind": "total", "offset": 0.8, "ph": None, "temp": None}),
    )
    defaults = analysis_defaults([item])
    assert defaults["settings"]["basis"] == "raw"
    assert defaults["settings"]["ref"]["offset"] == 0.8
    assert not defaults["warnings"]
    labels, rows, _ = prepare([item], settings())
    assert labels[0] == "Potential (V vs. RHE)"
    np.testing.assert_allclose(rows[0][1], item[1][1] + 0.8)
