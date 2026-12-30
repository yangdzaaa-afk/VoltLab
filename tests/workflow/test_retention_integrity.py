"""A completed VLT transaction cannot authorize discard of missing acquisition data."""

import json
import sqlite3
import threading
import time
import uuid
import zlib
from contextlib import closing

import numpy as np
import pytest

from voltlab.data import TraceName
from voltlab.workflow import record_quality, sessions
from voltlab.workflow.storage import archive_identity, retention


@pytest.fixture
def root(tmp_path, monkeypatch):
    folder = tmp_path / "Sessions"
    folder.mkdir()
    monkeypatch.setattr(sessions, "home", lambda: folder)
    return folder


def _record(root, actual, plans, *, source="instrument", state="complete", details=None, frames=False):
    key = uuid.uuid4().hex
    path = root / ("20261230-130100-" + key[:10] + ".vlt")
    items = []
    for i, (n, plan) in enumerate(zip(actual, plans, strict=True)):
        name = TraceName(f"synthetic channel {i}")
        name.technique = "IMP"
        status = "已收齐" if state == "complete" else "手动停止"
        name.metadata = {
            "通道": str(i),
            "接收状态": status,
            "有效点数": n,
            "端口关闭": True,
            "退出序列": "已发送",
        }
        if plan is not None:
            name.metadata["计划点数"] = plan
        if details:
            name.metadata.update(details[i])
        if frames:
            name.metadata["原始采样窗 / B"] = 4
            name.frames = tuple((j % 3).to_bytes(4, "little") for j in range(n))
        x = np.arange(n, dtype=float)
        items.append((name, ("Z", x + 1, x * 0.1, np.geomspace(100, 1, n))))
    # A complete record's declared stored size may itself have been shortened.
    # Reopening the actual chunks is possible even if the real experiment target is longer.
    meta = sessions.describe_items(items)
    if state == "stopped":
        for i, (row, plan) in enumerate(zip(meta, plans, strict=True)):
            if plan is not None and plan > row[3]:
                meta[i] = (*row[:3], plan, *row[4:])
    rec = sessions.Recorder(
        path,
        meta,
        sessions.encode(dict(mode="raw", basis="original", shift="")),
        source,
        temporary_id=key,
    )
    try:
        rec.write(sessions.iter_blocks(items, [0] * len(items), actual), state=state)
    finally:
        rec.close()
    return path, key


@pytest.mark.parametrize(
    "actual,plans,integrity",
    [
        ([14], [21], "short"),
        ([21], [14], "excess"),
        ([21, 14], [14, 21], "mixed"),
        ([21, 14], [21, 14], "matched"),
        ([14], [None], "unknown"),
    ],
)
def test_complete_storage_with_missing_excess_unequal_or_unknown_plan_is_preserved(
    root, actual, plans, integrity
):
    path, key = _record(root, actual, plans)
    before = path.read_bytes()
    items, _, state = sessions.load(path, single_input=True)
    assert state == "complete" and [len(row[1][1]) for row in items] == actual
    summary = sessions.describe(path)
    assert summary["integrity"]["plan"] == integrity
    assert (
        summary["integrity"]["storage"] == "contiguous"
        and summary["integrity"]["metadata"] == "consistent"
    )
    # In particular, the old workflow-status and source identity checks pass.
    with closing(sqlite3.connect(path)) as db:
        source, state, meta = db.execute("select source,state,meta from run").fetchone()
        assert retention._normal_metadata(source, state, json.loads(meta))
    assert archive_identity._owned_terminal(path, root)
    assert retention.candidate(path, root, key) is None
    assert not retention.discard_owned(path, root, key, archive_identity._stamp(path))
    assert path.read_bytes() == before


@pytest.mark.parametrize("report", [None, 13, True])
def test_unknown_or_conflicting_reported_points_preserve_valid_arrays(root, report):
    path, key = _record(root, [14], [14], details=[{"有效点数": report}])
    assert sessions.load(path)[2] == "complete"
    assert retention.candidate(path, root, key) is None
    assert not retention.discard_owned(path, root, key, archive_identity._stamp(path))


