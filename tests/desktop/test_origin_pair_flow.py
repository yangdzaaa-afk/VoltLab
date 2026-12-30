"""Exercise the real UI payload and read-only candidate bridge, never a native export."""

import base64
import copy
import json
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

from tools.verify.origin.reopen import examples
from voltlab.desktop import dialogs
from voltlab.desktop.app import Api, lock
from voltlab.reporting.origin import pair, runtime, specification
from voltlab.workflow.pipeline import prepare

NODE = shutil.which("node")
PREVIEW = Path(__file__).resolve().parents[2] / "voltlab/ui/scripts/shell/preview.js"

PAYLOAD = r"""
const fs=require('node:fs'),vm=require('node:vm')
const request=JSON.parse(process.argv[2])
const ctx=vm.createContext({request, FormData:class {
  [Symbol.iterator](){return Object.entries(request.options)[Symbol.iterator]()}
}})
vm.runInContext(fs.readFileSync(process.argv[1],'utf8'),ctx)
console.log(vm.runInContext(`
const files=request.files, view='curve', playing=false, linked=null
const checked=()=>request.ids, $=()=>({value:'100'})
const ref=()=>request.ref, paper=()=>request.paper
const conditionScope={area:()=>request.area, mode:()=>'common'}
const internalSelection=()=>false, we1Selection=()=>false, activeSteps=()=>[]
JSON.stringify(payload())
`,ctx))
"""


def forbidden(*_args, **_kw):
    pytest.fail("A read-only candidate opened a file picker or worker")


@pytest.mark.skipif(not NODE, reason="Node needed to replay real UI payload")
def test_actual_ui_payload_to_candidate_api_keeps_fit_view_and_source(monkeypatch, tmp_path):
    _, items, opts = list(examples())[-1]
    # Keep a visible narrow fitted viewport, not a potential range for raw LSV.
    options = dict(opts, paper=dict(rangeX="log(|j| / mA cm⁻²)", xmin="0.1", xmax="1.9"))
    prepared = prepare(copy.deepcopy(items), copy.deepcopy(options))
    options["paper"]["rangeX"] = prepared[0][0]
    request = dict(
        files=[["sample", "E"]],
        ids=[0],
        options={k: v for k, v in options.items() if k != "paper"},
        ref=None,
        paper=options["paper"],
        area=options["area"],
    )
    actual = subprocess.check_output([NODE, "-e", PAYLOAD, str(PREVIEW), json.dumps(request)], text=True)
    payload = json.loads(actual)
    api = Api()
    api._add(items)
    monkeypatch.setattr(dialogs, "select_destination", forbidden)
    monkeypatch.setattr(runtime, "encode", forbidden)
    monkeypatch.setattr(runtime, "unavailable", lambda: "no Orglab")
    monkeypatch.setattr(runtime.standalone_route, "_backend", lambda: None)
    before = copy.deepcopy(payload)
    result = api.call("previewOriginPair", payload)
    assert result["ok"], result
    assert payload == before
    value = result["value"]
    assert not value["nativeAvailable"]
    source, fit = value["views"]
    assert source["role"] == "source" and fit["role"] == "fit"
    assert source["sources"] == fit["sources"]
    expected, png = specification.build(
        prepare(copy.deepcopy(items), copy.deepcopy(payload["o"])), items, payload["o"]
    )
    assert base64.b64decode(fit["image"]) == png
    assert fit["limits"] == [expected["native"][axis]["limits"] for axis in "xy"]
    assert source["limits"][0] != fit["limits"][0]
    assert source["labels"] != fit["labels"]
    assert base64.b64decode(source["image"]).startswith(b"\x89PNG")
    assert source["curves"] == 1 and fit["curves"] == 2
    # Standard user-facing format settings and stable single export unchanged.
    from voltlab.workflow import sessions

    monkeypatch.setattr(sessions, "home", lambda: tmp_path / "Sessions")
    assert "previewOriginPair" not in api.call("readExportPreferences", {})["value"]["available"]


def test_pair_cdl_freezes_only_selected_inputs_and_partial_metadata(monkeypatch):
    _, items, options = next(case for case in examples() if case[0] == "Cdl")
    items[0][0].metadata["阶段快照"] = True
    api = Api()
    api._add(items)
    selected = [1, 0, 2, 4]
    payload = {"ids": selected, "o": options}
    monkeypatch.setattr(dialogs, "select_destination", forbidden)
    monkeypatch.setattr(runtime, "encode", forbidden)
    original = pair.prepare_views

    def mutate_after_freeze(frozen_items, frozen_options, **kwargs):
        assert lock.locked()
        assert len(frozen_items) == len(selected)
        assert frozen_items[0][0] == items[1][0]
        assert frozen_items[0][1][1][0] == items[1][1][1][0]
        assert not np.shares_memory(frozen_items[0][1][1], items[1][1][1])
        result = original(frozen_items, frozen_options, **kwargs)
        source, fit = result[0]
        assert len(source["raw"]) == len(fit["raw"]) == len(selected)
        return result

    monkeypatch.setattr(pair, "prepare_views", mutate_after_freeze)
    result = api.call("previewOriginPair", payload)
    assert result["ok"], result
    a, b = result["value"]["views"]
    assert a["partial"] and b["partial"]
    assert a["curves"] == len(selected) and b["curves"] == 2
    assert len(a["sources"]) == len(selected)
    assert a["sources"] == b["sources"]


def test_candidate_refuses_undefined_association_and_partial_view(monkeypatch):
    _, items, opts = list(examples())[-1]
    api = Api()
    api._add(items)
    monkeypatch.setattr(pair, "workbook", forbidden)
    monkeypatch.setattr(runtime, "encode", forbidden)
    result = api.call("previewOriginPair", {"ids": [0], "o": dict(opts, mode="raw")})
    assert not result["ok"] and "关联" in result["error"]
    result = api.call("previewOriginPair", {"ids": [0], "o": dict(opts, limit=50)})
    assert not result["ok"] and "完整记录" in result["error"]
