import sqlite3

import numpy as np
import pytest

from voltlab.desktop.app import Api
from voltlab.experiments.station import validate
from voltlab.formats.dataio import TraceName
from voltlab.workflow import sessions
from voltlab.workflow.pipeline import prepare


def test_analysis_snapshot_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setattr(sessions, "home", lambda: tmp_path)
    api = Api()
    n = TraceName("one.bin")
    n.technique = "CV"
    n.scan = 20
    x = np.array([0.1, 0.2, 0.3, 0.2, 0.1])
    api._add([(n, ("E", x, x * 0.0001, None))])
    o = dict(
        ref=dict(kind="total", offset=".6"),
        basis="raw",
        mode="raw",
        area="2",
        r="100",
        paper={"layout": "single"},
        conditionsFrom={"name": "plan1"},
    )
    p = dict(ids=[0], o=o)
    before = prepare(api._items, o)[1][0]
    name = api._dispatch("snapshot", p)
    info = api._dispatch("recordings", None)[0]
    assert (info["plan"], info["source"], info["state"]) == ("plan1", "analysis", "complete")
    api._dispatch("clear", None)
    (data, ids), opts, state = api._dispatch("restore", name)
    assert data[0][3:] == (20, "CV") and ids == [0]
    assert opts == o and state == "complete"
    after = prepare(api._items, opts)[1][0]
    for i in [1, 2]:
        np.testing.assert_array_equal(before[i], after[i])
    np.testing.assert_array_equal(api._items[0][1][1], x)
    o["limit"] = 80
    with pytest.raises(ValueError):
        api._dispatch("snapshot", p)


def test_spectrum_damaged_chunk(tmp_path):
    t = np.arange(1.0, 8.0)
    run = sessions.Session([("imp", ("Z", t, t, t))], {}, 1, tmp_path)
    run.save_analysis()
    with sqlite3.connect(run.path) as db:
        db.execute("update chunks set pos=1")
    db.close()
    with pytest.raises(ValueError, match="不连续"):
        sessions.load(run.path)


def test_saved_legacy_record(tmp_path):
    t = np.arange(1.0, 8.0)
    run = sessions.Session([("test", ("t", t, t, None))], {}, 1, tmp_path)
    run.save_analysis()
    with sqlite3.connect(run.path) as db:
        db.execute("update run set meta=?", ('[["test",null,"t",7,2]]',))
    db.close()
    result, _, _ = sessions.load(run.path)
    assert result[0][0].technique is None


def test_unknown_or_corrupt_history(tmp_path, monkeypatch):
    monkeypatch.setattr(sessions, "home", lambda: tmp_path)
    (tmp_path / "bad.vlt").write_bytes(b"not a database")
    assert Api()._dispatch("recordings", None)[0]["state"] == "unavailable"


def test_forbid_cv_tools_on_pulse_data():
    n = TraceName("dpv.bin")
    n.technique = "DPV"
    t = np.array([0.1, 0.2, 0.3])
    for o in [dict(cycle="1"), dict(mode="cap"), dict(mode="tafel")]:
        with pytest.raises(ValueError):
            prepare([(n, ("E", t, t, None))], o)


def test_no_disconnected_tafel_fit():
    x = np.array([0.0, 0.1, 0.3, 0.12, 0.17])
    with pytest.raises(ValueError, match="多段"):
        prepare(
            [("sample", ("E", x, 1 + x, None))], dict(area="1", mode="tafel", low="0", high=".2", eq="0")
        )


def test_area_in_plan():
    with pytest.raises(ValueError, match="面积"):
        validate([dict(fields={}, area="0", name="a")])


def test_linked_peak_limit_seen_in_live_window_and_export():
    import io

    from openpyxl import load_workbook

    from voltlab.reporting.preview import frame
    from voltlab.reporting.workbook import book

    n = TraceName("same.bin")
    n.technique = "CV"
    n.scan = 200
    n.metadata = {"扫速 / mV s⁻¹": 200}
    x = np.arange(1200) * 0.0005
    y = -2.0e-5 * np.exp(-0.5 * ((x - 0.3) / 0.033) ** 2)
    data = [(n, ("E", x, y, None))]
    o = dict(
        mode="autopeak",
        peakShape="gaussian",
        basis="raw",
        ref={"kind": "total", "offset": ".1"},
        conditionsFrom={
            "name": "check",
            "basis": "raw",
            "tech": "cv",
            "fields": {"v": 50},
            "macro": {"limit": {"mode": "above", "value": 1.0e-5}},
        },
    )
    result = prepare(data, o)
    picture = frame(result, o)
    checks = picture[-1]["checks"]
    assert len(checks) == 2
    assert "200 mV/s" in checks[0] and "50 mV/s" in checks[0]
    assert "首次达限" in checks[1] and checks[1] not in picture[1]
    assert checks[1] in result[2]
    before = prepare([(n, ("E", x[:400], y[:400], None))], o, True)
    assert "当前记录未达限" in before.checks[1]
    assert "首次达限" not in " ".join(before[2])
    wb = load_workbook(io.BytesIO(book(result, data, o)), read_only=True)
    try:
        assert checks[1] in [row[0] for row in wb["分析记录"].values]
    finally:
        wb.close()
