"""In-window editing uses the units in the plot, but records file coordinates."""

import io
import json

import numpy as np
import pytest
from openpyxl import load_workbook

from voltlab.analysis.processing import derive
from voltlab.desktop.app import Api
from voltlab.formats.dataio import TraceName
from voltlab.reporting.workbook import book
from voltlab.workflow import sessions
from voltlab.workflow.pipeline import prepare


def curve(kind="E", gain=1e-6):
    name = TraceName("sample")
    x = np.arange(5) * 0.01
    if kind == "E":
        x = np.r_[x[:-1], x[::-1]]
        name.technique = "CV"
    y = np.arange(1, len(x) + 1) * gain
    return name, (kind, x, y, 1000 - x if kind == "Z" else None)


def request(op="replace", **settings):
    return dict(
        ids=[0],
        operation=op,
        o=dict(mode="raw", basis="raw", ref=dict(kind="total", offset=0.6), **settings),
    )


def test_preview_segments_and_token_lifetime():
    api = Api()
    api._add([curve()])
    p = request()
    first = api._dispatch("pointPreview", p)
    assert (first["start"], first["end"], first["segments"]) == (1, 4, 2)
    assert first["labels"] == ("Potential (V vs. RHE)", "Current (µA)")
    assert first["gain"] == 1e6 and first["offset"] == 0
    assert first["selected"]["xy"] == [0.6, 1.0]
    assert first["selected"]["previous"] is None
    q = dict(token=first["token"], x=0.62)
    point = api._dispatch("pointSelection", q)
    assert point["index"] == 3 and point["value"] == 3e-6
    json.dumps(first, allow_nan=False)
    second = api._dispatch("pointPreview", dict(p, index=7))
    assert (second["start"], second["end"], second["part"]) == (5, 9, 2)
    assert second["selected"]["index"] == 7
    with pytest.raises(ValueError, match="更新"):
        api._dispatch("pointSelection", q)
    api._dispatch("pointClose", q)
    q.update(token=second["token"])
    point = api._dispatch("pointSelection", q)
    assert point["index"] == 7
    assert point["xy"] == pytest.approx([0.62, 7])
    assert point["previous"] == pytest.approx([0.63, 6])
    with pytest.raises(ValueError):
        api._dispatch("pointSelection", dict(token=q["token"], index=3))
    api._dispatch("pointClose", q)
    with pytest.raises(ValueError, match="更新"):
        api._dispatch("pointSelection", q)


@pytest.mark.parametrize("reverse", [False, True])
def test_voltage_preserves_original_coordinates_and_direction(tmp_path, reverse):
    api = Api()
    items = [curve("V", 0.01)]
    api._add(items)
    p = request(paper=dict(yOrder="reverse" if reverse else "normal"))
    view = api._dispatch("pointPreview", p)
    assert view["labels"] == ("Time (s)", "Potential (V vs. RHE)")
    assert view["offset"] == 0.6 and view["gain"] == 1
    marker = api._dispatch("pointSelection", dict(token=view["token"], index=2, delta=-40, height=300))
    assert marker["xy"] == pytest.approx([0.01, 0.62])
    assert (marker["new"] < marker["value"]) == reverse
    step = dict(
        op="replace",
        index="2",
        x=marker["x"],
        before=marker["value"],
        value=str(marker["new"]),
        kind="V",
        segment=1,
        unit="V",
        trace="sample",
        note="=1+1",
    )
    opts = dict(p["o"], recipe=[step])
    assert api._dispatch("checkRecipe", dict(p, o=opts)) == 1
    session = sessions.Session(items, opts, 1, folder=tmp_path)
    session.save_analysis()
    raw, restored, state = sessions.load(session.path)
    assert state == "complete" and restored["recipe"] == [step]
    np.testing.assert_array_equal(raw[0][1][2], items[0][1][2])
    assert raw[0][1][2][1] == 0.02
    result = prepare(raw, restored)
    assert result[1][0][2][1] == marker["new"] + 0.6
    changed = prepare(raw, dict(restored, ref=dict(kind="total", offset=-0.3)))
    assert changed[1][0][2][1] == marker["new"] - 0.3
    wb = load_workbook(io.BytesIO(book(result, raw, restored)), read_only=True)
    try:
        cells = list(wb["单点修改"].rows)[1]
        assert [c.value for c in cells[:7]] == [1, "sample", 1, 2, 0.01, "V", 0.02]
        assert cells[7].value == pytest.approx(marker["new"])
        assert cells[-1].data_type == "s" and cells[-1].value == "'=1+1"
    finally:
        wb.close()


@pytest.mark.parametrize(
    "kind, factor, label",
    [
        ("C", 1e-6, "Charge (µC)"),
        ("t", 1e-3, "Current (mA)"),
        ("U", 1, "Voltage (V)"),
        ("Q", 1, "Δf (Hz)"),
        ("ZT", 1, "Z (Ω)"),
    ],
)
def test_preview_units_follow_processed_data(kind, factor, label):
    api = Api()
    api._add([curve(kind, factor)])
    p = request(recipe=[dict(op="multiply", value=2)])
    result = api._dispatch("pointPreview", p)
    assert result["labels"][1] == label
    assert result["selected"]["value"] == 2 * factor
    assert result["selected"]["xy"] == [0.0, 2.0] and result["gain"] == 1 / factor


def test_impedance_and_invalid_editor_requests():
    api = Api()
    api._add([curve("Z", 1), curve("Z", 2)])
    with pytest.raises(ValueError, match="复阻抗"):
        api._dispatch("pointPreview", request())
    with pytest.raises(ValueError, match="一条"):
        api._dispatch("pointPreview", dict(request(), ids=[0, 1]))
    with pytest.raises(ValueError, match="完整"):
        api._dispatch("pointPreview", request("snip", limit=25))
    view = api._dispatch("pointPreview", dict(request("snip"), ids=[0, 1], trace=1))
    assert view["selected"]["xy"] == [1.0, 2.0] and view["labels"] == ("Point", "|Z| (Ω)")
    with pytest.raises(ValueError, match="裁剪"):
        api._dispatch("pointSelection", dict(token=view["token"], delta=2, height=100))


def test_legacy_point_without_explicit_index_can_be_exported():
    items = [curve("t", 1)]
    o = dict(mode="raw", recipe=[dict(op="replace", value=11)])
    assert derive(items, o)[0][1][2][0] == 11
    wb = load_workbook(io.BytesIO(book(prepare(items, o), items, o)), read_only=True)
    try:
        entries = list(wb["单点修改"].values)
        assert entries[1][3] == 1 and entries[1][7] == 11
    finally:
        wb.close()


@pytest.mark.parametrize("kind", ["E", "V", "ZE"])
def test_point_preview_matches_raw_or_rhe_axis_without_changing_file_point(kind):
    api = Api()
    api._add([curve(kind)])
    for basis, expected_label, offset in [
        ("original", "Potential (V, raw ref)", 0),
        ("raw", "Potential (V vs. RHE)", 0.6),
        ("rhe", "Potential (V vs. RHE)", 0),
    ]:
        p = request()
        p["index"] = 2
        p["o"]["basis"] = basis
        view = api._dispatch("pointPreview", p)
        assert view["labels"][1 if kind == "V" else 0] == expected_label
        point = view["selected"]
        assert point["index"] == 2
        assert point["x"] == pytest.approx(0.01)
        assert point["value"] == pytest.approx(2e-6)
        if kind == "V":
            assert point["xy"][1] == pytest.approx(2e-6 + offset)
        else:
            assert point["xy"][0] == pytest.approx(0.01 + offset)
