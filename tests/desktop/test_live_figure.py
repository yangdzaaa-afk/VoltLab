"""Live stage exports bind the rendered committed frame and never stop acquisition."""

import io
import json
import re
import shutil
import subprocess
import time
import xml.etree.ElementTree as ET
import zlib
from pathlib import Path

import numpy as np
import pytest
from openpyxl import load_workbook
from PIL import Image

from tests.desktop import test_capture
from tests.desktop.test_capture import call, setup_file, wait
from voltlab.desktop import dialogs
from voltlab.desktop.app import lock
from voltlab.desktop.controllers import live_figure
from voltlab.formats import portable_csv
from voltlab.workflow import sessions
from voltlab.workflow.live_snapshot import STAGE

desk = test_capture.desk


def frame(desk, started):
    info = wait(desk, lambda s: s["points"] == 28 and s["capture"]["waiting"])
    assert info["frame"] and info["stageFigure"]["counts"] == [28]
    return dict(record=started["record"], frame=info["stageFigure"]["token"], format="csv")


@pytest.mark.parametrize("fmt", ["csv", "xlsx", "png", "svg", "pdf"])
def test_exact_displayed_prefix_with_acquisition_completing_in_picker(desk, monkeypatch, tmp_path, fmt):
    growing, remainder, started = setup_file(desk, tmp_path, monkeypatch, 65)
    wait(desk, lambda s: s["points"] == 28 and s["capture"]["waiting"])
    # A current-density view, manually zoomed: no change to original V/A.
    draft = dict(started["options"], area=0.2, paper={"xmin": -0.7, "xmax": 0.5, "unit": "mA"})
    call(desk, "configureLive", {"ids": started["ids"], "o": draft})
    request = dict(frame(desk, started), format=fmt)
    selected = desk._stage_figures[-1]
    run = desk._session
    source_before = run.path.read_bytes()
    dest = tmp_path / ("stage." + fmt)

    def pick(default):
        assert not lock.locked(), "native picker must not hold global acquisition lock"
        assert "阶段" in default
        assert run.thread.is_alive() and not run.stop.is_set()
        # A future frame may be delivered after this click; the export must
        # still reflect the visible 28-point committed prefix.
        assert run.path.read_bytes() == source_before
        with growing.open("ab") as fp:
            fp.write(remainder)
        run.thread.join(5)
        assert run.state == "complete" and not run.stop.is_set()
        return dest

    monkeypatch.setattr(dialogs, "select_destination", pick)
    reply = call(desk, "exportStageFigure", request)
    assert reply["counts"] == [28] and reply["state"] == STAGE and reply["record"] == run.path.name
    end = call(desk, "poll")
    assert end["state"] == "complete" and end["points"] == 1000
    full = sessions.load(run.path)[0][0][1]
    raw = selected.items[0][1]
    np.testing.assert_array_equal(raw[1], full[1][:28])
    np.testing.assert_array_equal(raw[2], full[2][:28])
    assert end["draft"] and len(sessions.timeline(run.path)) == 1
    assert run.settings["area"] == draft["area"]
    assert not (tmp_path / "history" / dest.name).exists()
    assert not list(tmp_path.glob(".voltlab-*"))
    if fmt == "csv":
        name, data = portable_csv.read(dest)[0]
        assert name.metadata["数据范围"] == "导出片段"
        assert name.metadata["接收状态"] == STAGE
        np.testing.assert_array_equal(data[1], raw[1])
        np.testing.assert_array_equal(data[2], raw[2])
        for label, values in selected.items[0][0].source.items():
            np.testing.assert_array_equal(name.source[label], values[:28])
    elif fmt == "xlsx":
        wb = load_workbook(dest, read_only=True, data_only=True)
        summary = list(wb["分析记录"].values)
        assert STAGE in str(summary)
        assert started["record"] in str(summary)
        original = list(wb["原始1"].values)
        plotted = list(wb["结果1"].values)
        assert original[1][:2] == ("t/s", "I/A")
        np.testing.assert_allclose([x[0] for x in original[2:]], raw[1])
        np.testing.assert_allclose([x[1] for x in original[2:]], raw[2])
        row = selected.result[1][0]
        np.testing.assert_allclose([x[0] for x in plotted[2:]], row[1])
        np.testing.assert_allclose([x[1] for x in plotted[2:]], row[2])
        assert any(r[1] == "阶段快照" and r[2] is True for r in wb["采集条件"].values)
        wb.close()
    elif fmt == "svg":
        ns = "{http://www.w3.org/2000/svg}"
        actual = ET.parse(dest).getroot()
        description = json.loads(actual.find(ns + "desc").text)
        assert description == live_figure._description(selected)
        expected = ET.fromstring(
            live_figure.chart(selected.result, "svg", selected.options["paper"], selected.bounds)
        )

        def paths(root):
            return [(x.get("d"), x.get("style")) for x in root.iter(ns + "path")]

        assert paths(actual) and paths(actual) == paths(expected)
        assert not list(actual.iter(ns + "image"))
    elif fmt == "pdf":
        from matplotlib.backends.backend_pdf import pdfRepr

        content = dest.read_bytes()
        assert content.startswith(b"%PDF-") and b"/Subtype /Image" not in content
        desc = json.dumps(live_figure._description(selected), ensure_ascii=False)
        assert b"/Subject " + pdfRepr(desc) in content
        expected = live_figure.chart(selected.result, "pdf", selected.options["paper"], selected.bounds)

        def vector_stream(data):
            for body in re.findall(rb"stream\r?\n(.*?)\r?\nendstream", data, re.S):
                try:
                    decoded = zlib.decompress(body)
                except zlib.error:
                    decoded = body
                if b" m\n" in decoded and b" l\n" in decoded and b"S\n" in decoded:
                    return decoded
            pytest.fail("PDF contained no vector drawing stream")

        assert vector_stream(content) == vector_stream(expected)
        # Optional independent parser in the cloud environment; the above
        # metadata and vector assertions never depend on this extra package.
        try:
            from pypdf import PdfReader
        except ImportError:
            pass
        else:
            parsed = PdfReader(dest)
            assert len(parsed.pages) == 1 and json.loads(
                parsed.metadata.subject
            ) == live_figure._description(selected)
    else:
        with Image.open(dest) as actual:
            description = json.loads(actual.info["Description"])
            assert description["state"] == STAGE and description["points"] == [28]
            assert description["axes"]["x"] == selected.geometry["x"] == [-0.7, 0.5]
            expected = live_figure.chart(
                selected.result, "png", selected.options["paper"], selected.bounds
            )
            with Image.open(io.BytesIO(expected)) as original:
                np.testing.assert_array_equal(np.asarray(actual), np.asarray(original))


