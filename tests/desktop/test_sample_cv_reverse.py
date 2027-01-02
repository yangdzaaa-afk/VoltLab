"""Request turns in the live ordinary-sample queue, with synthetic ADC bytes only."""

from copy import deepcopy
from threading import Event
from types import SimpleNamespace

import numpy as np
import pytest

from tests.desktop import test_sample_sequence as replay
from tests.desktop.test_device_sequence import api as api
from tests.desktop.test_device_sequence import confirmed, finished, next_, ok
from tests.desktop.test_sample_scan import peer, scan
from tests.desktop.test_sample_sequence import sample as sample
from voltlab.acquisition.decoders.adc import sweep
from voltlab.experiments import cv_reverse, sample_route
from voltlab.workflow import sample_bytes, sequence_receipt, sessions, worklist
from voltlab.workflow.prefix import quality_notes


def test_original_menu_and_point_budget():
    f = dict(v="500", cl="2")
    spec = SimpleNamespace(method="CV", mode=2, step=0.001, length=30)
    assert cv_reverse.available(spec, f)
    assert not cv_reverse.available(spec, dict(f, v="500.001"))
    assert not cv_reverse.available(spec, dict(f, v="501"))
    assert not cv_reverse.available(spec, dict(f, endE="0"))
    for method, mode, step in (("LSV", 2, 0.001), ("CV", 3, 0.001), ("CV", 0, 0.001), ("CV", 2, 0.0001)):
        other = SimpleNamespace(method=method, mode=mode, step=step)
        assert not cv_reverse.available(other, f)
    assert cv_reverse.available(SimpleNamespace(method="CV", mode=6, step=0.0001), dict(f, v="3"))
    axis = sweep(spec, 0.0, -0.01, 0.01, True)
    turn = cv_reverse.Control(axis, f)
    # No write before the first point or after crossing to the next leg.
    with pytest.raises(ValueError):
        turn.request(0, 1)
    for _ in range(9):
        next(axis)
    turn.request(0, 1)
    next(axis)
    assert not turn.boundary(None, 10, lambda: False)
    assert turn.status(True)["state"] == "late"
    next(axis)
    with pytest.raises(ValueError):
        turn.request(1, 1)


def test_repeated_turns_and_crash_prefix():
    axis = sweep(SimpleNamespace(method="CV", mode=4, step=0.001, length=50), 0.0, -0.01, 0.01, True)
    turn = cv_reverse.Control(axis, dict(cl="3"))
    sent = []
    port = SimpleNamespace(write=lambda pkt: sent.append(pkt) or len(pkt), in_waiting=0)
    x = []
    for point in axis:
        x.append(round(point * 1000))
        if len(x) in (3, 7):
            turn.request(len(sent), len(sent) + 1)
        if turn.boundary(port, len(x), lambda: False):
            break
    assert sent == [b"\x12", b"\x12"]
    assert x == [0, 1, 2, 3, 4, 3, 2, 1, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10]
    assert turn.end == len(x)
    note = turn.coordinate_source()
    assert "反扫 2 次" in note and "第 7 点后发令" in note and "第 8 点后接收队列为空" in note
    for prefix in (3, 4, 7, 8, len(x)):
        assert cv_reverse.verify_events(turn.record(prefix), prefix) == {
            n: i for n, i in [(4, 1), (8, 2)] if n <= prefix
        }


def test_interrupted_turn_does_not_leak_future_status_or_infer_a_vertex():
    event = dict(requested=3, segment=1, state="interrupted", sentAfter=4, command="12", queuedBytes=[2])
    for count, phase in ((3, "queued"), (4, "draining"), (5, "draining"), (6, "interrupted")):
        visible = cv_reverse.prefix_events([event], count)
        assert visible[0]["state"] == phase
        assert cv_reverse.verify_events(visible, count) == {}
        assert ("未确认换向" in cv_reverse.coordinate_source(visible)) == (phase != "queued")
    assert event["state"] == "interrupted" and event["queuedBytes"] == [2]


