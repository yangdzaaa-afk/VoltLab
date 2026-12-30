"""User-selected archive relocation, independent windows, and restart history."""

import sqlite3
from contextlib import closing

import pytest

from tests.workflow.test_archive_move import NAME, _create
from voltlab.desktop import dialogs
from voltlab.desktop.app import Api
from voltlab.desktop.controllers.history import open_record
from voltlab.workflow import sessions


@pytest.fixture
def desktop(tmp_path, monkeypatch):
    home, saved = tmp_path / "Sessions", tmp_path / "Results"
    home.mkdir()
    saved.mkdir()
    monkeypatch.setattr(sessions, "home", lambda: home)
    agents = []

    def open_api():
        agent = Api()
        agents.append(agent)
        return agent

    yield home, saved, open_api
    for agent in agents:
        agent._shutdown()


def _call(api, command, payload=None):
    result = api.call(command, payload)
    assert result["ok"], result
    return result.get("value")


def _ref(item):
    return {key: item[key] for key in ("file", "opened")}


def test_move_keeps_current_and_other_window_opened_tokens_and_restarts(desktop, monkeypatch):
    home, saved, new_api = desktop
    original, dest = home / NAME, saved / "renamed.vlt"
    _create(original)
    a, b = new_api(), new_api()
    item = _call(a, "recordings")[0]
    ref = _ref(item)
    other = _ref(_call(b, "recordings")[0])
    assert _call(a, "recordSaveOptions", ref)["canMove"]
    assert _call(b, "recordSaveOptions", other)["canMove"]
    _call(a, "restore", ref)
    _call(b, "restore", other)
    assert len(a._items) == len(b._items) == 1
    monkeypatch.setattr(dialogs, "select_destination", lambda name: dest)
    result = _call(a, "archiveRecord", ref)
    assert result["moved"] and result["opened"] == ref["opened"]
    assert result["archiveOriginal"] == NAME and dest.exists() and not original.exists()
    # Already opened tokens follow only the exact verified relocation, even
    # when a displayed old row still sends the original filename.
    for api, old_ref in [(a, ref), (b, other)]:
        assert _call(api, "timeline", old_ref)[0]["note"] == "保留标记"
        _call(api, "restore", old_ref)
        assert len(api._items) == 1
        [row] = _call(api, "recordings")
        assert row["file"] == dest.name and row["archiveOriginal"] == NAME
        assert row["opened"] == old_ref["opened"]
        assert not _call(api, "recordSaveOptions", _ref(row))["canMove"]
    # A fresh desktop has no memory of the old directory or opened VLT.
    reopened = new_api()
    [row] = _call(reopened, "recordings")
    assert row["file"] == dest.name and row["archiveOriginal"] == NAME
    assert row["opened"] == ref["opened"]
    _call(reopened, "restore", {"file": NAME})
    _call(reopened, "restore", _ref(row))
    assert len(reopened._items) == 1


def test_copy_stays_nondestructive_and_explicit_move_can_cancel(desktop, monkeypatch):
    home, saved, new_api = desktop
    path, dest = home / NAME, saved / "copy.vlt"
    _create(path)
    before = path.read_bytes()
    api = new_api()
    ref = _ref(_call(api, "recordings")[0])
    monkeypatch.setattr(dialogs, "select_destination", lambda name: None)
    assert _call(api, "archiveRecord", ref) is None
    monkeypatch.setattr(dialogs, "select_destination", lambda name: dest)
    result = _call(api, "copyRecord", ref)
    assert result["path"] == str(dest) and path.read_bytes() == before
    assert len(_call(api, "recordings")) == 1
    assert _call(api, "recordSaveOptions", ref)["canMove"]


def test_external_namesake_and_incomplete_record_only_copy(desktop, monkeypatch):
    home, saved, new_api = desktop
    local, external = home / NAME, saved / NAME
    _create(local)
    sessions.copy_record(local, external)  # Contains the same marker, but external.
    api = new_api()
    ref = _ref(open_record(api, external)["item"])
    before = external.read_bytes()
    assert not _call(api, "recordSaveOptions", ref)["canMove"]
    dest = saved / "explicit-copy.vlt"
    monkeypatch.setattr(dialogs, "select_destination", lambda name: dest)
    result = _call(api, "archiveRecord", ref)
    assert not result["moved"] and external.read_bytes() == before and local.exists()
    assert dest.exists()
    partial = home / "20261230-121314-0123abcdef.vlt"
    _create(partial, state=None)
    assert not _call(api, "recordSaveOptions", {"file": partial.name})["canMove"]
    monkeypatch.setattr(dialogs, "select_destination", lambda name: saved / "partial.vlt")
    result = _call(api, "archiveRecord", {"file": partial.name})
    assert not result["moved"] and partial.exists() and (saved / "partial.vlt").exists()


def test_target_in_same_sessions_directory_does_not_duplicate_history_rows(desktop, monkeypatch):
    home, _, new_api = desktop
    local, dest = home / NAME, home / "另存.vlt"
    _create(local)
    api = new_api()
    ref = _ref(_call(api, "recordings")[0])
    monkeypatch.setattr(dialogs, "select_destination", lambda name: dest)
    assert _call(api, "archiveRecord", ref)["moved"]
    for agent in [api, new_api()]:
        [row] = _call(agent, "recordings")
        assert row["file"] == dest.name and row["archiveOriginal"] == NAME
        assert not _call(agent, "recordSaveOptions", _ref(row))["canMove"]


