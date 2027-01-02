"""Check the actual static UI presentation without touching experiment selections."""

import json
import re
import shutil
import subprocess
from html.parser import HTMLParser
from pathlib import Path

import pytest

UI = Path(__file__).resolve().parents[2] / "voltlab" / "ui"
SCRIPT = UI / "scripts" / "shell" / "localization.js"
ATTRS = ("title", "placeholder", "aria-label", "alt", "label")
HAN = re.compile(r"[\u3400-\u9fff]")
VOID = {
    "meta",
    "link",
    "img",
    "input",
    "br",
    "hr",
    "source",
    "wbr",
    "area",
    "base",
    "col",
    "embed",
    "param",
    "track",
}


class StaticMarkup(HTMLParser):
    """Associate direct text and translated attributes with the authored element."""

    def __init__(self):
        super().__init__()
        self.nodes, self.stack = [], []

    def handle_starttag(self, tag, attributes):
        node = {"tag": tag, "attrs": dict(attributes), "text": []}
        self.nodes.append(node)
        if tag not in VOID:
            self.stack.append(node)

    def handle_startendtag(self, tag, attributes):
        self.handle_starttag(tag, attributes)
        if tag not in VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        for idx in range(len(self.stack) - 1, -1, -1):
            if self.stack[idx]["tag"] == tag:
                del self.stack[idx:]
                return

    def handle_data(self, text):
        if self.stack:
            self.stack[-1]["text"].append(text)


def markup():
    parsed = StaticMarkup()
    parsed.feed((UI / "index.html").read_text(encoding="utf-8"))
    return parsed.nodes


def test_every_authored_chinese_static_label_has_an_explicit_english_pair():
    marked = 0
    for node in markup():
        attrs = node["attrs"]
        if attrs.get("id") == "languagePreview":
            # Show the short language code, with the scope of translation in its tooltip.
            assert "".join(node["text"]) == "EN"
            assert "in Chinese" in attrs["title"]
            continue
        text = [part for part in node["text"] if HAN.search(part)]
        fields = dict((attr, attrs[attr]) for attr in ATTRS if HAN.search(attrs.get(attr) or ""))
        if text:
            assert len(text) == 1, node
            if node["tag"] == "option":
                assert "value" in attrs, "Option text must not double as a scientific value"
            fields["text"] = text[0]
        for field in fields:
            english = attrs.get("data-ui-" + field)
            assert english and not HAN.search(english), node
            marked += 1
    assert marked >= 500  # fixed markup coverage; not a claim about dynamic results


NODE_HARNESS = r"""
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm')
const plain=JSON.parse(fs.readFileSync(0,'utf8'))
function element(d) {
  const attributes = {...d.attrs}
  return {
    localName:d.tag, attributes, hidden:d.attrs.hidden !== undefined,
    childNodes:d.text.map(nodeValue=>({nodeType:3,nodeValue})),
    title:d.attrs.title||'', value:d.attrs.value, isConnected:true,
    getAttribute(k){return this.attributes[k] ?? null},
    hasAttribute(k){return Object.hasOwn(this.attributes,k)},
    setAttribute(k,v){this.attributes[k]=v; if(k==='title')this.title=v},
    removeAttribute(k){delete this.attributes[k]},
    get textContent(){return this.childNodes.map(n=>n.nodeValue||'').join('')},
    set textContent(s){this.childNodes=[{nodeType:3,nodeValue:s}]},
  }
}
const nodes=plain.map(element), byId=id=>nodes.find(n=>n.attributes.id===id)
const marked=n=>Object.keys(n.attributes).some(k=>k.startsWith('data-ui-'))
const document={querySelectorAll(s){assert(s.includes('[data-ui-text]')); return nodes.filter(marked)}}
const initial=nodes.map(n=>({text:n.textContent,attr:{...n.attributes},value:n.value}))
let language='zh-CN', callbacks=[]
const context=vm.createContext({
  document,$:byId,api:async()=>({language,warning:''}),status(){},
  refreshPlanningLabels:()=>callbacks.push('planning'),
  refreshAnalysisLanguage:()=>callbacks.push('analysis'),
  localizeFileLibrary:()=>callbacks.push('files'),
})
vm.runInContext(fs.readFileSync(process.argv[1],'utf8'),context)
const load=()=>vm.runInContext('uiLanguage.load()',context)
;(async()=>{
  // A data-bearing dynamic label must not be overwritten even if marked static.
  const dynamic=byId('plotName'), sample=byId('name')
  dynamic.textContent='样品 A · 0.8 V'
  sample.value='自动选择' // identical to a legitimate Chinese option, but it is a sample
  await load()
  language='en-navigation-preview'
  await load()
  assert.equal(byId('wave').textContent,'Experiment')
  assert.equal(byId('kind').value,initial[nodes.indexOf(byId('kind'))].value)
  assert.equal(byId('languagePreview').hidden,false)
  assert.equal(dynamic.textContent,'样品 A · 0.8 V')
  assert.equal(sample.value,'自动选择')
  for(const [i,node] of nodes.entries()) {
    const start=initial[i], attrs=start.attr
    if ('data-ui-text' in attrs && node!==dynamic) assert(node.textContent.includes(attrs['data-ui-text']),node.localName+': '+node.textContent)
    for(const name of ['title','placeholder','aria-label','alt','label']) {
      if ('data-ui-'+name in attrs) assert.equal(node.getAttribute(name),attrs['data-ui-'+name])
    }
    if(node!==sample) assert.equal(node.value,start.value)
  }
  language='zh-CN'
  await load()
  assert.equal(byId('languagePreview').hidden,true)
  assert.equal(dynamic.textContent,'样品 A · 0.8 V')
  for(const [i,node] of nodes.entries()) {
    const start=initial[i]
    if(node!==dynamic) assert.equal(node.textContent,start.text)
    for(const name of ['title','placeholder','aria-label','alt','label']) {
      if ('data-ui-'+name in start.attr) assert.equal(node.getAttribute(name),start.attr[name])
    }
    if(node!==sample) assert.equal(node.value,start.value)
  }
  assert.deepEqual(callbacks,Array(3).fill(['planning','analysis','files']).flat())
})().catch(e=>{console.error(e);process.exitCode=1})
"""


@pytest.mark.skipif(not shutil.which("node"), reason="Node is required to verify UI text switching")
def test_all_static_pairs_switch_and_restore_without_changing_values_or_dynamic_data():
    subprocess.run(
        ["node", "-e", NODE_HARNESS, str(SCRIPT)],
        input=json.dumps(markup(), ensure_ascii=False),
        encoding="utf-8",
        check=True,
        timeout=20,
    )