def test_stale_tokens_bad_format_and_cancel_never_touch_live_record(desk, monkeypatch, tmp_path):
    growing, remainder, started = setup_file(desk, tmp_path, monkeypatch, 65)
    request = frame(desk, started)
    run = desk._session
    before = run.path.read_bytes()
    monkeypatch.setattr(dialogs, "select_destination", lambda _: pytest.fail("invalid frame accepted"))
    for override in (
        {"record": "other.vlt"},
        {"frame": "unknown"},
        {"format": "unsupported"},
        {"format": []},
        {"extra": True},
    ):
        assert not desk.call("exportStageFigure", dict(request, **override))["ok"]
    call(desk, "configureLive", {"ids": started["ids"], "o": dict(started["options"], area=0.91)})
    assert not desk.call("exportStageFigure", request)["ok"]
    current = frame(desk, started)
    monkeypatch.setattr(dialogs, "select_destination", lambda _: None)
    assert call(desk, "exportStageFigure", current) is None
    assert run.thread.is_alive() and not run.stop.is_set()
    assert run.path.read_bytes() == before
    target = tmp_path / "collision.csv"
    target.write_bytes(b"already here")
    monkeypatch.setattr(dialogs, "select_destination", lambda _: target)
    assert not desk.call("exportStageFigure", current)["ok"]
    assert target.read_bytes() == b"already here"
    target = tmp_path / "race.csv"
    monkeypatch.setattr(dialogs, "select_destination", lambda _: target)
    publish = live_figure.publish

    def race(temp, destination):
        destination.write_bytes(b"another writer")
        return publish(temp, destination)

    monkeypatch.setattr(live_figure, "publish", race)
    assert not desk.call("exportStageFigure", current)["ok"]
    assert target.read_bytes() == b"another writer"
    assert not list(tmp_path.glob(".voltlab-*"))
    assert run.path.read_bytes() == before
    with growing.open("ab") as fp:
        fp.write(remainder)
    wait(desk, lambda s: s["state"] == "complete")
    assert desk._stage_figures is None