def test_orphan_channel_ignored_by_old_readback_is_not_discardable(root):
    path, key = _record(root, [14], [14])
    raw = np.array([[1, 2, 3]], dtype="<f8").tobytes()
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("insert into chunks values(99,0,?,?)", (raw, zlib.crc32(raw)))
    before = path.read_bytes()
    # A normal raw restore only enumerates known rows. The quality scan must
    # prevent treating an unexpected channel as a complete disposable file.
    assert len(sessions.load(path)[0][0][1][1]) == 14
    assert sessions.describe(path)["integrity"]["storage"] == "invalid"
    assert retention.candidate(path, root, key) is None
    assert not retention.discard_owned(path, root, key, archive_identity._stamp(path))
    assert path.read_bytes() == before


def test_corrupt_raw_crc_blocks_core_final_discard_without_desktop_preflight(root):
    path, key = _record(root, [14], [14])
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("update chunks set crc=crc+1")
    before = path.read_bytes()
    assert sessions.describe(path)["integrity"]["storage"] == "contiguous"
    stamp = retention.candidate(path, root, key)
    assert stamp is not None  # Lightweight count/metadata check alone cannot validate CRC.
    with pytest.raises(ValueError, match="校验失败"):
        sessions.load(path)
    assert not retention.discard_owned(path, root, key, stamp)
    assert path.read_bytes() == before


@pytest.mark.parametrize("field,value", [("counts", "[999]"), ("settings", '{"mode":"changed"}')])
def test_unrestorable_or_inconsistent_revision_is_preserved(root, field, value):
    path, key = _record(root, [14], [14])
    with closing(sqlite3.connect(path)) as db, db:
        # Field name is a fixed test parameter, never user-controlled.
        db.execute(f"update revisions set {field}=? where seq=0", (value,))
    assert sessions.load(path)[2] == "complete"
    assert retention.candidate(path, root, key) is None
    assert not retention.discard_owned(path, root, key, archive_identity._stamp(path))


def test_variable_end_text_alone_cannot_hide_a_short_fixed_scan(root):
    path, key = _record(root, [14], [21], details=[{"结束方式": record_quality.VARIABLE_END}])
    assert sessions.describe(path)["integrity"]["plan"] == "variable"
    assert sessions.load(path)[2] == "complete"
    assert retention.candidate(path, root, key) is None


def test_normal_fixed_complete_and_explicit_short_manual_stop_remain_discardable(root):
    for state, actual in [("complete", 21), ("stopped", 14)]:
        path, key = _record(root, [actual], [21], state=state)
        assert sessions.describe(path)["integrity"]["plan"] == (
            "matched" if state == "complete" else "short"
        )
        stamp = retention.candidate(path, root, key)
        assert stamp and retention.discard_owned(path, root, key, stamp)
        assert not path.exists()


def test_manual_stop_excess_unequal_or_unknown_plan_is_still_not_discardable(root):
    for actual, plans in [([21], [14]), ([21, 14], [21, 21]), ([14], [None])]:
        path, key = _record(root, actual, plans, state="stopped")
        assert sessions.load(path)[2] == "stopped"
        assert retention.candidate(path, root, key) is None


@pytest.mark.parametrize("stop", [False, True])
def test_verified_variable_we1_psa_terminal_record_is_not_misclassified(root, monkeypatch, stop):
    from tests.fixtures.we1 import saved_driver, simulate, synthetic
    from voltlab.acquisition import we1_check
    from voltlab.workflow.we1_live import We1Stream

    retention.set_profile(root, False)
    evidence = synthetic(simulate(monkeypatch), "PSA")
    waiting, proceed = threading.Event(), threading.Event()
    driver = saved_driver(evidence, waiting=waiting, proceed=proceed) if stop else saved_driver(evidence)
    monkeypatch.setattr(we1_check, "acquire", driver)
    run = We1Stream(port="COM3", config={"method": "PSA"}, confirmed=True, settings={})
    run.start()
    try:
        if stop:
            assert waiting.wait(3)
            limit = time.monotonic() + 3
            while not run.path.exists() or not run.counts[1]:
                assert time.monotonic() < limit
                time.sleep(0.01)
            run.request_stop()
        run.thread.join(5)
        assert not run.thread.is_alive()
    finally:
        proceed.set()
        run.close()
    assert run.state == ("stopped" if stop else "complete"), run.error
    summary = sessions.describe(run.path)
    assert summary["integrity"]["plan"] == "variable" and summary["expected"] is None
    assert summary["integrity"]["device"] == {"port": "closed", "exit": "sent"}
    stamp = retention.candidate(run.path, root, run.temporary_id)
    assert stamp is not None and retention.discard_owned(run.path, root, run.temporary_id, stamp)
    assert not run.path.exists()


