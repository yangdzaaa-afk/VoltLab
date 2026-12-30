"""A phase VLT contains only already published raw samples; saving never stops the stream."""

import json
import shutil
import subprocess
import threading
from pathlib import Path

import numpy as np
import pytest

from tests.desktop import test_capture, test_instrument, test_we1_live
from tests.desktop.test_capture import call, parameters, setup_file, wait
from tests.fixtures.we1 import saved_driver, simulate, synthetic
from voltlab.acquisition import we1_check
from voltlab.acquisition.examples import impedance_demo, pulse_demo
from voltlab.acquisition.framing import HEADER, MAGIC, pack
from voltlab.desktop import dialogs
from voltlab.workflow import sessions
from voltlab.workflow.live_snapshot import STAGE

desk = test_capture.desk
bench = test_instrument.bench
we1_api = test_we1_live.api


def equal_prefix(snapshot, original, counts):
    a, opts, state = sessions.load(snapshot, single_input=True)
    b, _, _ = sessions.load(original, single_input=True)
    assert state == "incomplete"
    assert len(a) == len(b) == len(counts)
    for (name, data), (source, complete), count in zip(a, b, counts, strict=True):
        assert name.technique == source.technique
        assert name.metadata["阶段快照"] is True
        assert name.metadata["快照来源记录"] == original.name
        assert name.metadata["快照已提交点数"] == count
        assert name.metadata["接收状态"] == STAGE
        assert "阶段快照" not in source.metadata
        assert data[0] == complete[0]
        for value, whole in zip(data[1:], complete[1:], strict=True):
            if whole is None:
                assert value is None
            else:
                np.testing.assert_array_equal(value, whole[:count])
        assert name.source.keys() == source.source.keys()
        for key, value in name.source.items():
            np.testing.assert_array_equal(value, source.source[key][:count])
        if getattr(source, "frames", None) is not None:
            assert name.frames == source.frames[:count]
    assert opts["mode"] == "raw" and not opts["recipe"]
    assert sessions.describe(snapshot)["finish"] == STAGE
    assert not sessions.describe(snapshot)["marks"]


def test_snapshot_is_frozen_before_picker_and_does_not_persist_live_drafts(desk, tmp_path, monkeypatch):
    growing, remainder, started = setup_file(desk, tmp_path, monkeypatch, 65)
    wait(desk, lambda s: s["points"] == 28 and s["capture"]["waiting"])
    run = desk._session
    before = dict(started["options"], mode="autopeak", area=0.8)
    draft = call(desk, "configureLive", {"ids": started["ids"], "o": before})
    wait(desk, lambda s: s["revision"] == draft["revision"] and s["draft"])
    original = run.path
    assert run.settings["mode"] == "autopeak" and run.settings["area"] == 0.8
    assert run.saved_revision == 0 and run.published["area"] == started["options"]["area"]
    dest = tmp_path / "阶段.vlt"
    source_before = original.read_bytes()

    def pick(_):
        # This simulates a user taking time in the native save picker.
        assert run.thread.is_alive() and not run.stop.is_set() and original.read_bytes() == source_before
        with growing.open("ab") as fp:
            fp.write(remainder)
        run.thread.join(3)
        assert not run.thread.is_alive() and run.state == "complete", (run.message, run.error, run.counts)
        return dest

    monkeypatch.setattr(dialogs, "select_destination", pick)
    result = call(desk, "snapshotLive", {"record": started["record"]})
    assert result["counts"] == [28] and result["state"] == "incomplete"
    end = call(desk, "poll")
    assert end["state"] == "complete" and end["points"] == 1000
    assert end["record"] == started["record"] and end["library"]["ids"] == started["ids"]
    assert desk._session is run and not run.stop.is_set()
    equal_prefix(dest, original, [28])
    _, opts, _ = sessions.load(dest)
    assert opts["area"] == started["options"]["area"] != before["area"]
    assert sessions.load(original)[1]["mode"] == started["options"]["mode"]
    assert end["draft"] and end["library"]["options"]["mode"] == "autopeak"
    assert len(sessions.timeline(original)) == 1
    assert len(sessions.timeline(dest)) == 1


