"""Temporary close/discard is scoped, confirmed and independent of hardware."""

import sqlite3
from contextlib import closing

import pytest

from tests.desktop import test_projects
from voltlab.acquisition.rx_capture import demo, pulse_demo
from voltlab.acquisition.source import Source
from voltlab.desktop import dialogs
from voltlab.desktop.controllers.history import open_record
from voltlab.workflow import sessions
from voltlab.workflow.streaming import Stream

host_fixture = test_projects.host


@pytest.fixture
def desktop(host_fixture, tmp_path, monkeypatch):
    root = tmp_path / "Sessions"
    root.mkdir()
    monkeypatch.setattr(sessions, "home", lambda: root)
    return host_fixture, root


def call(api, cmd, p=None):
    result = api.call(cmd, p)
    assert result["ok"], result
    return result.get("value")


def temp_run(api, *, truncated=False):
    run = Stream(Source(data=demo(truncated)), {"mode": "raw"})
    assert run.temporary_id
    api._attach_session(run)
    run.thread.join(5)
    assert not run.thread.is_alive()
    return run


def normal_destroy(api):
    def destroy():
        assert not api._window.confirm_close
        assert api._window.events.closing.fire() == [None]
        api._window.events.closed.fire()

    api._window.destroy = destroy


def test_real_desktop_setting_and_explicit_close_only_clears_own_normal_record(desktop):
    host, root = desktop
    a, b = host.create(), host.create()
    assert call(a, "recordRetention")["autoKeep"]
    assert not call(a, "setRecordRetention", {"autoKeep": False})["autoKeep"]
    assert not call(b, "recordRetention")["autoKeep"]
    own, failed = temp_run(a), temp_run(a, truncated=True)
    other = temp_run(b)
    old = root / "old.vlt"
    sessions.copy_record(own.path, old)  # Existing external/legacy name is not window-owned.
    info = call(a, "temporaryRecords")
    assert [r["id"] for r in info["records"]] == [own.temporary_id]
    assert info["retained"] == 1 and not info["active"]
    assert not a.call("closeDiscardTemporary", {"nonce": info["nonce"], "confirmed": False})["ok"]
    assert own.path.exists()
    info = call(a, "temporaryRecords")
    normal_destroy(a)
    assert call(a, "closeDiscardTemporary", {"nonce": info["nonce"], "confirmed": True})["closing"]
    assert not own.path.exists() and failed.path.exists() and other.path.exists() and old.exists()
    assert a._number not in host._windows and b._number in host._windows


def test_native_close_and_app_shutdown_never_treat_dirty_as_discard_consent(desktop):
    host, root = desktop
    a, b = host.create(), host.create()
    call(a, "setRecordRetention", {"autoKeep": False})
    ra, rb = temp_run(a), temp_run(b)
    call(a, "projectChanged", True)
    assert a._window.confirm_close
    assert call(a, "temporaryRecords")["records"]
    # The native project confirmation is not an authorization to erase acquisition data.
    a._window.events.closed.fire()
    assert ra.path.exists()
    host.shutdown()
    assert rb.path.exists() and not host._windows
    assert len(list(root.glob("*.vlt"))) == 2


def test_cancelled_close_intent_is_not_reused_for_later_native_close(desktop):
    host, _ = desktop
    api = host.create()
    call(api, "setRecordRetention", {"autoKeep": False})
    run = temp_run(api)
    call(api, "projectChanged", True)
    info = call(api, "temporaryRecords")
    api._window.destroy = lambda: None  # Simulate native close veto/cancel.
    assert not api.call("closeDiscardTemporary", {"nonce": info["nonce"], "confirmed": True})["ok"]
    assert api._window.confirm_close and run.path.exists()
    api._window.events.closed.fire()
    assert run.path.exists()


