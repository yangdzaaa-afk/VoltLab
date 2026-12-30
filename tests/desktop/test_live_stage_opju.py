"""Real live API, specification, transfer, validation and isolated worker boundary.

The worker process is a Linux substitute for Windows' Orglab only; it does not
claim actual COM encoding or native graph reopening on this host.
"""

import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from tests.desktop import test_capture
from tests.desktop.test_capture import call, parameters, setup_file, wait
from tests.desktop.test_live_figure import frame
from voltlab.acquisition.decoders.adc import Channel
from voltlab.acquisition.framing import header, pack
from voltlab.desktop import dialogs
from voltlab.desktop.app import lock
from voltlab.desktop.controllers import origin_export
from voltlab.reporting.origin import runtime, specification, transfer
from voltlab.workflow import sessions
from voltlab.workflow.live_snapshot import STAGE

desk = test_capture.desk
FAKE = b"CPYUA " + b"fake worker output" * 100


def test_native_stage_freezes_exact_view_before_picker_and_worker(desk, tmp_path, monkeypatch):
    growing, remaining, started = setup_file(desk, tmp_path, monkeypatch, 65)
    wait(desk, lambda s: s["points"] == 28 and s["capture"]["waiting"])
    options = dict(started["options"], area=0.2, paper={"xmin": 0.01, "xmax": 0.5, "unit": "mA"})
    call(desk, "configureLive", {"ids": started["ids"], "o": options})
    request = dict(frame(desk, started), format="opju")
    figure = desk._stage_figures[-1]
    run = desk._session
    original = run.path.read_bytes()
    target = tmp_path / "current.opju"
    order, folders = [], []
    build = specification.build
    validate = runtime.validate

    def checked_build(result, items, options, **kwargs):
        assert lock.locked() and run.thread.is_alive()
        assert result is figure.result and kwargs["bounds"] == figure.bounds and kwargs["partial"]
        order.append("build")
        return build(result, items, options, **kwargs)

    def checked_validate(spec):
        assert not lock.locked()
        order.append("validate")
        return validate(spec)

    cut = len(remaining) // 3

    def pick(default):
        assert not lock.locked() and run.thread.is_alive() and run.path.read_bytes() == original
        assert "阶段" in default and default.endswith(".opju")
        order.append("pick")
        # The user waits in the native picker while more samples arrive.
        with growing.open("ab") as fp:
            fp.write(remaining[:cut])
        new = wait(desk, lambda s: s["points"] > 28 and s["capture"]["waiting"])
        assert new["state"] == "running" and run.thread.is_alive()
        return target

    def worker(args, **kwargs):
        assert not lock.locked() and run.state == "running"
        assert args[-2] == "voltlab.reporting.origin.worker" and kwargs["timeout"] == 180
        folder = Path(args[-1])
        folders.append(folder)
        order.append("worker")
        # A long-running isolated worker cannot prevent the source from
        # completing or another live API poll from returning. It must retain
        # the clicked 28-point frame even after its cache is cleared.
        with growing.open("ab") as fp:
            fp.write(remaining[cut:])
        assert wait(desk, lambda s: s["state"] == "complete")["points"] == 1000
        assert not run.stop.is_set() and desk._stage_figures is None
        sheet = transfer.read(folder)
        assert set(sheet) == {"Plot", "Raw", "Results", "Record", "View", "Style", "Text", "Fit"}
        raw, plotted = sheet["Raw"], sheet["Plot"]
        for i, a in enumerate(figure.items[0][1][1:3]):
            np.testing.assert_array_equal(raw[i][-1], a)
        assert len(raw[0][-1]) == 28
        assert len(plotted[0][-1]) == 28
        np.testing.assert_array_equal(plotted[0][-1], figure.result[1][0][1])
        np.testing.assert_array_equal(plotted[1][-1], figure.result[1][0][2])
        table = dict(zip(sheet["View"][1][-1], sheet["View"][0][-1], strict=True))
        assert [table["xmin"], table["xmax"]] == figure.geometry["x"]
        assert [table["ymin"], table["ymax"]] == figure.geometry["y"]
        rows = list(zip(*(col[-1] for col in sheet["Record"]), strict=True))
        assert ("VoltLab", "partial", "true") in rows
        assert ("Raw 1", "阶段快照", "true") in rows
        assert ("Raw 1", "快照来源记录", started["record"]) in rows
        assert ("Raw 1", "快照已提交点数", "28") in rows
        assert ("Raw 1", "接收状态", STAGE) in rows
        desc = json.loads(
            next(value for group, name, value in rows if group == "Parameters" and name == "stageExport")
        )
        assert desc["record"] == started["record"] and desc["state"] == STAGE and desc["points"] == [28]
        (folder / "figure.opju").write_bytes(FAKE)
        return SimpleNamespace(returncode=0, stderr="")

    monkeypatch.setattr(runtime, "unavailable", lambda: "")
    monkeypatch.setattr(specification, "build", checked_build)
    monkeypatch.setattr(runtime, "validate", checked_validate)
    monkeypatch.setattr(dialogs, "select_destination", pick)
    monkeypatch.setattr(runtime.subprocess, "run", worker)
    reply = call(desk, "exportStageFigure", request)
    assert reply["counts"] == [28] and reply["state"] == STAGE
    assert order == ["build", "validate", "pick", "worker"]
    assert target.read_bytes() == FAKE and all(not p.exists() for p in folders)
    final = call(desk, "poll")
    assert final["points"] == 1000 and final["draft"] and len(sessions.timeline(run.path)) == 1
    complete = sessions.load(run.path)[0][0][1]
    for raw, full in zip(figure.items[0][1][1:3], complete[1:3], strict=True):
        np.testing.assert_array_equal(raw, full[:28])
    assert not (tmp_path / "history" / target.name).exists()


