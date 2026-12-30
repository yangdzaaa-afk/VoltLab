"""Compatibility checks happen before the picker; no COM simulation claims host support."""

import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

from voltlab.data import TraceName
from voltlab.desktop import dialogs
from voltlab.desktop.app import Api, lock
from voltlab.desktop.controllers import origin_export
from voltlab.reporting.origin import runtime
from voltlab.workflow.pipeline import prepare


def trace(name, x=(0.0, 0.5, 1.0), y=(0.001, 0.002, 0.003), kind="E", method="LSV", f=None):
    n = TraceName(name)
    n.technique = method
    return n, (kind, np.array(x, dtype=float), np.array(y, dtype=float), f)


def setup(items, options):
    api = Api()
    api._add(items)
    return api, {"ids": list(range(len(items))), "o": options}


@pytest.mark.parametrize(
    "case,reason",
    [
        ("many-curves", "多栏图例"),
        ("narrow-log", "窄范围对数轴"),
        ("unsafe-label", "变量引用"),
        ("annotations", "标注"),
        ("missing-component", "未发现 Orglab"),
    ],
)
def test_incompatible_real_view_never_opens_picker_or_worker(monkeypatch, case, reason):
    options = dict(mode="raw", basis="rhe", paper={"legend": "on", "unit": "A"})
    items = [trace("sample")]
    if case == "many-curves":
        # Four columns remain unsupported even after the separate 2/3-column
        # product gate is pinned. The unpinned 2-column gate has its own test.
        items = [trace(f"curve{i}") for i in range(22)]
    elif case == "narrow-log":
        items = [
            trace(
                "eis.csv", range(7), np.arange(7) + 0.1, "Z", "EIS", np.array([1, 2, 5, 10, 20, 50, 100])
            )
        ]
        options = dict(mode="bode", paper=dict(rangeX="Frequency (Hz)", xmin="1.5", xmax="8"))
    elif case == "unsafe-label":
        items = [trace("literal$(1+1).csv")]
    elif case == "annotations":
        labels = prepare(items, options)[0]
        options["paper"]["annotations"] = dict(
            labels=list(labels),
            items=[dict(text="Sample-A", color="#1f405f", x=0.5, y=0.002, dx=0.17, dy=0.1)],
        )
    monkeypatch.setattr(runtime.standalone_route, "_backend", lambda: None)
    monkeypatch.setattr(runtime, "unavailable", lambda: reason if case == "missing-component" else "")
    monkeypatch.setattr(
        dialogs, "select_destination", lambda _: pytest.fail("picker opened before preflight")
    )
    monkeypatch.setattr(
        runtime, "encode", lambda _: pytest.fail("worker called after rejected preflight")
    )
    api, payload = setup(items, options)
    reply = api.call("opju", payload)
    assert not reply["ok"]
    assert reply["error"].startswith(origin_export.PREFLIGHT)
    assert reason in reply["error"]


def test_success_uses_single_render_and_same_frozen_view_after_picker(monkeypatch, tmp_path):
    name, data = trace("single")
    options = dict(mode="raw", basis="original", paper={"xmin": 0.12, "xmax": 0.8})
    api, payload = setup([(name, data)], options)
    order = []
    original_build = origin_export.specification.build
    original_validate = runtime.validate
    out = tmp_path / "native.opju"
    seen_spec = []

    def build(*args, **kwargs):
        assert lock.locked()
        order.append("render")
        return original_build(*args, **kwargs)

    def validate(spec):
        assert not lock.locked()
        order.append("validate")
        seen_spec.append(spec)
        original_validate(spec)

    def pick(_):
        assert not lock.locked()
        order.append("picker")
        # The displayed values might have changed while a modal picker waited.
        data[1][0] = 9
        payload["o"]["paper"]["xmin"] = -1
        return out

    def encode(spec):
        assert not lock.locked()
        order.append("worker")
        assert spec is seen_spec[0]
        np.testing.assert_array_equal(spec["raw"][0][2][0], [0.0, 0.5, 1.0])
        np.testing.assert_allclose(spec["native"]["x"]["limits"], [0.12, 0.8])
        return b"worker simulated for bridge test only"

    monkeypatch.setattr(runtime, "unavailable", lambda: "")
    monkeypatch.setattr(origin_export.specification, "build", build)
    monkeypatch.setattr(runtime, "validate", validate)
    monkeypatch.setattr(dialogs, "select_destination", pick)
    monkeypatch.setattr(runtime, "encode", encode)
    reply = api.call("opju", payload)
    assert reply["ok"], reply
    assert order == ["render", "validate", "picker", "worker"]
    assert out.read_bytes() == b"worker simulated for bridge test only"


