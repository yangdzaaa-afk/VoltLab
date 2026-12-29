"""Test the same public commands as the incoming signal tool. Never open a device."""

import time

import numpy as np
import pytest

from voltlab.acquisition.examples import demo
from voltlab.acquisition.framing import HEADER, MAGIC
from voltlab.data.reference import reference
from voltlab.desktop import dialogs
from voltlab.desktop.app import Api
from voltlab.experiments.methods import CODES, GROUPS
from voltlab.formats.chi_archive import NUMBER
from voltlab.workflow import sessions


@pytest.fixture
def desk(monkeypatch, tmp_path):
    monkeypatch.setattr(sessions, "home", lambda: tmp_path / "history")
    api = Api()
    yield api
    if api._session:
        api._session.close()


def call(api, command, p=None):
    result = api.call(command, p)
    assert result["ok"], (command, result)
    return result["value"]


def parameters(api, source, channel=0, **kw):
    descriptor = call(api, "captureInspect", dict(source=source))
    settings = dict(
        ref=dict(kind="ag3", ph=9, temp=27),
        basis="rhe",
        currentSign="anodic",
        area=0.25,
        conditionsFrom={"name": "old"},
        r=76,
        cycle=2,
        recipe=[dict(op="reverse")],
        paper=dict(annotations=[dict(text="old")], width="1.2"),
    )
    return dict(token=descriptor["token"], seconds=0, options=settings, channel=channel, **kw)


def wait(api, condition):
    until = time.monotonic() + 6
    while time.monotonic() < until:
        info = call(api, "poll")
        assert not info["error"], info["error"]
        if condition(info):
            return info
        time.sleep(0.04)
    pytest.fail("Timed out waiting for input")


@pytest.mark.parametrize(
    "source,channel,points,curves,complete",
    [
        ("whole", 0, 1000, 1, True),
        ("truncated", 0, 750, 1, False),
        ("swv", 2, 240, 3, True),
        ("imp", 0, 51, 1, True),
    ],
)
def test_preview_archive_and_restore(desk, source, channel, points, curves, complete):
    call(desk, "receiveTest", "whole")
    options = parameters(desk, source, channel, mode="autopeak" if source != "imp" else "raw")
    assert len(desk._items) == 1
    assert not sessions.home().exists()
    start = call(desk, "captureStart", options)
    assert start["ids"] == [1 + channel] and len(start["files"]) == 1 + curves
    assert start["files"][1][2] == 0 and len(desk._items) == 1
    assert start["options"]["currentSign"] == "record" and start["options"]["basis"] == "raw"
    assert not {"recipe", "r", "cycle", "conditionsFrom"} & start["options"].keys()
    assert "annotations" not in start["options"]["paper"]
    if source == "swv":
        assert float(start["options"]["shift"]) == reference(options["options"]["ref"])
    for action in (
        "clear",
        "retrieve",
        "examples",
        "watch",
        "open",
        "begin",
        "batchResume",
        "captureStart",
    ):
        assert "结束离线接收" in desk.call(action, None)["error"]
    info = wait(desk, lambda s: s["state"] != "running")
    assert info["points"] == points and info["state"] == ("complete" if complete else "stopped")
    assert "frame" in info and "waiting" not in info
    current = info["library"]
    assert current["ids"] == start["ids"] and len(desk._items) == curves + 1
    assert [line[2] for line in current["files"]] == [1000] + [points] * curves
    for action in ("end", "poll"):
        assert call(desk, action)["library"]["ids"] == start["ids"]
        assert len(desk._items) == curves + 1
    (record,) = call(desk, "recordings")
    assert record["source"] == "capture" and record["count"] == curves
    (all_files, ids), restored, state = call(desk, "restore", record["file"])
    assert ids == [1 + curves + channel] and state == info["state"] and len(all_files) == 1 + 2 * curves
    assert restored["capture"]["channel"] == channel
    for i in range(curves):
        for before, after in zip(desk._items[i + 1][1], desk._items[i + curves + 1][1], strict=True):
            np.testing.assert_array_equal(before, after)


def test_menu_matches_method_list():
    assert [k for rows in GROUPS.values() for k, _, _ in rows]
    assert {CODES.get(k, k.upper()) for rows in GROUPS.values() for k, _, _ in rows} == set(NUMBER)


