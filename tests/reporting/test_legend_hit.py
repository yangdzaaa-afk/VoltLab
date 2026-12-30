"""Match actual rendered legend geometry to the application's double-click route."""

import json
import re
import shutil
import subprocess
from pathlib import Path
from xml.etree import ElementTree

import numpy as np
import pytest
from matplotlib.figure import Figure

from voltlab.reporting.paper import chart


def data():
    x = np.linspace(0, 2, 25)
    return (
        ("Potential (V vs. RHE)", "Current (mA)"),
        [
            ("sample-A_long-research-name-with-conditions-40mV-s.csv", x, 2 * x, None),
            ("sample-B.csv", x, 1 + x, None),
        ],
        [],
    )


def rendered(legend_pos="upper right"):
    geometry = {}
    svg = chart(
        data(),
        "svg",
        dict(legend="on", legendPos=legend_pos, xmin="0.2", xmax="1.7", ymin="0.3", ymax="3.5"),
        geometry=geometry,
    )
    root = ElementTree.fromstring(svg)
    _, _, width, height = map(float, root.attrib["viewBox"].split())
    legend = next(n for n in root.iter() if n.get("id") == "legend_1")
    # Pick the actual first line symbol, not a point inferred from our bbox.
    line_group = next(n for n in legend if (n.get("id") or "").startswith("line2d_"))
    path = next(n for n in line_group if n.tag.endswith("path"))
    x, y = map(float, re.search(r"M\s+([\d.]+)\s+([\d.]+)", path.get("d")).groups())
    return geometry, width, height, x, y


@pytest.mark.parametrize("position", ["upper right", "lower left", "best"])
def test_bbox_contains_actual_svg_legend_line_and_wrapped_text(position):
    geom, w, h, px, py = rendered(position)
    x0, y0, dx, dy = geom["box"]
    x, y = (px / w - x0) / dx, (1 - py / h - y0) / dy
    left, bottom, width, height = geom["legendBox"]
    assert width > 0 and height > 0
    assert left < x < left + width and bottom < y < bottom + height
    assert geom["x"] == [0.2, 1.7] and geom["y"] == [0.3, 3.5]


def test_legend_geometry_requires_no_extra_draw_and_clears_stale_hitbox(monkeypatch):
    draws = []
    original = Figure.draw

    def draw(figure, renderer):
        draws.append(figure)
        return original(figure, renderer)

    monkeypatch.setattr(Figure, "draw", draw)
    chart(data(), "svg", dict(legend="on"))
    normal = len(draws)
    assert normal
    draws.clear()
    geom = {}
    chart(data(), "svg", dict(legend="on"), geometry=geom)
    assert "legendBox" in geom
    assert len(draws) == normal
    chart(data(), "svg", dict(legend="off"), geometry=geom)
    assert "legendBox" not in geom


NODE = shutil.which("node")


@pytest.mark.skipif(not NODE, reason="Node.js not installed")
def test_actual_legend_double_click_preserves_zoom_and_blank_plot_resets():
    source = Path(__file__).resolve().parents[2] / "voltlab/ui/scripts/plots/navigation.js"
    geom, w, h, x, y = rendered()
    js = r"""
const assert = require('node:assert/strict'), vm = require('node:vm'), fs = require('node:fs')
const [geom, W, H, lx, ly] = JSON.parse(process.argv[2])
let editor = 0, schedules = 0, handBusy = false, pending = false
const listeners = {}, elements = new Map(), fields = new Map()
const node = id => {
  if (!elements.has(id)) elements.set(id, {
    hidden: id === 'selection', disabled: false, dataset: {},
    classList: {contains: cls => cls === 'pending' && pending, toggle(){}, remove(){}},
    setAttribute(){}, addEventListener(name, fn){listeners[id+':'+name]=fn},
    click(){if (!this.disabled) this.onclick?.()}
  })
  return elements.get(id)
}
const field = k => {
  if (!fields.has(k)) fields.set(k,{value:''})
  return fields.get(k)
}
for (const [k,v] of Object.entries({xmin:'0.2',xmax:'1.7',ymin:'0.3',ymax:'3.5'})) field(k).value=v
node('styleForm').elements={namedItem:field}
node('canvas').getBoundingClientRect=()=>({left:17,top:23,width:1000,height:600})
Object.assign(node('plot'), {naturalWidth:W,naturalHeight:H,hasAttribute:()=>true})
node('curveAppearance').onclick=()=>editor++
const ctx={ $:node, view:'curve', axes:geom,
  chartNotes:{cancel(){},dragging:()=>false}, hand:{busy:()=>handBusy},
  bind:(id,fn)=>node(id).onclick=fn, schedule:()=>schedules++,
  document:{addEventListener(){},querySelector:()=>null},window:{addEventListener(){}},
  checked:()=>[],activeSteps:()=>[] }
vm.createContext(ctx)
vm.runInContext(fs.readFileSync(process.argv[1],'utf8')+';plotNav.attach()',ctx)
// Canvas deliberately contains horizontal letterboxing around the actual image.
const scale=Math.min(1000/W,600/H), xmargin=(1000-W*scale)/2, ymargin=(600-H*scale)/2
function click(px,py,button=0){
  listeners['canvas:dblclick']({button,clientX:17+xmargin+px*scale,clientY:23+ymargin+py*scale})
}
const values=()=>['xmin','xmax','ymin','ymax'].map(k=>field(k).value)
const initial=values()
click(lx,ly)
assert.equal(editor,1)
assert.deepEqual(values(),initial)
assert.equal(schedules,0)
pending=true
click(lx,ly)
pending=false
handBusy=true
click(lx,ly)
handBusy=false
ctx.axes.managed=true
click(lx,ly)
ctx.axes.managed=false
node('curveAppearance').disabled=true
click(lx,ly)
node('curveAppearance').disabled=false
click(lx,ly,2)
assert.equal(editor,1)
assert.deepEqual(values(),initial)
assert.equal(schedules,0)
const [a,b,c,d]=geom.box
// Blank lower-left quadrant lies outside the upper-right legend.
click((a+c*0.15)*W,(1-b-d*0.15)*H)
assert.deepEqual(values(),['','','',''])
assert.equal(schedules,1)
node('previousRange').click()
assert.deepEqual(values(),initial)
assert.equal(schedules,2)
delete ctx.axes.legendBox
// Same point on a plot with hidden legend now triggers normal reset.
click(lx,ly)
assert.deepEqual(values(),['','','',''])
assert.equal(editor,1)
assert.equal(schedules,3)
"""
    subprocess.run(
        [NODE, "-e", js, str(source), json.dumps([geom, w, h, x, y])],
        capture_output=True,
        text=True,
        check=True,
    )