def test_other_open_window_protects_temporary_record_until_closed(desktop):
    host, _ = desktop
    a, b = host.create(), host.create()
    call(a, "setRecordRetention", {"autoKeep": False})
    run = temp_run(a)
    open_record(b, run.path)
    info = call(a, "temporaryRecords")
    assert not info["records"] and info["retained"] == 1
    b._window.events.closed.fire()
    info = call(a, "temporaryRecords")
    assert len(info["records"]) == 1
    normal_destroy(a)
    call(a, "closeDiscardTemporary", {"nonce": info["nonce"], "confirmed": True})
    assert not run.path.exists()


def test_saved_copy_and_stale_offer_do_not_allow_cleanup(desktop, tmp_path, monkeypatch):
    host, _ = desktop
    api = host.create()
    call(api, "setRecordRetention", {"autoKeep": False})
    run = temp_run(api)
    old = run.path.read_bytes()
    info = call(api, "temporaryRecords")
    saved = tmp_path / "saved.vlt"
    monkeypatch.setattr(dialogs, "select_destination", lambda name: saved)
    assert call(api, "copyRecord", {"file": run.path.name})["path"] == str(saved)
    assert run.path.read_bytes() == old and saved.exists()
    assert not api.call("closeDiscardTemporary", {"nonce": info["nonce"], "confirmed": True})["ok"]
    assert not call(api, "temporaryRecords")["records"]
    api._window.events.closed.fire()
    assert run.path.exists()


def test_active_and_changed_records_never_close_discarded(desktop):
    host, _ = desktop
    api = host.create()
    call(api, "setRecordRetention", {"autoKeep": False})
    completed = temp_run(api)
    live = Stream(Source(data=pulse_demo()), {"mode": "raw"}, seconds=4)
    api._attach_session(live)
    try:
        info = call(api, "temporaryRecords")
        assert info["active"] and not info["records"]
        assert not api.call("closeDiscardTemporary", {"nonce": info["nonce"], "confirmed": True})["ok"]
        assert live.thread.is_alive() and completed.path.exists()
    finally:
        live.close()
    info = call(api, "temporaryRecords")
    assert info["records"]
    with closing(sqlite3.connect(completed.path)) as db, db:
        db.execute("update revisions set note=? where seq=0", ("changed",))
    assert not api.call("closeDiscardTemporary", {"nonce": info["nonce"], "confirmed": True})["ok"]
    assert completed.path.exists() and api._number in host._windows


def test_settings_control_requires_explicit_discard_confirmation():
    import shutil
    import subprocess
    from pathlib import Path

    node = shutil.which("node")
    if not node:
        pytest.skip("Node not available for controls replay")
    source = Path(__file__).parents[2] / "voltlab/ui/scripts/shell/tools.js"
    js = r"""
const vm = require('node:vm'), assert = require('node:assert/strict'), fs = require('node:fs')
const s = fs.readFileSync(process.argv[1], 'utf8'), start = s.indexOf('async function recordRetentionSettings() {'), end = s.indexOf('\nfunction tools()',start)
const calls = [], dialogs = []
let accepted = false, autoKeep = true
const ctx={
  api:async (cmd,p)=>{calls.push([cmd,p]);if(cmd==='recordRetention')return {autoKeep,warning:''};
    if(cmd==='setRecordRetention'){autoKeep=p.autoKeep;return {autoKeep}};
    if(cmd==='temporaryRecords')return {active:false,records:[{id:'one',file:'sample.vlt'}],retained:0,nonce:'current'}},
  el:(tag,text)=>({tag,text,setAttribute(){}}), btn:(label,fn)=>({label,fn}),
  line:(label,child)=>({label,child}), dialog:(title,nodes)=>dialogs.push(nodes),
  confirm:()=>accepted, status(){}, tools(){},
}
vm.createContext(ctx);vm.runInContext(s.slice(start,end),ctx)
;(async()=>{await ctx.recordRetentionSettings();const opts=dialogs.at(-1);
  opts.find(x=>x.label==='自动保留新采集').child.checked=false;
  await opts.find(x=>x.label==='保存全局设置').fn();assert.equal(autoKeep,false);
  const discard=dialogs.at(-1).find(x=>x.label?.startsWith('关闭窗口'));
  await discard.fn();assert.ok(!calls.some(x=>x[0]==='closeDiscardTemporary'));
  accepted=true;await discard.fn();assert.equal(calls.at(-1)[0],'closeDiscardTemporary');
  assert.equal(calls.at(-1)[1].nonce,'current');assert.equal(calls.at(-1)[1].confirmed,true)
})().catch(e=>{console.error(e);process.exitCode=1})
"""
    subprocess.run([node, "-e", js, str(source)], check=True, capture_output=True, text=True)


