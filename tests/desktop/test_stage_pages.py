"""A short preview never replaces the complete interval table."""

from io import BytesIO

import numpy as np
import pytest
from openpyxl import load_workbook

from tests.acquisition.test_potential_stream import receive, row
from voltlab.desktop.app import Api
from voltlab.reporting.workbook import book
from voltlab.workflow.pipeline import prepare
from voltlab.workflow.stages import statistics


def show(desk, cmd, p):
    response = desk.call(cmd, p)
    assert response["ok"], response
    return response["value"]


def test_frozen_detail_sheet_matches_workbook_after_next_preview():
    entry = row("step", cycles=125, steps="0.1:0.12,0.1:0,0.3:0.17,0.6:0.1", dt=0.05)
    items = receive(entry)
    opts = dict(ref=entry["ref"], mode="raw", stageTail="50", paper={})
    desk = Api()
    desk._items.extend(items)
    p = show(desk, "preview", dict(ids=[0], o=dict(opts, limit=100)))[-1]["stages"]
    assert p["received"] == 375 and p["paged"] and len(p["rows"]) == 6
    first = show(desk, "stagePage", dict(method="STEP", page=0))
    token = first["token"]
    assert first["summary"]["rows"][0]["step"] == 1
    # Simulate the chart changing while a fixed prefix is being inspected.
    show(desk, "preview", dict(ids=[0], o=dict(opts, limit=72, stageTail="10")))
    entries = []
    for index in range(4):
        page = show(desk, "stagePage", dict(token=token, page=index))
        assert page["start"] == len(entries)
        assert page["summary"]["tailPercent"] == 50
        entries.extend(page["summary"]["rows"])
    assert len(entries) == 375
    for page in (True, -1, 4, 1.7):
        assert not desk.call("stagePage", dict(token=token, page=page))["ok"]
    # A new sheet releases the previous snapshot. A late close must leave it alone.
    current = show(desk, "stagePage", dict(method="STEP", page=0))
    assert current["summary"]["received"] == 270
    assert current["summary"]["tailPercent"] == 10
    show(desk, "stageClose", dict(token=token))
    assert not desk.call("stagePage", dict(token=token, page=0))["ok"]
    show(desk, "stagePage", dict(token=current["token"], page=1))
    show(desk, "stageClose", dict(token=current["token"]))
    assert desk._stage_sheet is None

    data = prepare(items, opts)
    assert not data.stages["paged"] and len(data.stages["rows"]) == 375
    for a, b in zip(entries, data.stages["rows"], strict=True):
        assert {k: v for k, v in a.items() if k != "zoomY"} == b
    raw = book(data, items, opts)
    workbook = load_workbook(BytesIO(raw), read_only=True)
    try:
        sheet = workbook["分段响应"]
        saved = list(sheet.iter_rows(min_row=5, values_only=True))
        assert len(saved) == 375
        for line, stage in zip(saved, entries, strict=True):
            assert line[:2] == (stage["cycle"], stage["step"])
            assert line[4:6] == (stage["first"], stage["last"])
            assert line[15] == pytest.approx(stage["charge"])
    finally:
        workbook.close()


def test_cycle_boundary_and_malformed_final_repetition():
    items = receive(row("step", cycles=140, steps="0.1:0.12,0.2:0.25,0.1:0.1", dt=0.05))
    name, (kind, x, y, _) = items[0]
    for i in (1, 2, 3, 7, 8, 9, 10, 11, 12, 16, 17, 18, 19, 20, 299, 301, len(x) - 1, len(x)):
        sample = [(name, (kind, x[:i], y[:i], None))]
        exact = statistics(sample, {})
        short = statistics(sample, {}, preview=True)
        assert short["received"] == len(exact["rows"])
        assert short["complete"] == sum(v["complete"] for v in exact["rows"])
        assert short["rows"] == exact["rows"][-len(short["rows"]) :]
        assert short["rows"][-1]["last"] == i
    for key in ("循环号", "阶跃号", "名义阶跃电位 / V"):
        v = name.source[key].copy()
        name.source[key][-1] += 1
        assert statistics(items, {}, preview=True) is None
        name.source[key] = v
    xx = x.copy()
    xx[-1] += 0.00001
    assert statistics([(name, (kind, xx, y, None))], {}, preview=True) is None
    assert np.all(np.diff(x) > 0)
