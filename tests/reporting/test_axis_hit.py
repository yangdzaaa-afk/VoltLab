"""Use actual drawn axis text/line geometry to exercise existing style controls."""

import json
import re
import shutil
import subprocess
from pathlib import Path
from xml.etree import ElementTree

import numpy as np
import pytest

from voltlab.reporting.paper import chart


def rendered(reverse=False):
    g = {}
    x = np.linspace(0, 2, 21)
    settings = dict(
        xmin="0.2",
        xmax="1.7",
        xstep="0.5",
        ymin="0.3",
        ymax="3.5",
        ystep="1",
        xOrder="reverse" if reverse else "normal",
    )
    svg = chart(
        (("Potential (V vs. RHE)", "Current (mA)"), [("sample", x, x * 2, None)], []),
        "svg",
        settings,
        geometry=g,
    )
    root = ElementTree.fromstring(svg)
    _, _, w, h = map(float, root.attrib["viewBox"].split())
    points = {}
    for axis, kind, label in (
        ("x", "title", "Potential (V vs. RHE)"),
        ("x", "tick", "0.5"),
        ("y", "title", "Current (mA)"),
        ("y", "tick", "1"),
    ):
        match = re.search(
            rf'<!-- {re.escape(label)} -->\s*<g transform="translate\(([\d.]+) ([\d.]+)\)([^"]*)"',
            svg.decode(),
        )
        assert match, label
        px, py = map(float, match.groups()[:2])
        # A real glyph baseline anchor from the SVG; move a little toward the
        # ink rather than using a point inferred from our reported hitbox.
        points[axis + kind] = [px + (-1 if "rotate(-90)" in match[3] else 1), py - 1]
    return g, w, h, points


@pytest.mark.parametrize("reverse", [False, True])
def test_actual_svg_axis_glyphs_and_visible_tick_positions(reverse):
    g, w, h, points = rendered(reverse)
    x0, y0, dx, dy = g["box"]
    for axis in ("x", "y"):
        hit = g["axisHits"][axis]
        assert len(hit["ticks"]) == 3  # no tick labels outside fixed axis limits
        for kind in ("title", "tick"):
            px, py = points[axis + kind]
            x, y = (px / w - x0) / dx, (1 - py / h - y0) / dy
            boxes = [hit["title"]] if kind == "title" else hit["ticks"]
            assert any(a <= x <= a + b and c <= y <= c + d for a, c, b, d in boxes)
    assert g["axisHits"]["x"]["line"] == pytest.approx([0, 0, 1, 0])
    assert g["axisHits"]["y"]["line"] == pytest.approx([0, 0, 0, 1])


NODE = shutil.which("node")


@pytest.mark.skipif(not NODE, reason="Node.js not installed")
def test_double_click_actual_axis_labels_uses_existing_settings_and_preserves_zoom():
    base = Path(__file__).resolve().parents[2] / "voltlab/ui/scripts/plots"
    g, w, h, points = rendered()
    js = r"""
const assert = require('node:assert/strict'), vm = require('node:vm'), fs = require('node:fs')
const [g,W,H,points] = JSON.parse(process.argv[3])
let schedules=0, focused=[], selected=[], scrolled=[], opened=0, focusMode=true, pending=false
let handBusy=false, noteDrag=false
const listeners={}, elements=new Map(), fields=new Map()
const node = id => {
  if (!elements.has(id)) elements.set(id,{
    hidden:id==='selection', disabled:false, dataset:{},
    classList:{contains:cls=>cls==='pending'&&pending,toggle(){},remove(){}},setAttribute(){},
    addEventListener(name,fn){listeners[id+':'+name]=fn},click(){if(!this.disabled)this.onclick?.()}
  })
  return elements.get(id)
}
const field = k => {
  if (!fields.has(k)) fields.set(k,{
    value:'',focus:()=>focused.push(k),select:()=>selected.push(k),scrollIntoView:()=>scrolled.push(k)
  })
  return fields.get(k)
}
for (const [k,v] of Object.entries({xmin:'0.2',xmax:'1.7',ymin:'0.3',ymax:'3.5'})) field(k).value=v
node('styleForm').elements={namedItem:field}
node('canvas').getBoundingClientRect=()=>({left:17,top:23,width:1000,height:600})
Object.assign(node('plot'),{naturalWidth:W,naturalHeight:H,hasAttribute:()=>true})
node('focus').onclick=()=>{focusMode=false}
const ctx={
  $:node, view:'curve', axes:g,
  chartNotes:{cancel(){},dragging:()=>noteDrag},hand:{busy:()=>handBusy},
  bind:(id,fn)=>node(id).onclick=fn,schedule:()=>schedules++,
  document:{body:{classList:{contains:cls=>cls==='focus'&&focusMode}},addEventListener(){},querySelector:()=>null},
  window:{addEventListener(){}},panel:show=>{assert(show);opened++},checked:()=>[],activeSteps:()=>[]
}
vm.createContext(ctx)
vm.runInContext(fs.readFileSync(process.argv[1],'utf8'),ctx)
vm.runInContext(fs.readFileSync(process.argv[2],'utf8')+';plotNav.attach()',ctx)
const scale=Math.min(1000/W,600/H), xmargin=(1000-W*scale)/2, ymargin=(600-H*scale)/2
function click(px,py,button=0){
  listeners['canvas:dblclick']({button,clientX:17+xmargin+px*scale,clientY:23+ymargin+py*scale})
}
const [a,b,c,d]=g.box
function axClick(x,y){click((a+c*x)*W,(1-b-d*y)*H)}
const values=()=>['xmin','xmax','ymin','ymax'].map(k=>field(k).value)
const initial=values()
click(...points.xtitle)
assert(!focusMode)
assert.equal(node('typeSettings').open,true)
click(...points.ytitle)
click(...points.xtick)
click(...points.ytick)
axClick(.5,0)
axClick(0,.5)
assert.deepEqual(focused,['xLabel','yLabel','xmin','ymin','xmin','ymin'])
assert.deepEqual(selected,focused);assert.deepEqual(scrolled,focused)
assert.equal(opened,6);assert.equal(schedules,0);assert.deepEqual(values(),initial)
// Ambiguous corner or stale/active editing cannot open the wrong controls or reset range.
axClick(0,0)
pending=true;click(...points.xtitle);pending=false
handBusy=true;click(...points.ytick);handBusy=false
noteDrag=true;click(...points.xtick);noteDrag=false
node('selection').hidden=false;click(...points.ytitle);node('selection').hidden=true
click(...points.xtick,2)
// An oversized title may extend off the figure; letterbox outside the rendered
// page is never an editable target, even if inside the off-page artist extent.
const savedTitle=g.axisHits.y.title
g.axisHits.y.title=[-a/c-0.1,0,0.1,1]
click(-0.01*W,(1-b-d*0.5)*H)
g.axisHits.y.title=savedTitle
assert.equal(opened,6);assert.equal(schedules,0);assert.deepEqual(values(),initial)
// Ordinary interior point, even fairly close to the line but beyond hit tolerance, still resets.
axClick(.5,0.03)
assert.equal(opened,6);assert.equal(schedules,1);assert.deepEqual(values(),['','','',''])
node('previousRange').click()
assert.deepEqual(values(),initial);assert.equal(schedules,2)
"""
    proc = subprocess.run(
        [
            NODE,
            "-e",
            js,
            str(base / "appearance.js"),
            str(base / "navigation.js"),
            json.dumps([g, w, h, points]),
        ],
        check=False,
        text=True,
        capture_output=True,
    )
    assert proc.returncode == 0, proc.stderr
