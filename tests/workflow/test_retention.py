"""Temporary acquisition policy, always durable and opt-in cleanup only."""

import json
import sqlite3
import time
from contextlib import closing
from pathlib import Path

import numpy as np
import pytest

from voltlab.acquisition.rx_capture import demo, pulse_demo
from voltlab.acquisition.source import Source
from voltlab.workflow import sessions
from voltlab.workflow.storage import retention
from voltlab.workflow.streaming import Stream


@pytest.fixture
def root(tmp_path, monkeypatch):
    home = tmp_path / "Sessions"
    home.mkdir()
    monkeypatch.setattr(sessions, "home", lambda: home)
    return home


def finish(run):
    run.start()
    try:
        run.thread.join(5)
        assert not run.thread.is_alive()
    finally:
        run.close()
    return run


def test_default_and_invalid_settings_keep_records(root):
    assert retention.profile(root) == {"autoKeep": True, "warning": ""}
    assert not (root / "record-preferences.json").exists()
    with pytest.raises(ValueError):
        retention.set_profile(root, 0)
    retention.set_profile(root, False)
    assert retention.profile(root)["autoKeep"] is False
    (root / "record-preferences.json").write_text('{"autoKeep":0}', encoding="utf-8")
    profile = retention.profile(root)
    assert profile["autoKeep"] is True and profile["warning"]
    assert finish(Stream(Source(data=demo()), {"mode": "raw"})).temporary_id is None


def test_false_is_frozen_before_first_sample_and_all_channels_recover(root):
    retention.set_profile(root, False)
    run = Stream(Source(data=pulse_demo()), {"mode": "raw"}, channel=2)
    assert isinstance(run.temporary_id, str)
    # Switching global settings during this run cannot turn it into a different policy.
    retention.set_profile(root, True)
    finish(run)
    assert run.state == "complete" and sessions.describe(run.path)["temporaryRecovery"]
    arrays, options, state = sessions.load(run.path)
    assert state == "complete" and options["capture"]["channel"] == 2
    assert len(arrays) == 3 and len(arrays[0][1][1]) == 240
    original = run.path.read_bytes()
    with closing(sqlite3.connect(run.path)) as db:
        assert db.execute("select id,name from archive_identity").fetchone() == (
            run.temporary_id,
            run.path.name,
        )
        assert db.execute("select mode from archive_retention").fetchone() == ("temporary",)
    stamp = retention.candidate(run.path, root, run.temporary_id)
    assert stamp and run.path.read_bytes() == original
    assert not retention.discard_owned(run.path, root, "different owner", stamp)
    assert run.path.read_bytes() == original
    assert retention.discard_owned(run.path, root, run.temporary_id, stamp)
    assert not run.path.exists() and not list(root.glob(".voltlab-discard-*"))


def test_defaults_and_sequence_records_remain_permanent(root):
    ordinary = Stream(Source(data=demo()), {"mode": "raw"})
    retention.set_profile(root, False)
    finish(ordinary)
    # Existing run frozen as retained; a sequence's manifest explicitly references its archive.
    batch = finish(Stream(Source(data=demo()), {"mode": "raw", "batch": {"key": "kept-sequence"}}))
    for run in (ordinary, batch):
        assert run.temporary_id is None
        assert "temporaryRecovery" not in sessions.describe(run.path)
        assert retention.candidate(run.path, root, "") is None
        assert run.path.exists()


def test_truncation_is_recoverable_and_never_discardable(root):
    retention.set_profile(root, False)
    partial = finish(Stream(Source(data=demo(True)), {"mode": "raw"}))
    assert partial.state == "stopped" and sessions.describe(partial.path)["temporaryRecovery"]
    arrays, _, state = sessions.load(partial.path)
    assert state == "stopped" and len(arrays[0][1][1]) == 750
    assert arrays[0][0].metadata["恢复提示"]
    assert retention.candidate(partial.path, root, partial.temporary_id) is None
    assert not retention.discard_owned(partial.path, root, partial.temporary_id, (0,) * 5)
    assert partial.path.exists()


def test_live_prefix_remains_recoverable_and_operator_stop_can_discard(root):
    retention.set_profile(root, False)
    run = Stream(Source(data=demo()), {"mode": "raw"}, seconds=5)
    run.start()
    try:
        limit = time.monotonic() + 3
        while not run.path.exists() or run.counts[0] < 10:
            assert time.monotonic() < limit
            time.sleep(0.01)
        arrays, _, state = sessions.load(run.path)
        assert arrays[0][1][1].size >= 10 and state == "incomplete"
        assert retention.candidate(run.path, root, run.temporary_id) is None
        run.request_stop()
    finally:
        run.close()
    assert run.state == "stopped"
    arrays, _, state = sessions.load(run.path)
    assert state == "stopped" and arrays[0][0].metadata["恢复提示"] == "已手动结束离线接收"
    stamp = retention.candidate(run.path, root, run.temporary_id)
    assert stamp is not None
    assert retention.discard_owned(run.path, root, run.temporary_id, stamp)