def test_post_commit_runtime_error_and_corrupt_terminal_file_are_retained(desktop):
    host, _ = desktop
    api = host.create()
    call(api, "setRecordRetention", {"autoKeep": False})
    failed = temp_run(api)
    # Simulate a final readback/driver error after the DB had committed a nominal state.
    failed.state, failed.error = "error", "verification failed"
    corrupt = temp_run(api)
    with closing(sqlite3.connect(corrupt.path)) as db, db:
        db.execute("update chunks set raw=zeroblob(length(raw))")
    info = call(api, "temporaryRecords")
    assert not info["records"] and info["retained"] == 2
    api._window.events.closed.fire()
    assert failed.path.exists() and corrupt.path.exists()


def test_successful_project_save_protects_owned_temporary_record(desktop, tmp_path):
    from tests.fixtures.projects import state

    host, _ = desktop
    api = host.create()
    call(api, "setRecordRetention", {"autoKeep": False})
    run = temp_run(api)
    api._items = sessions.load(run.path)[0]
    before = run.path.read_bytes()
    api._window.path = tmp_path / "project.vlproj"
    assert call(api, "projectSave", state(1))["path"] == str(api._window.path)
    assert api._window.path.exists() and run.path.read_bytes() == before
    assert not call(api, "temporaryRecords")["records"]
    api._window.events.closed.fire()
    assert run.path.exists()


def test_already_closed_native_event_cannot_authorize_new_cleanup(desktop):
    host, _ = desktop
    api = host.create()
    call(api, "setRecordRetention", {"autoKeep": False})
    run = temp_run(api)
    info = call(api, "temporaryRecords")
    assert info["records"]
    api._window.events.closed.is_set = lambda: True
    api._window.destroy = lambda: pytest.fail("already closed window cannot be discarded again")
    assert not api.call("closeDiscardTemporary", {"nonce": info["nonce"], "confirmed": True})["ok"]
    assert run.path.exists()


def test_explicit_close_retains_short_complete_saved_copy_and_other_window_reference(
    desktop, tmp_path, monkeypatch
):
    import json

    host, _ = desktop
    a, b = host.create(), host.create()
    call(a, "setRecordRetention", {"autoKeep": False})
    short = temp_run(a)
    with closing(sqlite3.connect(short.path)) as db, db:
        rows = json.loads(db.execute("select meta from run").fetchone()[0])
        rows[0][6]["计划点数"] += 20
        db.execute("update run set meta=?", (json.dumps(rows),))
    # The raw arrays still open normally; only the independent actual/plan
    # evidence reveals that the nominally completed run is incomplete.
    assert sessions.load(short.path)[2] == "complete" and short.state == "complete"
    assert sessions.describe(short.path)["integrity"]["plan"] == "short"
    saved = temp_run(a)
    target = tmp_path / "explicitly-saved.vlt"
    monkeypatch.setattr(dialogs, "select_destination", lambda name: target)
    call(a, "copyRecord", {"file": saved.path.name})
    shared = temp_run(a)
    open_record(b, shared.path)
    normal = temp_run(a)
    info = call(a, "temporaryRecords")
    assert [r["id"] for r in info["records"]] == [normal.temporary_id]
    assert info["retained"] == 3
    protected = {p: p.read_bytes() for p in (short.path, saved.path, shared.path, target)}
    normal_destroy(a)
    call(a, "closeDiscardTemporary", {"nonce": info["nonce"], "confirmed": True})
    assert not normal.path.exists() and b._number in host._windows
    assert all(path.read_bytes() == before for path, before in protected.items())