def test_changed_target_rejects_stale_token_but_fresh_history_resolves(desktop, monkeypatch):
    home, saved, new_api = desktop
    local, dest = home / NAME, saved / "renamed.vlt"
    _create(local)
    a, b = new_api(), new_api()
    ref = _ref(_call(a, "recordings")[0])
    stale = _ref(_call(b, "recordings")[0])
    _call(b, "restore", stale)
    monkeypatch.setattr(dialogs, "select_destination", lambda name: dest)
    assert _call(a, "archiveRecord", ref)["moved"]
    with closing(sqlite3.connect(dest)) as db, db:
        db.execute("update revisions set note=? where seq=1", ("changed",))
    assert not b.call("timeline", stale)["ok"]
    [row] = _call(b, "recordings")
    assert row["file"] == dest.name and row["opened"] != stale["opened"]
    assert _call(b, "timeline", _ref(row))[0]["note"] == "changed"


def test_source_change_during_native_picker_prevents_any_move(desktop, monkeypatch):
    home, saved, new_api = desktop
    local, dest = home / NAME, saved / "new.vlt"
    _create(local)
    api = new_api()
    ref = _ref(_call(api, "recordings")[0])

    def changed(name):
        with closing(sqlite3.connect(local)) as db, db:
            db.execute("update revisions set note=? where seq=1", ("changed",))
        return dest

    monkeypatch.setattr(dialogs, "select_destination", changed)
    result = api.call("archiveRecord", ref)
    assert not result["ok"] and not dest.exists() and local.exists()


def test_selected_directory_token_can_follow_exact_move_in_other_window(desktop, monkeypatch):
    home, saved, new_api = desktop
    local, dest = home / NAME, saved / "new.vlt"
    _create(local)
    a, b = new_api(), new_api()
    monkeypatch.setattr(dialogs, "folder", lambda: home)
    [row] = _call(b, "chooseRecordFolder", {"children": False})["records"]
    ref = _ref(row)
    monkeypatch.setattr(dialogs, "select_destination", lambda name: dest)
    assert _call(a, "archiveRecord", _ref(_call(a, "recordings")[0]))["moved"]
    # b has not opened this row yet; it only knows its prior directory token.
    assert _call(b, "timeline", ref)[0]["note"] == "保留标记"
    _call(b, "restore", ref)
    [moved] = _call(b, "recordings")
    assert moved["opened"] == ref["opened"] and moved["file"] == dest.name


def test_archive_control_default_move_with_explicit_copy():
    import shutil
    import subprocess
    from pathlib import Path

    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js not available for client control replay")
    script = Path(__file__).parents[2] / "voltlab/ui/scripts/workflow/live.js"
    # Drive the real source function with small bridge/DOM substitutes: this
    # checks dispatch and decisions, not the visual WebView rendering.
    js = r"""
const vm = require('node:vm'), assert = require('node:assert/strict'), fs = require('node:fs')
const source = fs.readFileSync(process.argv[1], 'utf8')
const start = source.indexOf('function saveWholeRecord(item) {')
const end = source.indexOf('\nasync function timelineView', start)
const calls = [], item = {file:'old.vlt'}, opened = []
let eligible = true, moved = true, canceled = false
const ctx = {
  btn:(title, fn)=>({title, fn}), el:(tag, text)=>({tag, text, children:[], append(...nodes){this.children.push(...nodes)}}),
  dialog:(title, body)=>opened.push({title, body}),
  api:async (command, payload)=>{
    calls.push([command, payload])
    if (command === 'recordSaveOptions') return {canMove:eligible}
    if (canceled) return null
    return {file:'new.vlt',opened:'same-id',archiveOriginal:'old.vlt',path:'new.vlt',
      moved:command === 'archiveRecord' && moved, reason:'locked',retained:'old.vlt',count:1,marks:1,changes:1}
  },
  recordBrowser:{warning:()=>''}, recordState:()=> 'complete',
  historyRef:x=>({file:x.file,opened:x.opened}), historyList:()=>{}, $:()=>({close:()=>{}}),
}
vm.createContext(ctx)
vm.runInContext(source.slice(start,end), ctx)
;(async ()=>{
  const actions = ctx.saveWholeRecord(item)
  assert.equal(actions.children.length, 2)
  await actions.children[0].fn()
  assert.deepEqual(calls.map(x=>x[0]), ['recordSaveOptions', 'archiveRecord'])
  assert.equal(opened.at(-1).title, '归档另存成功')
  assert.equal(item.file, 'new.vlt'); assert.equal(item.opened, 'same-id')
  eligible = false
  await ctx.saveWholeRecord({file:'external.vlt'}).children[0].fn()
  assert.equal(calls.at(-1)[0], 'copyRecord')
  assert.equal(opened.at(-1).title, '已另存整份记录')
  eligible = true; moved = false
  await ctx.saveWholeRecord({file:'still-here.vlt'}).children[0].fn()
  assert.equal(calls.at(-1)[0], 'archiveRecord')
  assert.ok(opened.at(-1).body[2].text.includes('未移动原归档'))
  const directCopy = {file:'keep.vlt'}
  const beforeCopy = calls.length
  await ctx.saveWholeRecord(directCopy).children[1].fn()
  assert.deepEqual(calls.slice(beforeCopy).map(x=>x[0]), ['copyRecord'])
  assert.equal(directCopy.file, 'keep.vlt')
  canceled = true
  const original = {file:'cancel.vlt'}
  const pending = ctx.saveWholeRecord(original)
  const beforeCancel = opened.length
  await pending.children[0].fn()
  assert.equal(original.file, 'cancel.vlt')
  assert.equal(opened.length, beforeCancel)
  assert.ok(pending.children.every(button=>!button.disabled))
})().catch(e=>{console.error(e);process.exitCode=1})
"""
    subprocess.run([node, "-e", js, str(script)], check=True, capture_output=True, text=True)