@pytest.mark.parametrize("method", NUMBER)
def test_method_sample_through_live_preview_and_history(desk, method):
    source = "method/" + method
    descriptor = call(desk, "captureInspect", dict(source=source))
    assert descriptor["origin"] == "synthetic" and descriptor["method"] == method
    last = len(descriptor["channels"]) - 1
    settings = parameters(desk, source, last, mode="raw")
    start = call(desk, "captureStart", settings)
    info = wait(desk, lambda s: s["state"] != "running")
    assert info["state"] == "complete" and info["points"] == descriptor["planned"]
    assert "frame" in info and len(desk._items) == last + 1
    if descriptor["channels"][last]["kind"] in ("E", "V", "ZE"):
        assert float(start["options"]["shift"]) == reference(settings["options"]["ref"])
    (record,) = call(desk, "recordings")
    (_, ids), restored, state = call(desk, "restore", record["file"])
    assert state == "complete" and ids == [2 * last + 1]
    assert restored["capture"]["origin"] == "synthetic" and restored["capture"]["method"] == method
    for (name, before), (_, after) in zip(desk._items[: last + 1], desk._items[last + 1 :], strict=True):
        assert name.metadata["设备结束"] == "没有设备确认"
        for x, y in zip(before, after, strict=True):
            np.testing.assert_array_equal(x, y)
    if method in ("LSV", "CV"):
        _, x, y, _ = desk._items[0][1]
        np.testing.assert_allclose(y, x / 1000, atol=3.85e-8, rtol=0)
    if method == "OCPT":
        _, x, y, _ = desk._items[0][1]
        np.testing.assert_allclose(y, 0.215 - 0.03 * np.exp(-np.linspace(0, 6, len(x))), atol=3.85e-5)


def setup_file(desk, tmp_path, monkeypatch, extra=0):
    raw = demo()
    at = len(MAGIC) + HEADER.size + HEADER.unpack_from(raw, len(MAGIC))[0] + extra
    path = tmp_path / "追加接收.vlrx"
    path.write_bytes(raw[:at])
    monkeypatch.setattr(dialogs, "open_file", lambda *_: path)
    config = parameters(desk, "file", follow=True)
    return path, raw[at:], call(desk, "captureStart", config)


def test_follow_save_mode_changes_and_restore_prefix(desk, tmp_path, monkeypatch):
    path, remainder, start = setup_file(desk, tmp_path, monkeypatch, 65)
    info = wait(desk, lambda s: s["points"] == 28 and s["capture"]["waiting"])
    assert "library" not in info and not desk._items
    payload = dict(ids=start["ids"], o=dict(start["options"], mode="autopeak", capture={"channel": 13}))
    call(desk, "pause", True)
    revision = call(desk, "configureLive", payload)
    assert revision["revision"] == 1
    assert call(desk, "checkRecipe", payload) == 1
    mark = call(desk, "pin", dict(note="等待后续输入"))
    wait(desk, lambda s: s["saved"] == mark)
    with path.open("ab") as fp:
        fp.write(remainder)
    assert call(desk, "poll")["points"] == 28
    call(desk, "pause", False)
    info = wait(desk, lambda s: s["state"] == "complete")
    assert info["points"] == 1000 and info["library"]["options"]["mode"] == "autopeak"
    (_, ids), o, state = call(desk, "restore", dict(file=info["record"], revision=mark, cut=True))
    assert ids == [1] and state == "bookmark" and o["capture"]["channel"] == 0
    assert len(desk._items[1][1][1]) == 28


def test_no_empty_trace_or_stale_input(desk, tmp_path, monkeypatch):
    stale = parameters(desk, "swv")
    fresh = parameters(desk, "imp", mode="autopeak")
    assert "来源已变化" in desk.call("captureStart", stale)["error"]
    assert "不支持" in desk.call("captureStart", fresh)["error"]
    setup_file(desk, tmp_path, monkeypatch)
    assert "完整点" in desk.call("configureLive", {"o": {}})["error"]
    info = call(desk, "end")
    assert not info["library"]["ids"] and not desk._items and not call(desk, "recordings")
    assert "未生成记录" in info["capture"]["issue"]
    call(desk, "clear")


def test_overflow_history_is_local_to_the_interval_and_export(desk):
    import io

    from openpyxl import load_workbook

    from voltlab.reporting.workbook import book
    from voltlab.workflow.pipeline import portion, prepare

    call(desk, "receiveTest", "truncated")
    original = desk._items[0][0]
    options = dict(mode="autopeak", paper={})
    early = portion(desk._items, 40)
    assert early[0][0].metadata["有效点数"] == 300
    assert len(early[0][0].source["溢出标志"]) == 300
    assert early[0][0].metadata["溢出点数"] == 0
    assert "恢复提示" not in early[0][0].metadata
    assert "片段" not in early[0][0]
    assert not prepare(early, options).checks
    later = portion(desk._items, 50)
    (warning,) = prepare(later, options).checks
    assert "量程溢出 1 点" in warning and "第 351 点" in warning
    assert (original.metadata["溢出点数"], len(original.source["溢出标志"])) == (1, 750)
    result = prepare(desk._items, options)
    assert "接收中断" in result.checks[1]
    data = book(result, desk._items, options)
    workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    try:
        summary = [row[0] for row in workbook["分析记录"].values]
        assert set(result.checks).issubset(summary)
    finally:
        workbook.close()


