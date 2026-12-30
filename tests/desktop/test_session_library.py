"""Current-window receive membership: no real hardware or user data."""

import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

from voltlab.desktop.app import Api
from voltlab.workflow import sessions

from .test_capture import call, parameters, wait


def origins(rows):
    return [row[-1].get("sessionReceived") if isinstance(row[-1], dict) else None for row in rows]


def test_current_window_receives_and_old_records_are_distinct(monkeypatch, tmp_path):
    monkeypatch.setattr(sessions, "home", lambda: tmp_path / "history")
    api = Api()
    try:
        prior, _ = call(api, "receiveTest", "whole")
        assert origins(prior) == [None]
        for source, channel, count in [("whole", 0, 1), ("swv", 2, 3)]:
            before = len(api._items)
            start = call(api, "captureStart", parameters(api, source, channel))
            assert start["ids"] == [before + channel]  # the default view is one curve
            assert origins(start["files"])[before:] == [None] * count  # provisional rows
            result = wait(api, lambda info: info["state"] != "running")
            assert result["library"]["ids"] == start["ids"]
            assert origins(result["library"]["files"])[before:] == ["offline"] * count
            assert call(api, "poll")["library"]["ids"] == start["ids"]
            assert len(api._items) == before + count
        assert origins(api._list()) == [None, "offline", "offline", "offline", "offline"]

        record = next(item for item in call(api, "recordings") if item["count"] == 1)
        (rows, ids), _, _ = call(api, "restore", record["file"])
        assert origins(rows) == [None, "offline", "offline", "offline", "offline", None]
        assert ids == [5]
        np.testing.assert_array_equal(api._items[1][1][1], api._items[5][1][1])
        assert "sessionReceived" not in (api._items[1][0].metadata or {})

        # Reopening in a fresh window is ordinary history, no matter how recently
        # the source record was acquired in the first window.
        another = Api()
        (rows, _), _, _ = call(another, "restore", record["file"])
        assert origins(rows) == [None]
        call(api, "clear")
        assert not api._list() and not api._session_received
        rows, _ = call(api, "receiveTest", "whole")
        assert origins(rows) == [None]  # the reused index is not stale
    finally:
        if api._session:
            api._session.close()


def test_device_marker_only_on_completed_publish_no_device_contact():
    api = Api()
    call(api, "receiveTest", "whole")
    item = api._items[0]
    work = api._capture
    work.instrument = True
    work.pending = True
    assert work.publish(api, [], 0, {})["ids"] == []
    assert origins(api._list()) == [None]

    work.pending = True
    reply = work.publish(api, [item], 0, {})
    assert reply["ids"] == [1]
    assert origins(reply["files"]) == [None, "device"]
    assert origins(api._list([item])) == [None]
    assert "sessionReceived" not in (item[0].metadata or {})


@pytest.mark.skipif(not shutil.which("node"), reason="Node.js for offline UI behavior proof")
def test_session_filter_keeps_selected_curves_and_stable_indices():
    source = Path(__file__).resolve().parents[2] / "voltlab/ui/scripts/shell/library_filter.js"
    js = """
const vm = require('node:vm'), assert = require('node:assert/strict'), fs = require('node:fs')
const ctx = vm.createContext({assert})
vm.runInContext(`
let files=[['imported','E'], ['new LS','E',2,null,'LSV',null,{sessionReceived:'device'}],
 ['new CV','E',3,null,'CV','trial',{trial:true,sessionReceived:'offline'}]]
let selected=[0,1]
const controls={
  libraryScope:{value:'all',options:[{},{},{}]},
  filter:{value:''},libraryFilterStatus:{hidden:true},
  files:{children:files.map(row=>({textContent:row[0],hidden:false}))}
}
const $=id=>controls[id]
const checked=()=>selected
const hidden=()=>controls.files.children.map(line=>line.hidden)
`,ctx)
vm.runInContext(fs.readFileSync(process.argv[1],'utf8'),ctx)
vm.runInContext(`
libraryFilter.refresh([1])
assert.equal(controls.libraryScope.options[1].text,'本次接收 (2)')
assert.equal(libraryFilter.label(files[1]),'本次设备采集')
assert.equal(libraryFilter.label(files[2]),'本次离线接收')
controls.libraryScope.value='received';libraryFilter.apply()
assert.deepEqual(hidden(),[true,false,false])
assert.deepEqual(selected,[0,1])
assert.match(controls.libraryFilterStatus.textContent,/1 条已选曲线/)
controls.filter.value='CV';libraryFilter.apply()
assert.deepEqual(hidden(),[true,true,false])
assert.match(controls.libraryFilterStatus.textContent,/2 条已选曲线/)
controls.filter.value='';controls.libraryScope.value='other';libraryFilter.apply()
assert.deepEqual(hidden(),[false,true,true])
libraryFilter.refresh([1]);assert.equal(controls.libraryScope.value,'all')
assert.deepEqual(hidden(),[false,false,false])
assert.equal(controls.libraryFilterStatus.hidden,true)
`,ctx)
"""
    subprocess.run(
        [shutil.which("node"), "-e", js, str(source)], check=True, capture_output=True, text=True
    )