def test_manual_turn_must_not_cross_automatic_vertex_while_draining():
    axis = sweep(SimpleNamespace(method="CV", mode=4, step=0.001, length=30), 0.0, -0.01, 0.01, True)
    turn = cv_reverse.Control(axis, dict(cl="2"))
    port = SimpleNamespace(write=len, in_waiting=1)
    for _ in range(8):
        next(axis)
    turn.request(0, 1)
    for _ in range(3):
        turn.boundary(port, axis.count, lambda: False)
        next(axis)
    with pytest.raises(IOError, match="重叠"):
        turn.boundary(port, axis.count, lambda: False)
    assert turn.applied == 0 and turn.end is None


def gate(monkeypatch, *, queued=False, fault=None):
    ready, release = Event(), Event()
    sent = []

    def setup(row, ignored):
        binding = peer(row, "trip" if fault == "trip" else None)
        wire = binding.wire
        original, write = wire.read, wire.write
        group = sample_route.resolve(row)[0].reads

        def read(size):
            if getattr(wire, "streaming", False) and not wire.data:
                if wire.index == (2 if fault == "trip" else 3) * group:
                    ready.set()
                    assert release.wait(3)
                if queued and sent and wire.index == 5 * group - 1:
                    # One complete, already buffered display point behind the
                    # compulsory post-command window.
                    wire.data.extend(b"".join(wire.words[wire.index : 6 * group]))
                    wire.index = 6 * group
            return original(size)

        def output(pkt):
            if pkt == b"\x12":
                assert wire.streaming and not wire.data
                sent.append(wire.index)
                return 0 if fault == "write" else 1
            return write(pkt)

        wire.read, wire.write = read, output
        return binding

    monkeypatch.setattr(replay, "peer", setup)
    return ready, release, sent


@pytest.mark.parametrize("aux,auto,queued", [(False, False, False), (True, True, True)])
def test_reverse_stream(api, sample, monkeypatch, aux, auto, queued):
    wires, rows = sample
    rows[0] = scan("cv", auto)
    rows[0]["fields"]["aux"] = "on" if aux else "off"
    ready, release, sent = gate(monkeypatch, queued=queued)
    group = ok(api, "deviceQueueReview", dict(title="turn", samples=rows))
    permit = confirmed(api, group)
    launch = next_(api, permit)
    try:
        assert ready.wait(5), (api._session.error, api._session.trace.get("series"))
        edit = dict(record=launch["record"], revision=0, segment=1)
        assert not api.call("manualReverse", dict(edit, record="prior.vlt"))["ok"]
        assert not api.call("manualReverse", dict(edit, segment=2))["ok"]
        assert ok(api, "manualReverse", edit)["state"] == "queued"
        assert not api.call("manualReverse", edit)["ok"]
        assert not sent
    finally:
        release.set()
    info, result = finished(api, permit, launch)
    assert not result["error"] and result["state"] == "stopped", (info.get("error"), result)
    assert len(wires) == 1 and wires[0].at == len(wires[0].events)
    assert not api.call("deviceQueueAdvance", permit)["ok"]
    assert not api.call("manualReverse", edit)["ok"]
    group = worklist.load(group["key"])
    first = group["steps"][0]
    items, _, state = sequence_receipt.inspect(group, first, worklist.record_path(first))
    name, (_, x, _, _) = items[0]
    assert state == "stopped" and group["steps"][1]["state"] == "pending"
    record = name.metadata[cv_reverse.FIELD]
    n = 6 if queued else 5
    assert sent == [8]
    assert record == [
        dict(
            requested=3,
            segment=1,
            state="inferred",
            sentAfter=4,
            command="12",
            queuedBytes=[20, 0] if queued else [0],
            appliedAfter=n,
        )
    ]
    assert len(x) == info["capture"]["manualReverse"]["end"] < name.metadata["计划点数"]
    note = name.metadata["坐标来源"]
    assert "第 4 点后发令" in note and f"第 {n} 点后接收队列为空" in note
    assert "未逐点测量端子电位" in note and "末段电位可能偏移" in note
    assert np.argmax(x[: n + 3]) == n
    assert any("主机推算反扫" in v for v in quality_notes(name))
    assert name.source["扫描段号"][n - 1 : n + 1].tolist() == [1, 2]
    np.testing.assert_allclose(name.source["方案折算电位 / V vs. RHE"], x + 0.300247)
    for bad in (dict(command="11"), dict(appliedAfter=n - 1), dict(queuedBytes=[2])):
        copied = deepcopy(items)
        meta = copied[0][0].metadata
        meta[cv_reverse.FIELD][0].update(bad)
        meta["样品采集核查"]["series"]["manual_reverse"][0].update(bad)
        with pytest.raises(ValueError, match="反扫"):
            sample_bytes.verify(copied)