def test_explicit_saved_copy_keeps_original_bytes_and_prevents_discard(root, tmp_path):
    retention.set_profile(root, False)
    run = finish(Stream(Source(data=demo()), {"mode": "raw"}))
    stamp = retention.candidate(run.path, root, run.temporary_id)
    before = run.path.read_bytes()
    saved = tmp_path / "saved.vlt"
    sessions.copy_record(run.path, saved)
    retention.preserve(run.path, root)
    assert run.path.read_bytes() == before and saved.exists()
    assert not sessions.describe(run.path).get("temporaryRecovery")
    assert not sessions.describe(saved).get("temporaryRecovery")
    # Even a different process can see the explicit keep receipt.
    retention._PROTECTED.discard((root, run.temporary_id))
    assert retention.candidate(run.path, root, run.temporary_id) is None
    assert not retention.discard_owned(run.path, root, run.temporary_id, stamp)
    assert run.path.exists()


def test_changed_record_after_discard_offer_is_preserved(root):
    retention.set_profile(root, False)
    run = finish(Stream(Source(data=demo()), {"mode": "raw"}))
    stamp = retention.candidate(run.path, root, run.temporary_id)
    with closing(sqlite3.connect(run.path)) as db, db:
        db.execute("update revisions set note=? where seq=0", ("changed",))
    assert not retention.discard_owned(run.path, root, run.temporary_id, stamp)
    assert sessions.timeline(run.path)[0]["note"] == "changed"


def test_incomplete_abrupt_writer_keeps_temporary_raw_committed_points(root):
    import subprocess
    import sys

    name = root / "20261230-124000-123456abcd.vlt"
    code = r"""
import os,sys
from pathlib import Path
import numpy as np
from voltlab.data import TraceName
from voltlab.workflow import sessions
from voltlab.workflow.storage.channels import describe_items,encode,iter_blocks
path=Path(sys.argv[1]); sessions.home=lambda:path.parent
x=np.arange(10.); item=TraceName('crash test'); item.technique='i-t'
items=[(item, ('t', x, -x, None))]
rec=sessions.Recorder(path, describe_items(items), encode({}),'capture',temporary_id='a'*32)
rec.write(iter_blocks(items,[0],[5]))
os._exit(77)
"""
    p = subprocess.run([sys.executable, "-c", code, str(name)], capture_output=True, text=True)
    assert p.returncode == 77, p.stderr
    data, _, state = sessions.load(name)
    assert state == "incomplete" and sessions.describe(name)["temporaryRecovery"]
    np.testing.assert_array_equal(data[0][1][2], -np.arange(5.0))
    assert not retention.discard_owned(name, root, "a" * 32, (0,) * 5)
    assert name.exists()


def test_stage_marker_or_unconfirmed_instrument_never_discarded(root):
    retention.set_profile(root, False)
    run = finish(Stream(Source(data=demo()), {"mode": "raw"}))
    with closing(sqlite3.connect(run.path)) as db, db:
        meta = json.loads(db.execute("select meta from run").fetchone()[0])
        meta[0][6]["阶段快照"] = True
        db.execute("update run set meta=?", (json.dumps(meta),))
    assert retention.candidate(run.path, root, run.temporary_id) is None
    assert run.path.exists()


def test_discard_race_preserves_both_original_and_replacement(root, monkeypatch):
    retention.set_profile(root, False)
    run = finish(Stream(Source(data=demo()), {"mode": "raw"}))
    original = run.path.read_bytes()
    stamp = retention.candidate(run.path, root, run.temporary_id)
    displaced = root / "concurrently-preserved.vlt"
    rename = Path.rename

    def replace_at_close(self, target):
        if self == run.path and Path(target).parent.name.startswith(".voltlab-discard-"):
            rename(self, displaced)
            self.write_bytes(b"replacement")
        return rename(self, target)

    monkeypatch.setattr(Path, "rename", replace_at_close)
    assert not retention.discard_owned(run.path, root, run.temporary_id, stamp)
    assert run.path.read_bytes() == b"replacement" and displaced.read_bytes() == original


def test_synthetic_we1_temporary_record_requires_verified_normal_exit(root, monkeypatch):
    from tests.fixtures.we1 import saved_driver, simulate, synthetic
    from voltlab.acquisition import we1_check
    from voltlab.workflow.we1_live import We1Stream

    retention.set_profile(root, False)
    evidence = synthetic(simulate(monkeypatch), "CP")
    monkeypatch.setattr(we1_check, "acquire", saved_driver(evidence))
    normal = finish(We1Stream(port="COM3", config={"method": "CP"}, confirmed=True, settings={}))
    assert normal.state == "complete" and sessions.describe(normal.path)["temporaryRecovery"]
    assert retention.candidate(normal.path, root, normal.temporary_id) is not None
    monkeypatch.setattr(we1_check, "acquire", saved_driver(evidence, failure="final"))
    stopped = finish(We1Stream(port="COM3", config={"method": "CP"}, confirmed=True, settings={}))
    assert stopped.state == "error" and stopped.path.exists()
    assert sessions.describe(stopped.path)["temporaryRecovery"]
    assert retention.candidate(stopped.path, root, stopped.temporary_id) is None