@pytest.mark.parametrize("fmt", ["svg", "pdf"])
def test_stage_vector_cancel_collision_and_render_failure_do_not_touch_acquisition(
    desk, tmp_path, monkeypatch, fmt
):
    growing, remainder, started = setup_file(desk, tmp_path, monkeypatch, 65)
    request = dict(frame(desk, started), format=fmt)
    run = desk._session
    source = run.path.read_bytes()
    target = tmp_path / ("existing." + fmt)
    bad = []

    def fail(*args):
        bad.append(args[-1])
        raise OSError("vector rendering failed")

    monkeypatch.setattr(live_figure, "_vector", fail)
    monkeypatch.setattr(dialogs, "select_destination", lambda _: None)
    assert call(desk, "exportStageFigure", request) is None and not bad
    target.write_bytes(b"already exists")
    monkeypatch.setattr(dialogs, "select_destination", lambda _: target)
    assert not desk.call("exportStageFigure", request)["ok"] and not bad
    assert target.read_bytes() == b"already exists"
    target.unlink()
    reply = desk.call("exportStageFigure", request)
    assert not reply["ok"] and "rendering failed" in reply["error"]
    assert bad == [fmt] and not target.exists() and not list(tmp_path.glob(".voltlab-*"))
    assert run.thread.is_alive() and not run.stop.is_set() and run.path.read_bytes() == source
    with growing.open("ab") as fp:
        fp.write(remainder)
    assert wait(desk, lambda s: s["state"] == "complete")["points"] == 1000


def test_cache_bounded_and_retains_previous_same_revision_frame(desk, monkeypatch, tmp_path):
    growing, remainder, started = setup_file(desk, tmp_path, monkeypatch, 65)
    first = frame(desk, started)
    second = frame(desk, started)
    # A poll with no UI acknowledgment can return the same sample count
    # again, but permits an already clicked previous frame.
    assert first["frame"] != second["frame"]
    dest = tmp_path / "previous.csv"
    monkeypatch.setattr(dialogs, "select_destination", lambda _: dest)
    assert call(desk, "exportStageFigure", first)["counts"] == [28]
    third = frame(desk, started)
    assert len(desk._stage_figures) == 2
    assert third["frame"] != second["frame"]
    assert not desk.call("exportStageFigure", first)["ok"]


def test_previous_presented_frame_does_not_include_new_committed_prefix(desk, monkeypatch, tmp_path):
    growing, remainder, started = setup_file(desk, tmp_path, monkeypatch, 65)
    request = frame(desk, started)
    run = desk._session
    # Unlike the picker race, these points arrive before the click but after
    # the user's displayed frame. The next background poll must not substitute
    # them into that frame's export.
    cut = len(remainder) // 3
    with growing.open("ab") as fp:
        fp.write(remainder[:cut])
    deadline = time.monotonic() + 5
    while run.counts[0] == 28 and time.monotonic() < deadline:
        time.sleep(0.01)
    assert run.counts[0] > 28 and run.state == "running", (run.counts, run.message)
    next_frame = call(desk, "poll", {"points": 28, "revision": 0})
    assert next_frame["stageFigure"]["counts"][0] > 28
    target = tmp_path / "visible.csv"
    monkeypatch.setattr(dialogs, "select_destination", lambda _: target)
    assert call(desk, "exportStageFigure", request)["counts"] == [28]
    assert len(portable_csv.read(target)[0][1][1]) == 28
    with growing.open("ab") as fp:
        fp.write(remainder[cut:])
    assert wait(desk, lambda s: s["state"] == "complete")["points"] == 1000


