from copy import deepcopy
import io
import sqlite3
import time

import numpy as np
import pytest
from openpyxl import load_workbook

from voltlab.desktop.app import Api
from voltlab.workflow.pipeline import prepare
from voltlab.formats.dataio import TraceName
from voltlab.workflow import sessions
from voltlab.workflow import worklist as wl
from voltlab.reporting.worklist_report import export
from tests.experiments.test_station import setup_row


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setattr(sessions, "home", lambda: tmp_path)
    a = Api()
    x = np.arange(1200) * 0.0005
    y = -2.0e-5 * np.exp(-0.5 * ((x - 0.3) / 0.033) ** 2)
    for j, scan in enumerate([50, 10, 20, 20]):
        name = TraceName("file" + str(j) + ".bin")
        name.technique = "CV"
        name.metadata = {"扫速 / mV s⁻¹": scan}
        name.scan = scan
        name.source = {"供检查的列": x * 2}
        a._add([(name, ("E", x.copy(), y.copy(), None))])
    n = TraceName("time.bin")
    n.technique = "i-t"
    a._add([(n, ("t", np.arange(1.0, 201.0), np.linspace(-0.02, -0.01, 200), None))])
    yield a
    if a._session:
        a._session.close()


def plan(v=50, name="CV"):
    row = setup_row("cv")
    row["fields"]["v"] = str(v)
    return dict(row, name=name)


def test_suggestions(api):
    rows = [plan(20), plan(10), plan(50), setup_row("it")]
    assert [v["selected"] for v in wl.propose(rows, api._items)["choices"]] == [None, 1, 0, 4]
    assert [v["selected"] for v in wl.propose(rows, api._items, True)["choices"]] == [2, 1, 0, 4]
    assert wl.propose([plan(20, "File3")], api._items)["choices"][0]["selected"] == 3
    assert not wl.compatible(setup_row("ocp"), api._items[0])


def spec():
    a = setup_row("it")
    a["fields"]["charge"] = "1"
    return dict(
        title="group",
        rows=[plan(), a],
        bindings=[dict(id=0, sample="=bad", mode="autopeak"), dict(id=4, sample="t", mode="raw")],
    )


def begin(api, p):
    group = api._dispatch("batchReview", p)
    key = group["key"]
    api._dispatch("batchConfirm", dict(key=key, ack=True))
    return key


def next_step(api, key, seconds=0):
    return api._dispatch("batchNext", dict(key=key, seconds=seconds))


def test_no_output_on_invalid_or_unconfirmed(api, tmp_path):
    j = spec()
    j["bindings"][0]["id"] = 4
    with pytest.raises(ValueError, match="第 1 项"):
        begin(api, j)
    assert not list(tmp_path.iterdir())
    j["bindings"][0]["id"] = 1
    g = api._dispatch("batchReview", j)
    assert "扫速" in g["steps"][0]["warnings"][0]
    with pytest.raises(ValueError):
        api._dispatch("batchConfirm", dict(key=g["key"]))
    assert not list(tmp_path.iterdir())
    j["bindings"][1]["mode"] = "window"
    with pytest.raises(ValueError, match="区间"):
        begin(api, j)
    j["bindings"][1].update(fromX=3, toX=38)
    assert begin(api, j)


def test_process_restore_and_summarize(api):
    key = begin(api, spec())
    assert next_step(api, key)["done"] == 1
    assert next_step(api, key)["state"] == "complete"
    group = wl.load(key)
    a, b = group["steps"]
    assert "Ep" in a["note"] and b["check"]["point"] > 2
    assert wl.index()[0]["done"] == 2
    items, settings, state = wl.prior(group, a)
    assert state == "complete" and settings["batch"]["step"] == 1 and settings["sample"] == "=bad"
    np.testing.assert_equal(items[0][0].source["供检查的列"], api._items[0][1][1] * 2)
    content = export(group, "xlsx", prepare)
    book = load_workbook(io.BytesIO(content))
    assert book["实验序列"]["B2"].data_type == "s"
    assert book["实验序列"]["N3"].value == b["check"]["point"]
    assert book["峰与区间"].max_row >= 2
    assert book["实验与分析条件"]["H2"].value == pytest.approx(float(settings["shift"]))
    assert export(group, "pdf", prepare).startswith(b"%PDF")
    with sqlite3.connect(wl.record_path(a)) as db:
        db.execute("update chunks set crc=1")
    with pytest.raises(ValueError, match="校验"):
        export(wl.load(key), "xlsx", prepare)