@pytest.mark.parametrize("after_commit", [False, True])
def test_snapshot_ignores_unpublished_rows_and_never_opens_live_db(
    desk, tmp_path, monkeypatch, after_commit
):
    growing, remainder, started = setup_file(desk, tmp_path, monkeypatch, 65)
    wait(desk, lambda s: s["points"] == 28 and s["capture"]["waiting"])
    run = desk._session
    original = run.path
    source_before = original.read_bytes()
    entering, release = threading.Event(), threading.Event()
    write = sessions.Recorder.write

    def gated(recorder, blocks, *args, **kwargs):
        own = Path(recorder.db.execute("pragma database_list").fetchone()[2])
        if own != original:
            return write(recorder, blocks, *args, **kwargs)
        if after_commit:
            result = write(recorder, blocks, *args, **kwargs)
        entering.set()
        assert release.wait(5)
        return result if after_commit else write(recorder, blocks, *args, **kwargs)

    reader = sessions.record_reader

    def no_live_reader(path):
        assert path.resolve() != original.resolve()
        return reader(path)

    monkeypatch.setattr(sessions.Recorder, "write", gated)
    monkeypatch.setattr(sessions, "record_reader", no_live_reader)
    # Supply more valid blocks, but not the entire source. The next commit
    # now waits either just before writing or after SQLite commits but before
    # that newly decoded prefix is published to the live curve.
    cut = len(remainder) // 3
    with growing.open("ab") as fp:
        fp.write(remainder[:cut])
    dest = tmp_path / "阶段.vlt"
    monkeypatch.setattr(dialogs, "select_destination", lambda _: dest)
    try:
        assert entering.wait(3), run.error
        assert run.counts == [28] and run.thread.is_alive()
        # The DB can be ahead of the in-memory publication if the writer
        # completes the transaction before it updates run.counts under lock.
        frozen_source = original.read_bytes()
        if after_commit:
            assert frozen_source != source_before
            with reader(original) as db:
                metadata = json.loads(db.execute("select meta from run").fetchone()[0])
                assert metadata[0][6]["有效点数"] > 28
        else:
            assert frozen_source == source_before
        info = call(desk, "snapshotLive", {"record": started["record"]})
        assert info["counts"] == [28]
        assert original.read_bytes() == frozen_source and not run.stop.is_set()
        assert run.thread.is_alive() and not release.is_set()
        assert len(sessions.load(dest)[0][0][1][1]) == 28
    finally:
        release.set()
    monkeypatch.setattr(sessions, "record_reader", reader)
    with growing.open("ab") as fp:
        fp.write(remainder[cut:])
    assert wait(desk, lambda s: s["state"] == "complete")["points"] == 1000
    equal_prefix(dest, original, [28])


def test_snapshot_cancellation_collision_stale_record_and_zero_points(desk, tmp_path, monkeypatch):
    _, _, started = setup_file(desk, tmp_path, monkeypatch, 65)
    wait(desk, lambda s: s["points"] == 28 and s["capture"]["waiting"])
    run = desk._session
    original = run.path
    data = original.read_bytes()
    path = tmp_path / "既有文件.vlt"
    path.write_bytes(b"existing")
    for target, message in [(None, None), (path, "同名"), (original, "不能用阶段快照覆盖")]:
        monkeypatch.setattr(dialogs, "select_destination", lambda _, target=target: target)
        result = desk.call("snapshotLive", {"record": original.name})
        if message is None:
            assert result == {"ok": True, "value": None}
        else:
            assert not result["ok"] and message in result["error"]
        assert original.read_bytes() == data and path.read_bytes() == b"existing"
        assert run.thread.is_alive() and not run.stop.is_set()
    monkeypatch.setattr(dialogs, "select_destination", lambda _: pytest.fail("unexpected picker"))
    assert not desk.call("snapshotLive", {"record": "another.vlt"})["ok"]
    assert call(desk, "end")["state"] == "stopped"
    assert not desk.call("snapshotLive", {"record": started["record"]})["ok"]
    growing, _, next_start = setup_file(desk, tmp_path, monkeypatch, 0)
    assert growing.exists() and not desk.call("snapshotLive", {"record": next_start["record"]})["ok"]
    assert not desk._session.stop.is_set()