def test_capability_preflight_cancel_failure_and_collision_preserve_acquisition(
    desk, tmp_path, monkeypatch
):
    growing, remaining, started = setup_file(desk, tmp_path, monkeypatch, 65)
    request = dict(frame(desk, started), format="opju")
    run = desk._session
    original = run.path.read_bytes()
    monkeypatch.setattr(dialogs, "select_destination", lambda _: pytest.fail("preflight opened picker"))
    monkeypatch.setattr(runtime.subprocess, "run", lambda *_a, **_k: pytest.fail("unexpected worker"))
    monkeypatch.setattr(
        runtime.standalone_route,
        "_backend",
        lambda: SimpleNamespace(
            unavailable=lambda kind: "" if kind == "single" else "variant not approved",
            validate=lambda *_: None,
            encode=lambda *_: FAKE,
        ),
    )
    monkeypatch.setattr(runtime, "unavailable", lambda: "未发现本机 Orglab；不自动替换")
    reply = desk.call("exportStageFigure", request)
    assert not reply["ok"] and reply["error"].startswith(origin_export.PREFLIGHT)
    assert "不自动替换" in reply["error"]
    # Even a separately approved stage catalog cannot authorize an unaccepted
    # current frame schema (and must never open the picker).
    monkeypatch.setattr(
        runtime.standalone_route,
        "_backend",
        lambda: SimpleNamespace(
            unavailable=lambda kind: "" if kind == "stage" else "variant not approved",
            validate=lambda *_: (_ for _ in ()).throw(ValueError("未验收当前阶段结构")),
            encode=lambda *_: FAKE,
        ),
    )
    reply = desk.call("exportStageFigure", request)
    assert not reply["ok"] and reply["error"].startswith(origin_export.PREFLIGHT)
    assert "未验收当前阶段结构" in reply["error"]
    monkeypatch.setattr(runtime, "unavailable", lambda: "")
    validator = runtime.validate
    monkeypatch.setattr(runtime, "validate", lambda _: (_ for _ in ()).throw(ValueError("不支持图形")))
    reply = desk.call("exportStageFigure", request)
    assert not reply["ok"] and "不支持图形" in reply["error"]
    monkeypatch.setattr(runtime, "validate", validator)
    monkeypatch.setattr(dialogs, "select_destination", lambda _: None)
    assert call(desk, "exportStageFigure", request) is None
    target = tmp_path / "stage.opju"
    monkeypatch.setattr(dialogs, "select_destination", lambda _: target)
    target.write_bytes(b"existing")
    assert not desk.call("exportStageFigure", request)["ok"] and target.read_bytes() == b"existing"
    target.unlink()
    folders = []

    def failed_worker(args, **kwargs):
        folder = Path(args[-1])
        folders.append(folder)
        assert not lock.locked()
        (folder / "figure.opju").write_bytes(FAKE)
        return SimpleNamespace(returncode=1, stderr="readback failed")

    monkeypatch.setattr(runtime.subprocess, "run", failed_worker)
    reply = desk.call("exportStageFigure", request)
    assert not reply["ok"] and "readback failed" in reply["error"] and not target.exists()

    def late_collision(args, **kwargs):
        folder = Path(args[-1])
        folders.append(folder)
        assert not lock.locked()
        (folder / "figure.opju").write_bytes(FAKE)
        target.write_bytes(b"another writer")
        return SimpleNamespace(returncode=0, stderr="")

    monkeypatch.setattr(runtime.subprocess, "run", late_collision)
    reply = desk.call("exportStageFigure", request)
    assert not reply["ok"] and "同名" in reply["error"] and target.read_bytes() == b"another writer"
    assert all(not p.exists() for p in folders) and not list(tmp_path.glob(".voltlab-*"))
    assert run.thread.is_alive() and not run.stop.is_set() and run.path.read_bytes() == original
    with growing.open("ab") as fp:
        fp.write(remaining)
    assert wait(desk, lambda s: s["state"] == "complete")["points"] == 1000