def test_orphan_raw_waveform_is_never_deleted_with_valid_numeric_curves(root):
    import hashlib

    path, key = _record(root, [14], [14])
    raw = b"undeclared raw capture frames"
    digest = hashlib.sha256(raw).digest()
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("create table wave_data(hash blob primary key, raw blob not null)")
        db.execute(
            "create table wave_index(series integer,pos integer,hash blob not null,primary key(series,pos))"
        )
        db.execute("insert into wave_data values(?,?)", (digest, raw))
    # Ordinary restore has no waveform declaration to read, but those raw
    # supplemental bytes still exist and must not disappear during cleanup.
    assert sessions.load(path)[2] == "complete"
    assert retention.candidate(path, root, key) is None
    assert not retention.discard_owned(path, root, key, archive_identity._stamp(path))


@pytest.mark.parametrize(
    "kind,fields,expected",
    [
        ("cp", dict(segments=3, lowT=0.3, highT=0.6, anTime=0.4, cathTime=0.5), [14, 12]),
        ("psa", dict(deposit=0.001), [1, 600]),
    ],
)
def test_known_independent_clocks_with_unequal_or_single_readings_are_complete(
    root, kind, fields, expected
):
    from tests.acquisition.test_phase_trial import source
    from voltlab.workflow.streaming import Stream

    retention.set_profile(root, False)
    z = source(kind, **fields)
    opts = dict(mode="raw", basis="raw", ref=z.design["ref"], paper={}, conditionsFrom=z.design)
    run = Stream(z, opts, follow_phase=True)
    run.start()
    try:
        run.thread.join(5)
        assert not run.thread.is_alive() and run.state == "complete"
    finally:
        run.close()
    summary = sessions.describe(run.path)
    assert summary["integrity"]["plan"] == "matched" and summary["integrity"]["independent"]
    assert [c["recorded"] for c in summary["integrity"]["channels"]] == expected
    stamp = retention.candidate(run.path, root, run.temporary_id)
    assert stamp and retention.discard_owned(run.path, root, run.temporary_id, stamp)


def test_operator_stop_before_second_independent_phase_still_can_discard(root):
    from tests.acquisition.test_phase_trial import source
    from voltlab.workflow.streaming import Stream

    retention.set_profile(root, False)
    z = source("psa", deposit=1, duration=1, dt=0.1)
    opts = dict(mode="raw", basis="raw", ref=z.design["ref"], paper={}, conditionsFrom=z.design)
    run = Stream(z, opts, seconds=5, follow_phase=True)
    run.start()
    try:
        limit = time.monotonic() + 3
        while not run.path.exists() or run.counts[0] < 2:
            assert time.monotonic() < limit
            time.sleep(0.01)
        assert run.counts[1] == 0
        run.request_stop()
        run.thread.join(5)
    finally:
        run.close()
    assert run.state == "stopped"
    summary = sessions.describe(run.path)
    assert summary["integrity"]["plan"] == "short" and summary["integrity"]["independent"]
    assert summary["integrity"]["channels"][1]["recorded"] == 0
    stamp = retention.candidate(run.path, root, run.temporary_id)
    assert stamp and retention.discard_owned(run.path, root, run.temporary_id, stamp)


def test_complete_declared_waveforms_remain_discardable_and_missing_frames_do_not(root):
    path, key = _record(root, [14], [14], frames=True)
    assert len(sessions.load(path)[0][0][0].frames) == 14
    stamp = retention.candidate(path, root, key)
    assert stamp and retention.discard_owned(path, root, key, stamp)
    path, key = _record(root, [14], [14], frames=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(
            "delete from wave_data where hash=(select hash from wave_index where series=0 and pos=1)"
        )
    assert retention.candidate(path, root, key) is None
    assert not retention.discard_owned(path, root, key, archive_identity._stamp(path))
    assert path.exists()