def test_snapshot_preserves_all_synchronous_pulse_channels(desk, tmp_path, monkeypatch):
    data = pulse_demo()
    head = len(MAGIC) + HEADER.size + HEADER.unpack_from(data, len(MAGIC))[0]
    at = head + 24 * len(pack(bytes(13))) + 3
    growing = tmp_path / "三路.vlrx"
    growing.write_bytes(data[:at])
    monkeypatch.setattr(dialogs, "open_file", lambda *_: growing)
    cfg = parameters(desk, "file", channel=2, follow=True)
    started = call(desk, "captureStart", cfg)
    run = desk._session
    wait(desk, lambda s: s["points"] == 78 and s["capture"]["waiting"])
    dest = tmp_path / "三路阶段.vlt"
    monkeypatch.setattr(dialogs, "select_destination", lambda _: dest)
    info = call(desk, "snapshotLive", {"record": started["record"]})
    assert info["counts"] == [78, 78, 78] and info["points"] == 234
    assert run.thread.is_alive() and not run.stop.is_set()
    assert sessions.load(dest)[1]["capture"]["channel"] == 2
    with growing.open("ab") as fp:
        fp.write(data[at:])
    assert wait(desk, lambda s: s["state"] == "complete")["points"] == 240
    equal_prefix(dest, run.path, [78, 78, 78])


def test_snapshot_simulated_usb_is_incomplete_and_preserves_raw_codes(bench, tmp_path, monkeypatch):
    api, gates = bench
    started = call(api, "instrumentStart", test_instrument.PAYLOAD)
    assert gates["ready"].wait(2)
    run = api._session
    assert call(api, "poll")["points"] == 4
    source = run.path
    raw = source.read_bytes()
    dest = tmp_path / "阶段.vlt"
    monkeypatch.setattr(dialogs, "select_destination", lambda _: dest)
    result = call(api, "snapshotLive", {"record": started["record"]})
    assert result["counts"] == [4] and source.read_bytes() == raw
    assert run.thread.is_alive() and not run.stop.is_set()
    summary = sessions.describe(dest)
    assert summary["source"] == "instrument" and not summary["closed"] and not summary["exitSent"]
    gates["release"].set()
    assert wait(api, lambda s: s["state"] == "complete")["points"] == 12
    equal_prefix(dest, source, [4])


def test_live_vlt_button_uses_snapshot_entry_only_during_active_stream():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is required to run the real live JavaScript")
    script = Path(__file__).resolve().parents[2] / "voltlab/ui/scripts/workflow/live.js"
    subprocess.run(
        [
            node,
            "-e",
            """
            const assert = require('node:assert/strict')
            const fs = require('node:fs')
            const vm = require('node:vm')
            let calls = [], resolve
            const button = {disabled: true}
            const ctx = vm.createContext({
              playing:false,
              signalInput:{active:false,record:'live.vlt'},
              $: id => { assert.equal(id, 'vlt'); return button },
              payload: () => ({ids:[1]}),
              status: () => {},
              api: (name, data) => {
                calls.push([name, data])
                return new Promise(ok => { resolve = ok })
              }
            })
            vm.runInContext(fs.readFileSync(process.argv[1], 'utf8'), ctx)
            const save = () => vm.runInContext('exportVisibleRecord()', ctx)
            const update = n => vm.runInContext(
              'updateStageSnapshot({points:' + n + ',capture:{}})', ctx)
            ;(async () => {
              let first = save()
              resolve('normal')
              await first
              assert.equal(calls[0][0], 'exportRecord')
              ctx.playing = true
              ctx.signalInput.active = true
              update(1)
              assert(button.disabled)
              await save()
              assert.equal(calls.length, 1)
              update(2)
              assert(!button.disabled)
              first = save()
              assert(button.disabled)
              await save()
              assert.equal(calls.length, 2)
              assert.equal(calls[1][0], 'snapshotLive')
              assert.equal(calls[1][1].record, 'live.vlt')
              resolve(null)
              await first
              assert(!button.disabled)
            })().catch(error => {console.error(error); process.exitCode = 1})
            """,
            str(script),
        ],
        check=True,
        timeout=15,
    )


