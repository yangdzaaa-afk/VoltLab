"""Live analysis drafts are never implicit SQLite revisions."""

from copy import deepcopy

import numpy as np

from tests.desktop import test_capture as capture_tests
from tests.workflow import test_live as live
from tests.workflow import test_streaming as streams
from voltlab.acquisition.rx_capture import pulse_demo
from voltlab.acquisition.source import Source
from voltlab.desktop.app import Api
from voltlab.workflow import live_snapshot, sessions
from voltlab.workflow.streaming import Stream

desk = capture_tests.desk


def test_replay_unsaved_draft_is_visible_but_disk_stays_original(tmp_path, monkeypatch):
    monkeypatch.setattr(sessions, "home", lambda: tmp_path)
    api = Api()
    item = live.sample()
    api._add([item])
    initial = dict(mode="raw", limit=100, paper={})
    name = api._dispatch("begin", dict(ids=[0], o=initial, seconds=8))
    run = api._session
    path = tmp_path / name
    try:
        live.until(lambda: run.counts[0] > 10)
        api._dispatch("pause", True)
        frame = api._dispatch("poll", -1)
        config = dict(initial, recipe=[dict(op="multiply", value=3)])
        assert api._dispatch("configureLive", dict(o=config))["revision"] == 1
        changed = api._dispatch("poll", dict(points=frame["points"], revision=frame["revision"]))
        assert changed["draft"] and not changed["savePending"] and changed["saved"] == 0
        np.testing.assert_allclose(
            changed["frame"][3][0][1], frame["frame"][3][0][1] * 3, rtol=2e-15, atol=0
        )
        # Raw writer is still active; no analysis revision or pending save.
        assert run.pending == [] and [r["seq"] for r in sessions.timeline(path)] == [0]
        before = changed["points"]
        api._dispatch("pause", False)
        live.until(lambda: run.counts[0] > before)
        info = api._dispatch("end", None)
        assert info["draftOptions"]["recipe"] == config["recipe"] and info["draft"]
        restored, options, state = sessions.load(path)
        assert state == "stopped" and len(restored[0][1][1]) > before
        assert not options.get("recipe") and [r["seq"] for r in sessions.timeline(path)] == [0]
        np.testing.assert_array_equal(restored[0][1][2], item[1][2][: len(restored[0][1][1])])
    finally:
        run.close()


def test_explicit_pin_durable_even_if_later_drafts_replace_it(desk, tmp_path, monkeypatch):
    path, remainder, start = capture_tests.setup_file(desk, tmp_path, monkeypatch, 65)
    call, wait = capture_tests.call, capture_tests.wait
    record = sessions.home() / start["record"]
    first = wait(desk, lambda s: s["points"] == 28 and s["capture"]["waiting"])
    options = start["options"]
    call(desk, "pause", True)
    r = call(desk, "configureLive", dict(o=dict(options, recipe=[dict(op="multiply", value=2)])))
    assert r["revision"] == 1
    changed = call(desk, "poll")
    assert changed["revision"] == 1 and changed["draft"] and changed["saved"] == 0
    assert not changed["savePending"] and [r["seq"] for r in sessions.timeline(record)] == [0]
    # Several temporary revisions cannot create holes or phantom saves.
    r = call(desk, "configureLive", dict(o=dict(options, recipe=[dict(op="multiply", value=3)])))
    assert r["revision"] == 2
    mark = call(desk, "pin", dict(note="confirm x3"))
    assert mark == 1
    settled = wait(desk, lambda s: s["saved"] == mark)
    assert not settled["draft"] and not settled["savePending"]
    assert [r["seq"] for r in sessions.timeline(record)] == [1, 0]
    # A later unsaved edit must display while recording continuously, yet
    # leave the explicit pin's parameters and full raw acquisition on disk.
    call(desk, "configureLive", dict(o=dict(options, recipe=[dict(op="multiply", value=9)])))
    pending = call(desk, "poll")
    assert pending["draft"] and pending["saved"] == mark
    with path.open("ab") as fp:
        fp.write(remainder)
    call(desk, "pause", False)
    final = wait(desk, lambda s: s["state"] == "complete")
    assert final["record"] == first["record"] and final["points"] == 1000
    assert final["draft"] and final["library"]["options"]["recipe"][0]["value"] == 9
    restored, saved, status = sessions.load(record)
    assert status == "complete" and len(restored[0][1][1]) == 1000
    assert saved["recipe"][0]["value"] == 3
    mark_data, mark_options, state = sessions.load(record, mark, True)
    assert state == "bookmark" and len(mark_data[0][1][1]) == 28
    assert mark_options == saved
    raw = desk._items[final["library"]["ids"][0]][1]
    np.testing.assert_array_equal(restored[0][1][2], raw[2])
    assert [r["seq"] for r in sessions.timeline(record)] == [mark, 0]


def test_switching_display_channel_is_not_implicit_archive_edit(tmp_path):
    data = pulse_demo()
    offset = streams.head_size(data) + 250
    path = tmp_path / "pulse.vlrx"
    path.write_bytes(data[:offset])
    run = Stream(Source(path), dict(mode="raw"), follow=True, folder=tmp_path)
    run.start()
    try:
        first = streams.wait(run, lambda s: s["points"] > 2 and s["capture"]["waiting"])
        assert run.channel == 0 and first["capture"]["channels"] > 1
        display_revision = run.change(deepcopy(run.settings), channel=1, persist=False)
        items, info = run.snapshot()
        assert info["revision"] == display_revision and info["capture"]["channel"] == 1
        assert info["draft"] and info["saved"] == 0
        assert [r["seq"] for r in sessions.timeline(run.path)] == [0]
        assert items[0][0].metadata["通道"] == run.items[1][0].metadata["通道"]
        # Explicit stage export preserves the visible channel among all
        # committed raw channels, but not the transient analysis draft.
        run.change(dict(run.settings, recipe=[dict(op="multiply", value=7)]), persist=False)
        snapshot = live_snapshot.capture(run, run.path.name, source_kind="capture")
        stage = tmp_path / "阶段.vlt"
        receipt = snapshot.save(stage)
        saved, opts, state = sessions.load(stage)
        assert state == "incomplete" and opts["capture"]["channel"] == 1
        assert opts["mode"] == "raw" and not opts["recipe"]
        assert len(saved) == first["capture"]["channels"]
        assert all(len(d[1]) == first["points"] for _, d in saved)
        assert receipt["counts"] == [first["points"]] * len(saved)
        assert len(sessions.timeline(run.path)) == 1
        # Appending the remaining file cannot silently archive the switched view.
        with path.open("ab") as fp:
            fp.write(data[offset:])
        final = streams.wait(run, lambda s: s["state"] == "complete")
        assert final["draft"] and final["capture"]["channel"] == 1
        all_items, o, state = sessions.load(run.path)
        assert state == "complete" and o["capture"]["channel"] == 0
        assert len(all_items) == first["capture"]["channels"]
        assert all(len(d[1]) == final["points"] for _, d in all_items)
    finally:
        run.close()