def test_cv_bookmarks_and_live_commit_keep_only_visible_turns(api, sample, monkeypatch):
    import sqlite3
    from contextlib import closing
    from time import monotonic, sleep

    rows = sample[1]
    rows[0] = scan("cv")
    ready, release, _ = gate(monkeypatch, queued=True)
    permit = confirmed(api, ok(api, "deviceQueueReview", dict(title="turn", samples=rows)))
    launch = next_(api, permit)
    run = api._session
    try:
        assert ready.wait(5)
        ok(api, "manualReverse", dict(record=launch["record"], revision=0, segment=1))
    finally:
        release.set()
    until = monotonic() + 5
    while run.counts[0] < 7 and run.thread.is_alive() and monotonic() < until:
        sleep(0.01)
    live, _ = run.snapshot()
    _, result = finished(api, permit, launch)
    assert not result["error"] and result["state"] == "stopped"
    assert live and "主机推算反扫" in live[0][0].metadata["坐标来源"]
    with closing(sqlite3.connect(run.path)) as db, db:
        options = db.execute("select settings from run").fetchone()[0]
        for count in (2, 4, 5, 7):
            db.execute(
                "insert into revisions values(?,?,?,?,?)",
                sessions.revision_row(count, [count], options, "prefix"),
            )
    before = run.path.read_bytes()
    for count in (2, 4, 5, 7):
        items, _, state = sessions.load(run.path, count, cut=True)
        name, (_, x, _, _) = items[0]
        meta = name.metadata
        assert state == "bookmark" and len(x) == meta["有效点数"] == count
        assert meta["接收状态"] == "标记时刻"
        assert (
            not {sample_bytes.FIELD, "样品采集核查", "停止阶段", "退出序列", "端口关闭", "采集退出"}
            & meta.keys()
        )
        if count == 2:
            assert cv_reverse.FIELD not in meta and "反扫" not in meta["坐标来源"]
        elif count < 6:
            (pending,) = meta[cv_reverse.FIELD]
            assert pending["state"] == "draining" and "appliedAfter" not in pending
            assert pending["queuedBytes"] == ([8] if count == 5 else [])
            assert "未确认换向" in meta["坐标来源"]
        else:
            assert meta[cv_reverse.FIELD][0]["appliedAfter"] == 6
            assert "主机推算反扫" in meta["坐标来源"] and "未逐点测量" in meta["坐标来源"]
    full, _, state = sessions.load(run.path)
    assert state == "stopped" and full[0][0].metadata[cv_reverse.FIELD][0]["appliedAfter"] == 6
    assert sample_bytes.FIELD in full[0][0].metadata and run.path.read_bytes() == before


@pytest.mark.parametrize("fault", ["trip", "write", "stop"])
def test_stop_before_or_during_reverse(api, sample, monkeypatch, fault):
    wires, rows = sample
    rows[0] = scan("cv")
    ready, release, sent = gate(monkeypatch, fault=fault)
    permit = confirmed(api, ok(api, "deviceQueueReview", dict(title="turn", samples=rows)))
    launch = next_(api, permit)
    try:
        assert ready.wait(5), api._session.error
        ok(api, "manualReverse", dict(record=launch["record"], revision=0, segment=1))
        if fault == "stop":
            api._session.request_stop()
    finally:
        release.set()
    info, result = finished(api, permit, launch)
    assert len(wires) == 1 and wires[0].at == len(wires[0].events)
    assert result["state"] == "stopped"
    assert sent == ([8] if fault == "write" else [])
    if fault == "stop":
        assert not result["error"], result
    else:
        assert ("电流" if fault == "trip" else "未完整写入") in info["error"]