def test_snapshot_keeps_all_raw_impedance_windows(desk, tmp_path, monkeypatch):
    data = impedance_demo()
    head = len(MAGIC) + HEADER.size + HEADER.unpack_from(data, len(MAGIC))[0]
    # Ten transport blocks carry four complete 12,288-byte ADC windows.
    at = head + 10 * len(pack(bytes(5017))) + 3
    growing = tmp_path / "阻抗.vlrx"
    growing.write_bytes(data[:at])
    monkeypatch.setattr(dialogs, "open_file", lambda *_: growing)
    started = call(desk, "captureStart", parameters(desk, "file", follow=True))
    run = desk._session
    wait(desk, lambda s: s["points"] == 4 and s["capture"]["waiting"])
    dest = tmp_path / "阻抗阶段.vlt"
    monkeypatch.setattr(dialogs, "select_destination", lambda _: dest)
    assert call(desk, "snapshotLive", {"record": started["record"]})["counts"] == [4]
    saved = sessions.load(dest)[0][0][0]
    assert len(saved.frames) == 4 and all(len(frame) == 12288 for frame in saved.frames)
    with growing.open("ab") as fp:
        fp.write(data[at:])
    assert wait(desk, lambda s: s["state"] == "complete")["points"] == 51
    equal_prefix(dest, run.path, [4])


def test_snapshot_we1_psa_preserves_independent_channel_with_no_current_voltage(
    we1_api, tmp_path, monkeypatch
):
    trace = synthetic(simulate(monkeypatch), "PSA")
    waiting, proceed = threading.Event(), threading.Event()
    monkeypatch.setattr(we1_check, "acquire", saved_driver(trace, waiting=waiting, proceed=proceed))
    started = call(we1_api, "instrumentWe1Start", dict(test_we1_live.PAYLOAD, method="PSA"))
    try:
        assert waiting.wait(3)
        # The driver gate stops before stripping, not before the asynchronous
        # monitor writer drains its queue. Wait for the known full monitor
        # prefix so poll and snapshot cannot race a later monitor commit.
        expected_monitor = len(trace["series"]["monitor"])
        live = wait(we1_api, lambda s: s.get("capture", {}).get("counts") == [0, expected_monitor])
        assert live["capture"]["independent"] and live["capture"]["counts"][0] == 0
        counts = list(live["capture"]["counts"])
        assert counts[1] >= 2
        run = we1_api._session
        dest = tmp_path / "PSA阶段.vlt"
        monkeypatch.setattr(dialogs, "select_destination", lambda _: dest)
        result = call(we1_api, "snapshotLive", {"record": started["record"]})
        assert result["counts"] == counts and result["state"] == "incomplete"
        items, opts, state = sessions.load(dest)
        assert [len(item[1][1]) for item in items] == counts
        assert opts["capture"]["origin"] == "we1-live" and state == "incomplete"
        assert run.thread.is_alive() and not run.stop.is_set()
        proceed.set()
        assert wait(we1_api, lambda s: s["state"] == "complete")["record"] == started["record"]
        equal_prefix(dest, run.path, counts)
    finally:
        proceed.set()


def test_snapshot_write_failure_leaves_no_output_and_does_not_stop_recording(desk, tmp_path, monkeypatch):
    _, _, started = setup_file(desk, tmp_path, monkeypatch, 65)
    wait(desk, lambda s: s["points"] == 28 and s["capture"]["waiting"])
    run = desk._session
    source = run.path.read_bytes()
    dest = tmp_path / "失败阶段.vlt"
    write = sessions.Recorder.write

    def interrupted(recorder, blocks, *args, **kwargs):
        owner = Path(recorder.db.execute("pragma database_list").fetchone()[2])
        result = write(recorder, blocks, *args, **kwargs)
        if owner != run.path:
            raise OSError("模拟阶段写入失败")
        return result

    monkeypatch.setattr(sessions.Recorder, "write", interrupted)
    monkeypatch.setattr(dialogs, "select_destination", lambda _: dest)
    result = desk.call("snapshotLive", {"record": started["record"]})
    assert not result["ok"] and "模拟阶段写入失败" in result["error"]
    assert not dest.exists() and not list(tmp_path.glob(".voltlab-*"))
    assert run.path.read_bytes() == source and run.thread.is_alive() and not run.stop.is_set()