NODE = shutil.which("node")
SCRIPT = Path(__file__).resolve().parents[2] / "voltlab/ui/scripts/shell/export_preferences.js"
JS = r"""
const assert=require('node:assert/strict')
const vm=require('node:vm')
const fs=require('node:fs')
const ctx=vm.createContext({assert})
vm.runInContext(fs.readFileSync(process.argv[1],'utf8'),ctx)
vm.runInContext(`
class Element {
  constructor(tag,text=''){this.tag=tag;this.textContent=text;this.children=[]}
  prepend(node){this.children.unshift(node)}
  setAttribute(){}
}
const el=(tag,text)=>new Element(tag,text)
const btn=(text,fn)=>Object.assign(el('button',text),{click:fn})
const modal={open:false,close(){this.open=false}}
const visibleButton={disabled:false}
const $=id=>id==='box'?modal:visibleButton
const dialog=(title,nodes)=>Object.assign(modal,{open:true,title,nodes})
const messages=[],calls=[]
const status=(text,error)=>messages.push({text,error})
const tools=()=>{}
let english=false
const uiLanguage={label:(zh,en)=>english?en:zh}
const state={formats:['opju'],available:['opju','png','svg','pdf','xlsx'],unavailable:{},warning:''}
let view={ids:[0,1],o:{paper:{xmin:'0'}}}, failure='preflight', cancelled=false
const payload=()=>JSON.parse(JSON.stringify(view))
const api=async(cmd,p)=>{
  calls.push([cmd,p]);
  if(cmd==='readExportPreferences')return JSON.parse(JSON.stringify(state));
  assert(state.available.includes(cmd),'unsupported format dispatched: '+cmd);
  if(cmd==='opju'&&failure==='preflight')throw Error('OPJU 导出前检查未通过：多栏图例尚未通过验证');
  if(cmd==='opju'&&failure==='com')throw Error('Orglab 写入失败');
  if(cancelled)return '已取消';
  return '已保存到 current.'+cmd;
}
const action=(text)=>modal.nodes.find(n=>n.tag==='button'&&n.textContent.includes(text))
const formats=()=>calls.filter(([cmd])=>['opju','png','svg','pdf','xlsx'].includes(cmd)).map(([cmd])=>cmd)
`,ctx)
;(async()=>await vm.runInContext(`(async()=>{
  // Current chart is incompatible. A failure opens only the explicit choice,
  // not any fallback save request; preferences do not change.
  await preferredExport();assert.deepEqual(formats(),['opju'])
  assert.match(modal.title,/当前图兼容性/)
  assert(modal.nodes.some(n=>n.textContent.includes('多栏图例')))
  assert(modal.nodes.some(n=>n.textContent.includes('未打开保存位置')))
  await action('本次另选：PNG').click()
  assert.deepEqual(formats(),['opju','png']);assert.deepEqual(state.formats,['opju'])
  assert.deepEqual(calls.at(-1)[1],view)
  calls.length=0;await preferredExport();view.o.paper.xmin='0.5'
  await action('本次另选：SVG').click()
  assert.deepEqual(formats(),['opju']);assert(messages.at(-1).text.includes('当前图已变化'))
  assert(messages.at(-1).error)
  // When OPJU and PNG are both preferred, the other selected format remains
  // an explicit combined option. Cancelling the picker does not fallback.
  calls.length=0;state.formats=['opju','png'];await preferredExport()
  assert.deepEqual(formats(),['opju']);await action('仅导出').click()
  assert.deepEqual(formats(),['opju','png']);assert.deepEqual(state.formats,['opju','png'])
  calls.length=0;failure=null;cancelled=true;await preferredExport()
  assert.deepEqual(formats(),['opju']);assert(!modal.open)
  cancelled=false;failure='com';calls.length=0;await preferredExport()
  assert.deepEqual(formats(),['opju']);assert(!modal.open)
  assert(messages.at(-1).text.includes('Orglab 写入失败'))
  // Runtime availability failure is handled without invoking even OPJU;
  // English text and the backend reason are preserved, and alternatives are
  // one-time explicit choices, not default preference edits.
  calls.length=0;english=true;state.formats=['opju'];state.available=['svg','xlsx'];state.unavailable={opju:'缺少组件'}
  await preferredExport();assert.deepEqual(formats(),[]);assert.match(modal.title,/Availability/)
  assert(action('Choose for this export: SVG'))
  assert(!action('Choose for this export: PNG'))
  await action('Choose for this export: SVG').click()
  assert.deepEqual(formats(),['svg']);assert.deepEqual(state.formats,['opju'])
})()`,ctx))().catch(e=>{console.error(e);process.exitCode=1})
"""


@pytest.mark.skipif(not NODE, reason="Node is required to exercise the actual export controller")
def test_explicit_alternatives_and_stale_view_are_safe():
    subprocess.run([NODE, "-e", JS, str(SCRIPT)], check=True, timeout=20)