def test_js_only_exports_presented_loaded_frame_and_not_inflight_changes():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js required")
    path = Path(__file__).resolve().parents[2] / "voltlab/ui/scripts/workflow/live.js"
    subprocess.run(
        [
            node,
            "-e",
            """
            const assert = require('node:assert/strict')
            const fs = require('node:fs')
            const vm = require('node:vm')
            let calls = [], resolve
            const buttons = Object.fromEntries(['png','svg','pdf','xlsx','preferredExport'].map(k => [k, {disabled:true}]))
            const plot = {complete:false,naturalWidth:900,src:'current',getAttribute:() => plot.src}
            const ctx = vm.createContext({
              playing:true,signalInput:{active:true,record:'live.vlt'},
              $: id => ({ ...buttons, plot, selection:{hidden:true} })[id],
              hand:{busy:() => false}, plotNav:{dragging:() => false},
              status:()=>{}, api:(cmd,p)=>{calls.push([cmd,p]); return new Promise(ok=>{resolve=ok})},
            })
            vm.runInContext(fs.readFileSync(process.argv[1], 'utf8'), ctx)
            function set(src) { vm.runInContext('stageFigure={record:"live.vlt",token:"shown",src:"'+src+'"};refreshStageFigureButtons()',ctx) }
            async function save() { return vm.runInContext('exportVisibleStage("png")',ctx) }
            ;(async () => {
              set('current'); assert(buttons.png.disabled); assert(buttons.svg.disabled && buttons.pdf.disabled)
              await assert.rejects(save()); assert.equal(calls.length,0)
              plot.complete=true; set('current'); assert(!buttons.png.disabled); assert(!buttons.svg.disabled && !buttons.pdf.disabled)
              plot.src='new'; vm.runInContext('refreshStageFigureButtons()',ctx)
              assert(buttons.png.disabled); assert(buttons.svg.disabled && buttons.pdf.disabled); await assert.rejects(save()); assert.equal(calls.length,0)
              set('new'); const pending=save(); assert(buttons.png.disabled); assert(buttons.svg.disabled && buttons.pdf.disabled)
              assert.equal(calls[0][0], 'exportStageFigure')
              assert.equal(calls[0][1].record,'live.vlt')
              assert.equal(calls[0][1].frame,'shown')
              await assert.rejects(save()); assert.equal(calls.length,1)
              resolve(null); await pending; assert(!buttons.png.disabled); assert(!buttons.svg.disabled && !buttons.pdf.disabled)
              vm.runInContext('livePending=true;refreshStageFigureButtons()',ctx); assert(buttons.png.disabled); assert(buttons.svg.disabled && buttons.pdf.disabled)
            })().catch(e=>{console.error(e);process.exitCode=1})
            """,
            str(path),
        ],
        check=True,
        timeout=15,
    )


def test_planned_hours_export_does_not_relabel_raw_seconds(desk, tmp_path, monkeypatch):
    from tests.desktop.test_capture import parameters
    from voltlab.acquisition.decoders.adc import Channel
    from voltlab.acquisition.framing import header, pack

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
    assert info["frame"][-1]["x"] == [0, 7200]
    assert info["frame"][-1]["timeAxis"]["unit"] == "h"
    target = tmp_path / "hours.xlsx"
    monkeypatch.setattr(dialogs, "select_destination", lambda _: target)
    call(
        desk,
        "exportStageFigure",
        {"record": started["record"], "frame": info["stageFigure"]["token"], "format": "xlsx"},
    )
    wb = load_workbook(target, read_only=True, data_only=True)
    original = list(wb["原始1"].values)
    derived = list(wb["结果1"].values)
    assert original[1][0] == "t/s"
    assert derived[1][0] == "Time (h)"
    np.testing.assert_array_equal([r[0] for r in original[2:]], [1, 2, 3])
    np.testing.assert_allclose([r[0] for r in derived[2:]], np.array([1, 2, 3]) / 3600)
    wb.close()
    assert desk._session.thread.is_alive() and not desk._session.stop.is_set()