def test_standalone_stage_exact_clicked_frame_continues_acquisition(desk, tmp_path, monkeypatch):
    growing, remainder, started = setup_file(desk, tmp_path, monkeypatch, 65)
    wait(desk, lambda status: status["points"] == 28 and status["capture"]["waiting"])
    request = dict(frame(desk, started), format="opju")
    figure = desk._stage_figures[-1]
    run = desk._session
    original = run.path.read_bytes()
    target = tmp_path / "independent-stage.opju"
    cut = len(remainder) // 3
    checked = []

    def validate(book, kind):
        assert not lock.locked() and kind == "stage"
        for col, a in zip(book["Raw"][:2], figure.items[0][1][1:3], strict=True):
            np.testing.assert_array_equal(col[3], a)
        assert len(book["Raw"][0][3]) == 28
        rows = list(zip(*(c[3] for c in book["Record"]), strict=True))
        assert ("VoltLab", "partial", "true") in rows
        assert ("Raw 1", "阶段快照", "true") in rows
        checked.append(book)

    def encode(book, kind):
        assert not lock.locked() and kind == "stage" and book is checked[0]
        assert len(book["Raw"][0][3]) == 28
        # A slow standalone writer also cannot stop or extend the frozen frame.
        with growing.open("ab") as fp:
            fp.write(remainder[cut:])
        final = wait(desk, lambda status: status["state"] == "complete")
        assert final["points"] == 1000
        return FAKE

    def picker(default):
        assert not lock.locked() and run.thread.is_alive()
        assert run.path.read_bytes() == original and default.endswith(".opju")
        with growing.open("ab") as fp:
            fp.write(remainder[:cut])
        status = wait(desk, lambda s: s["points"] > 28 and s["capture"]["waiting"])
        assert status["state"] == "running"
        return target

    monkeypatch.setattr(runtime, "unavailable", lambda: "no Orglab")
    monkeypatch.setattr(
        runtime.standalone_route,
        "_backend",
        lambda: SimpleNamespace(
            unavailable=lambda kind: "" if kind == "stage" else "variant not approved",
            validate=validate,
            encode=encode,
        ),
    )
    monkeypatch.setattr(runtime.subprocess, "run", lambda *_a, **_k: pytest.fail("COM appeared"))
    monkeypatch.setattr(dialogs, "select_destination", picker)
    profile = call(desk, "readExportPreferences")
    assert profile["stageOpju"]["available"] and profile["stageOpju"]["backend"] == "standalone"
    assert "opju" not in profile["available"] and not profile["relatedOpju"]["available"]
    reply = call(desk, "exportStageFigure", request)
    assert reply["state"] == STAGE and reply["counts"] == [28]
    assert target.read_bytes() == FAKE and len(checked) == 1
    complete = sessions.load(run.path)[0][0][1]
    for raw, full in zip(figure.items[0][1][1:3], complete[1:3], strict=True):
        np.testing.assert_array_equal(raw, full[:28])


def test_actual_unsupported_rendered_annotation_rejected_before_picker(desk, tmp_path, monkeypatch):
    _, _, started = setup_file(desk, tmp_path, monkeypatch, 65)
    frame(desk, started)
    figure = desk._stage_figures[-1]
    labels, rows, _ = figure.result
    x, y = (float(a[4]) for a in rows[0][1:3])
    draft = dict(
        started["options"],
        paper={
            "annotations": {
                "labels": list(labels),
                "items": [{"text": "Sample", "color": "#1f405f", "x": x, "y": y, "dx": 0.1, "dy": 0.1}],
            }
        },
    )
    call(desk, "configureLive", {"ids": started["ids"], "o": draft})
    request = dict(frame(desk, started), format="opju")
    run = desk._session
    original = run.path.read_bytes()
    monkeypatch.setattr(runtime, "unavailable", lambda: "")
    monkeypatch.setattr(
        dialogs, "select_destination", lambda _: pytest.fail("unsupported artist opened picker")
    )
    monkeypatch.setattr(
        runtime.subprocess, "run", lambda *_a, **_k: pytest.fail("unsupported artist called worker")
    )
    result = desk.call("exportStageFigure", request)
    assert not result["ok"] and result["error"].startswith(origin_export.PREFLIGHT)
    assert "标注" in result["error"]
    assert run.thread.is_alive() and run.path.read_bytes() == original and not run.stop.is_set()