@pytest.mark.parametrize("tech", ["istep", "cpcr"])
@pytest.mark.parametrize("origin", ["drive", "driveLimit"])
def test_current_design_through_stream_and_history(desk, tech, origin):
    from tests.experiments.test_station import setup_row

    row = setup_row(tech)
    description = call(desk, "captureInspect", dict(source=origin, row=row))
    assert description["planned"] == 100 and description["origin"] == "synthetic"
    options = dict(
        token=description["token"],
        seconds=0,
        options=dict(ref=row["ref"], area=""),
        channel=0,
        mode="raw",
    )
    call(desk, "captureStart", options)
    info = wait(desk, lambda s: s["state"] != "running")
    trip = origin == "driveLimit"
    assert info["points"] == (66 if trip else 100)
    assert info["state"] == ("stopped" if trip else "complete")
    assert ("越过上限" in info["capture"]["issue"]) == trip
    (record,) = call(desk, "recordings")
    call(desk, "restore", record["file"])
    (name, (_, x, y, _)), (copy, (_, xx, yy, _)) = desk._items
    np.testing.assert_array_equal(x, xx)
    np.testing.assert_array_equal(y, yy)
    assert copy.metadata == (dict(name.metadata, 已记录点数=66) if trip else name.metadata)
    assert ("越限读数" in copy.metadata) == trip
    assert "设定电流 / mA" in copy.source
    for key, values in name.source.items():
        np.testing.assert_array_equal(values, copy.source[key])


@pytest.mark.parametrize("method,mode", [("ftacv", "fourier"), ("hmv", "raw")])
def test_modulation_stream_and_persisted_raw(desk, method, mode):
    from tests.experiments.test_station import setup_row

    row = setup_row(method)
    descriptor = call(desk, "captureInspect", dict(source="modulation", row=row))
    signal = descriptor["channels"][0].get("fourier")
    if method == "ftacv":
        assert signal["bands"] == 6 and signal["points"] == 32
    else:
        assert not signal
    settings = dict(
        token=descriptor["token"],
        seconds=0,
        channel=0,
        options=dict(ref=row["ref"], area=""),
        mode=mode,
        ftView="all",
    )
    call(desk, "captureStart", settings)
    info = wait(desk, lambda s: s["state"] != "running")
    assert info["state"] == "complete" and info["points"] == descriptor["planned"]
    if method == "ftacv":
        assert len(info["frame"][-1]["harmonics"]["orders"]) == 6
        assert info["library"]["options"]["ftView"] == "all"
    (record,) = call(desk, "recordings")
    (_, ids), o, _ = call(desk, "restore", record["file"])
    first, (_, x, y, _) = desk._items[0]
    second, (_, xx, yy, _) = desk._items[ids[0]]
    np.testing.assert_array_equal(x, xx)
    np.testing.assert_array_equal(y, yy)
    assert first.metadata == second.metadata and o["mode"] == mode
    if method == "ftacv":
        assert o["ftView"] == "all" and second.metadata["每周期点数"] == 32


@pytest.mark.parametrize("method", ["ca", "cc", "step", "ssf"])
def test_step_design_roundtrip_and_recalculation(desk, method):
    from copy import deepcopy

    from tests.experiments.test_station import setup_row
    from voltlab.workflow.pipeline import prepare

    row = dict(setup_row(method), version=2, area="0.07", name="样品二")
    if method == "step":
        row["fields"].update(steps="0.1:1.0,0:0,0.2:2.0", cycles="3")
    original = deepcopy(row)
    d = call(desk, "captureInspect", dict(source="stages", row=row))
    assert "模拟电路" in d["stageNote"] and "样品二" in d["title"]
    # Edits after inspection must not silently change a prepared program.
    row["ref"] = dict(kind="total", offset=0.4)
    row["fields"]["ei"] = "0.8"
    start = call(
        desk,
        "captureStart",
        dict(
            token=d["token"],
            seconds=0,
            channel=0,
            mode="raw",
            options=dict(ref=row["ref"], area="12", stageTail="50"),
        ),
    )
    assert start["options"]["conditionsFrom"] == original
    assert start["options"]["area"] == "0.07"
    assert start["options"]["ref"] == original["ref"]
    assert start["files"][0][-1] == {"trial": True}
    info = wait(desk, lambda s: s["state"] != "running")
    assert info["points"] == d["planned"] and info["state"] == "complete"
    stage = info["frame"][-1]["stages"]
    assert stage["tailPercent"] == 50 and stage["complete"] == stage["groups"]
    (record,) = call(desk, "recordings")
    (files, ids), restored, state = call(desk, "restore", record["file"])
    assert state == "complete" and files[ids[0]][-1] == {"trial": True}
    assert restored["conditionsFrom"] == original
    [metadata] = call(desk, "metadata", ids)
    assert metadata["试读方案"] == original
    [plan] = call(desk, "queue", [metadata["试读方案"]])
    assert plan["samples"] == d["planned"]
    original_name = desk._items[0][0]
    restored_item = desk._items[ids[0]]
    for k, v in original_name.source.items():
        np.testing.assert_array_equal(restored_item[0].source[k], v)
    report = prepare([restored_item], restored)
    assert report.stages["tailPercent"] == 50 and report.stages["complete"] == stage["complete"]
    for a, b in zip(stage["rows"], report.stages["rows"], strict=True):
        assert all(a[k] == value for k, value in b.items())