def test_resume_uses_unchanged_data_and_retains_original(api):
    key = begin(api, spec())
    next_step(api, key)
    next_step(api, key, 10)
    r = api._dispatch("batchStop", dict(key=key))
    assert r["state"] == "stopped"
    group = wl.load(key)
    first, second = group["steps"]
    assert first["state"] == "complete" and second["state"] == "stopped"
    saved = wl.record_path(first).read_bytes()
    assert wl.reopen(key, api._items)["bindings"][0]["id"] == 4
    api._items[4][1][1][1] += 1
    assert wl.reopen(key, api._items)["bindings"][0]["id"] is None
    api._items[4][1][1][1] -= 1
    remaining = wl.reopen(key, api._items)
    assert len(remaining["bindings"]) == 1
    key2 = begin(api, dict(remaining, parent=key))
    assert next_step(api, key2)["state"] == "complete"
    merged = wl.load(key2)
    a, b = merged["steps"]
    assert a["origin"] == key and wl.record_path(a).read_bytes() == saved
    assert wl.record_path(second).exists() and wl.record_path(second) != wl.record_path(b)
    book = load_workbook(io.BytesIO(export(merged, "xlsx", prepare)))
    assert book["实验序列"].max_row == 3
    assert wl.load(key)["state"] == "stopped"
    assert wl.index()[0]["count"] == 2


def test_live_changes_preserve_metadata(api):
    key = begin(api, spec())
    step = next_step(api, key, 20)
    o = deepcopy(step["settings"])
    o.pop("batch")
    o.pop("conditionsFrom")
    o.pop("sample")
    o["mode"] = "raw"
    api._dispatch("configureLive", {"o": o})
    end = time.monotonic() + 3.0
    while api._session.snapshot()[1]["points"] < 2:
        assert time.monotonic() < end
        time.sleep(0.01)
    api._dispatch("pin", dict(note="my note"))
    state = api._dispatch("batchStop", dict(key=key))
    assert state["state"] == "stopped"
    group = wl.load(key)
    recorded = group["steps"][0]
    items, settings, st = wl.prior(group, recorded)
    assert st == "stopped" and settings["mode"] == "raw"
    assert settings["sample"] == "=bad" and settings["conditionsFrom"]["name"] == "CV"
    assert settings["batch"]["step"] == 1
    assert sessions.timeline(wl.record_path(recorded))[0]["note"] == "my note"
    assert len(items[0][1][1]) < 1200


def test_duplicate_warning_and_input_replacement(api):
    j = spec()
    j["rows"] = []
    j["defaults"] = dict(ref={"kind": "total", "offset": ".2"})
    j["bindings"][1].update(id=0, basis="rhe")
    key = begin(api, j)
    group = wl.load(key)
    assert "同一数据" in group["steps"][1]["warnings"][0]
    assert group["steps"][1]["settings"]["shift"] == "0"
    api._items[0][0].metadata["扫速 / mV s⁻¹"] = 140
    with pytest.raises(ValueError, match="源已变化"):
        next_step(api, key)
    assert api._dispatch("batchStop", dict(key=key))["done"] == 0
    with pytest.raises(ValueError, match="没有已完成"):
        export(wl.load(key), "xlsx", prepare)


@pytest.mark.parametrize("key", ["..", "/a/b", "a.b", "g" * 32, "x" * 31, "", 1, None])
def test_invalid_index(key):
    with pytest.raises(ValueError):
        wl.location(key)


def test_missing_record_is_not_a_complete_step(api):
    key = begin(api, spec())
    for _ in range(2):
        next_step(api, key)
    path = wl.record_path(wl.load(key)["steps"][0])
    path.unlink()
    group = wl.load(key)
    assert group["state"] == "incomplete" and group["steps"][0]["state"] == "missing"
    assert len(wl.reopen(key, api._items)["bindings"]) == 1
    group["steps"][1]["file"] = "../x.vlt"
    with pytest.raises(ValueError):
        wl.prior(group, group["steps"][1])


def test_graph_sequence_reopen(api):
    from tests.analysis.test_graphs import sample

    api._add([sample("rp"), sample("wave")])
    p = dict(
        title="special",
        bindings=[
            dict(id=5, sample="p", mode="rp", basis="rhe", graphWidth="45", area=".2"),
            dict(id=6, sample="w", mode="wave", basis="rhe", graphLow="-.12", graphHigh=".12"),
        ],
    )
    key = begin(api, p)
    assert next_step(api, key)["done"] == 1
    pending = wl.reopen(key, api._items)["bindings"]
    assert pending[-1]["mode"] == "wave" and pending[-1]["graphHigh"] == ".12"
    assert next_step(api, key)["state"] == "complete"
    group = wl.load(key)
    a, b = group["steps"]
    assert a["settings"]["graphWidth"] == "45"
    assert b["settings"]["graphHigh"] == ".12"
    content = export(group, "xlsx", prepare)
    wb = load_workbook(io.BytesIO(content))
    assert "Rp / Ω cm²" in [c.value for c in wb["峰与区间"][1]]
    assert "Ew / V" in [c.value for c in wb["峰与区间"][1]]
    assert export(group, "pdf", prepare).startswith(b"%PDF")