def test_planned_hours_native_view_does_not_relabel_original_seconds(desk, tmp_path, monkeypatch):
    channel = Channel(
        method="i-t",
        mode=2,
        length=7200,
        full_scale=10,
        adc_zero=0,
        adc_gain=1,
        overflow_at=9.8,
        interval=1,
        positive="anodic",
        sensitivity=1e-6,
    )
    growing = tmp_path / "long.vlrx"
    growing.write_bytes(
        header(channel, {}, "synthetic") + pack(np.array([32770, 32780, 32800], "<u2").tobytes())
    )
    monkeypatch.setattr(dialogs, "open_file", lambda *_: growing)
    started = call(desk, "captureStart", parameters(desk, "file", follow=True))
    info = wait(desk, lambda s: s["points"] == 3 and s["capture"]["waiting"])
    assert info["frame"][-1]["x"] == [0, 7200] and info["frame"][-1]["timeAxis"]["unit"] == "h"
    target = tmp_path / "hours.opju"
    monkeypatch.setattr(dialogs, "select_destination", lambda _: target)
    monkeypatch.setattr(runtime, "unavailable", lambda: "")

    def worker(args, **_kwargs):
        folder = Path(args[-1])
        sheet = transfer.read(folder)
        assert sheet["Raw"][0][0] == "t/s"
        assert sheet["Plot"][0][0] == "Time (h)" and sheet["Results"][0][0] == "Time (h)"
        np.testing.assert_array_equal(sheet["Raw"][0][-1], [1, 2, 3])
        for key in ("Plot", "Results"):
            np.testing.assert_allclose(sheet[key][0][-1], np.array([1, 2, 3]) / 3600)
        table = dict(zip(sheet["View"][1][-1], sheet["View"][0][-1], strict=True))
        assert (table["xmin"], table["xmax"]) == (0, 2)
        (folder / "figure.opju").write_bytes(FAKE)
        return SimpleNamespace(returncode=0, stderr="")

    monkeypatch.setattr(runtime.subprocess, "run", worker)
    call(
        desk,
        "exportStageFigure",
        {"record": started["record"], "frame": info["stageFigure"]["token"], "format": "opju"},
    )
    assert desk._session.thread.is_alive() and not desk._session.stop.is_set()


def test_stage_menu_opju_is_first_explicit_choice_and_never_falls_back():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js required")
    path = Path(__file__).resolve().parents[2] / "voltlab/ui/scripts/workflow/live.js"
    subprocess.run(
        [
            node,
            "-e",
            """
        const assert=require('node:assert/strict'), fs=require('node:fs'), vm=require('node:vm')
        let calls=[], messages=[], modal, english=false, reject=false
        const buttons=Object.fromEntries(['png','svg','pdf','xlsx','preferredExport'].map(k=>[k,{}]))
        const plot={complete:true,naturalWidth:900,getAttribute:()=> 'current'}
        const box={close:()=>{modal=null}}
        const ctx=vm.createContext({playing:true,signalInput:{active:true,record:'live.vlt'},
          $:id=>({...buttons,plot,box,selection:{hidden:true}})[id],
          hand:{busy:()=>false},plotNav:{dragging:()=>false},uiLanguage:{label:(zh,en)=>english?en:zh},
          el:(tag,text)=>({tag,text}),btn:(text,action)=>({tag:'button',text,action}),
          dialog:(title,nodes)=>{modal={title,nodes}},status:msg=>messages.push(msg),
          api:async(cmd,p)=>{calls.push([cmd,p]);if(reject)throw Error('OPJU preflight rejected');return {counts:[28],path:'phase.opju'}}})
        vm.runInContext(fs.readFileSync(process.argv[1], 'utf8'),ctx)
        vm.runInContext('stageFigure={record:"live.vlt",token:"shown",src:"current"};refreshStageFigureButtons()',ctx)
        function open(){vm.runInContext('stageFigureDialog()',ctx);return modal.nodes.filter(n=>n.tag==='button')[0]}
        ;(async()=>{
          let opju=open();assert.match(opju.text,/阶段 OPJU/)
          reject=true;await assert.rejects(opju.action(), /preflight rejected/)
          assert.equal(calls.length,1);assert.equal(calls[0][0],'exportStageFigure');assert.equal(calls[0][1].format,'opju')
          assert.equal(calls[0][1].frame,'shown');assert(!buttons.preferredExport.disabled)
          english=true;reject=false;opju=open();assert.match(opju.text,/Stage OPJU/)
          await opju.action();assert.equal(calls.length,2);assert.equal(calls[1][1].format,'opju')
          assert.match(messages[0],/Allow project events/);assert(!buttons.preferredExport.disabled)
          for(const [title,format] of [['Stage SVG','svg'],['Stage PDF','pdf']]){
            open();let button=modal.nodes.find(n=>n.tag==='button'&&n.text.includes(title))
            assert(button);await button.action();assert.equal(calls.at(-1)[1].format,format)
          }
          assert.equal(calls.length,4)
        })().catch(e=>{console.error(e);process.exitCode=1})
        """,
            str(path),
        ],
        check=True,
        timeout=15,
    )
