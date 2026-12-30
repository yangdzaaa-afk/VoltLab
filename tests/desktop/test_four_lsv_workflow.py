"""One continuous, instrument-free researcher workflow across the real desktop bridge."""

import json
import re
import shutil
import subprocess
from copy import deepcopy
from io import BytesIO
from pathlib import Path

import numpy as np
import pytest
from openpyxl import load_workbook

from tests.desktop.test_projects import host as host
from tests.fixtures.projects import plan, state
from voltlab.desktop import dialogs
from voltlab.desktop.controllers import capture
from voltlab.experiments.station import reference_offset
from voltlab.formats import portable_csv
from voltlab.reporting.origin import runtime, sheets
from voltlab.workflow import sessions, worklist


def call(api, action, payload=None):
    reply = api.call(action, payload)
    assert reply["ok"], (action, reply)
    return reply["value"]


def read_finished(api, start):
    api._session.thread.join(8)
    assert not api._session.thread.is_alive()
    end = call(api, "poll", {})
    assert end["state"] == "complete" and end["error"] == ""
    assert end["record"] == start["record"]
    assert end["library"]["ids"] == start["ids"]
    assert end["frame"] and len(end["frame"][-1]["traces"]) == 1
    return end


def ui_default_name(files, queue=(), method="lsv"):
    """Run the actual desktop JavaScript name allocator against current Api rows."""
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is needed for actual desktop default-name generation")
    source = Path(__file__).resolve().parents[2] / "voltlab/ui/scripts/shell/state.js"
    return subprocess.check_output(
        [
            node,
            "-e",
            """
        const fs = require('node:fs'), vm = require('node:vm')
        const ctx = vm.createContext({input: JSON.parse(process.argv[2])})
        vm.runInContext(fs.readFileSync(process.argv[1], 'utf8'), ctx)
        vm.runInContext('files = input.files; queue = input.queue; codes = {lsv: "LSV", cv: "CV", it: "i-t"}; tech = input.method', ctx)
        console.log(vm.runInContext('nextPlanName()', ctx))
        """,
            str(source),
            json.dumps(dict(files=files, queue=queue, method=method), ensure_ascii=False),
        ],
        text=True,
        timeout=10,
    ).strip()


def test_four_lsv_from_blank_conditions_to_reopened_exports(host, monkeypatch, tmp_path):
    home = tmp_path / "Sessions"
    monkeypatch.setattr(sessions, "home", lambda: home)

    def no_io(*args, **kwargs):
        pytest.fail("synthetic acceptance must not open an instrument or remote connection")

    monkeypatch.setattr(capture, "candidates", no_io)
    monkeypatch.setattr(capture.station, "configured", no_io)
    api = host.create()
    a = plan("lsv")
    a.update(name=ui_default_name(api._list()), basis="raw", ref={}, area="")
    assert a["name"] == "LSV-1"
    assert call(api, "readPlanConditions") is None
    call(api, "confirmPlanConditions", {key: a[key] for key in ("basis", "ref", "area")})
    opts = dict(mode="raw", conditionMode="recorded", paper={"unit": "mA", "font": "DejaVu Sans"})
    inspected = call(api, "captureInspect", {"source": "sweeps", "row": a})
    first = call(api, "captureStart", dict(token=inspected["token"], channel=0, seconds=0, options=opts))
    assert first["ids"] == [0]
    assert first["options"]["basis"] == "original" and first["options"]["area"] == ""
    read_finished(api, first)
    assert api._items[0][0].metadata["测量条件"] == {"basis": "original", "area": "", "ref": {}}
    first_file = home / first["record"]
    first_bytes = first_file.read_bytes()
    first_result = call(api, "preview", dict(ids=[0], o=deepcopy(opts)))
    assert len(first_result[-1]["traces"]) == 1
    assert first_result[-1]["traces"][0]["defaultLabel"] == "LSV-1"
    assert first_result[-1]["checks"]  # missing conditions remain visible
    np.testing.assert_array_equal(api._chart[0][0][1], api._items[0][1][1])
    np.testing.assert_allclose(api._chart[0][0][2], api._items[0][1][2] * 1000)

    # Last explicitly confirmed conditions survive another window, but do not
    # retroactively populate the first recording. The next three runs are one
    # actual sequence; RHE inputs are transformed into raw setpoints.
    saved = call(
        api,
        "confirmPlanConditions",
        {
            "basis": "rhe",
            "ref": {"kind": "ags", "ph": "7", "temp": "25", "offset": ""},
            "area": "0.2",
        },
    )
    other = host.create()
    assert call(other, "readPlanConditions") == saved
    rows = []
    for i, rate in enumerate((20, 50, 100), 2):
        row = deepcopy(a)
        row.update({key: saved[key] for key in ("basis", "ref", "area")})
        row["name"] = ui_default_name(api._list(), rows)
        assert row["name"] == f"LSV-{i}"
        # Same overlapping potential region as the first once converted.
        row["fields"].update(ei="0.8", ef="1.3", v=str(rate))
        rows.append(row)
    reviewed = call(api, "trialReview", dict(rows=rows, title="Three repeat scans", options=opts))
    key = {"key": reviewed["key"]}
    call(api, "batchConfirm", dict(key, modes=["raw"] * 3))
    records = [first["record"]]
    offset = reference_offset(rows[0])
    for i, row in enumerate(rows, 1):
        reply = call(api, "trialNext", dict(key, seconds=0))
        assert reply["ids"] == [i]
        end = read_finished(api, reply)
        assert end["library"]["files"][-1][4] == "LSV"
        assert end["library"]["files"][-1][-1]["sample"] == row["name"]
        finished = call(api, "batchFinish", key)
        assert finished["done"] == i and not finished["error"]
        assert len(api._items) == i + 1  # library grows, display selects only current
        records.append(reply["record"])
        name, raw = api._items[-1]
        assert name.metadata["测量条件"]["area"] == "0.2"
        assert raw[1][0] == pytest.approx(0.8 - offset, abs=1e-7)
        single = call(api, "preview", dict(ids=[i], o=deepcopy(opts)))
        assert single[-1]["traces"][0]["defaultLabel"] == f"LSV-{i + 1}"
        np.testing.assert_allclose(api._chart[0][0][1], raw[1] + offset)
        np.testing.assert_allclose(api._chart[0][0][2], raw[2] * 1000 / 0.2)
        assert first_file.read_bytes() == first_bytes
    assert finished["state"] == "complete"
    assert len(set(records)) == 4
    assert ui_default_name(api._list()) == "LSV-5"
    assert ui_default_name(api._list(), method="cv") == "CV-1"
    assert all(re.fullmatch(r"\d{8}-\d{6}-[0-9a-f]+\.vlt", f) for f in records)
    assert [step["file"] for step in worklist.load(key["key"])["steps"]] == records[1:]
    original = [deepcopy(item) for item in api._items]
    file_bytes = {f: (home / f).read_bytes() for f in records}
    for f, item in zip(records, original, strict=True):
        curves, _, status = sessions.load(home / f)
        assert len(curves) == 1 and status == "complete"
        assert str(curves[0][0]) == str(item[0])
        np.testing.assert_array_equal(curves[0][1][1], item[1][1])
        np.testing.assert_array_equal(curves[0][1][2], item[1][2])

    # Four-curve comparison: first has no reference or area, so choose raw
    # units initially, then explicitly confirm common analytic conditions.
    ids = list(range(4))
    report = call(api, "metadata", dict(ids=ids))
    assert report["plot"]["settings"] == dict(basis="original", area="")
    fallback = call(api, "preview", dict(ids=ids, o=deepcopy(opts)))
    assert len(fallback[-1]["traces"]) == 4 and fallback[-1]["checks"]
    graph_options = dict(
        opts,
        conditionMode="confirmed",
        basis="raw",
        ref=saved["ref"],
        area=saved["area"],
        paper=dict(opts["paper"], xmin=0.84, xmax=1.16, legend="on"),
    )
    overlay = call(api, "preview", dict(ids=ids, o=deepcopy(graph_options)))
    assert len(overlay[-1]["traces"]) == 4
    assert [t["defaultLabel"] for t in overlay[-1]["traces"]] == [f"LSV-{i}" for i in range(1, 5)]
    assert overlay[-1]["x"] == pytest.approx([0.84, 1.16])
    assert any("未被补写" in warning for warning in overlay[-1]["checks"])
    for plotted, (_, raw) in zip(api._chart[0], original, strict=True):
        np.testing.assert_allclose(plotted[1], raw[1] + offset)
        np.testing.assert_allclose(plotted[2], raw[2] * 1000 / 0.2)

    # Freeze and validate the actual OPJU writer's worksheet contract, not a
    # fake native project. Linux cannot run the real Orglab/Origin worker.
    spec = {}
    monkeypatch.setattr(runtime, "unavailable", lambda: "")
    select_destination = dialogs.select_destination
    monkeypatch.setattr(dialogs, "select_destination", lambda _: tmp_path / "four.opju")

    def inspect_contract(candidate):
        spec.update(candidate)
        runtime.validate(candidate)
        return b"test-only; not an OPJU file"

    monkeypatch.setattr(runtime, "encode", inspect_contract)
    call(api, "opju", dict(ids=ids, o=deepcopy(graph_options)))
    assert len(spec["native"]["lines"]) == 4
    assert spec["native"]["x"]["limits"] == pytest.approx([0.84, 1.16])
    assert spec["metadata"]["partial"] is False
    assert {"Plot", "Raw", "Results", "Record", "Fit", "View", "Style", "Text"} <= set(
        sheets.sheets(spec)
    )
    assert len(spec["raw"]) == len(spec["result"]) == 4
    for raw_table, result_table, (_, raw) in zip(spec["raw"], spec["result"], original, strict=True):
        np.testing.assert_array_equal(raw_table[2][0], raw[1])
        np.testing.assert_array_equal(raw_table[2][1], raw[2])
        np.testing.assert_allclose(result_table[2][0], raw[1] + offset)
        np.testing.assert_allclose(result_table[2][1], raw[2] * 1000 / 0.2)
    (tmp_path / "four.opju").unlink()  # must not retain a fake OPJU artifact
    monkeypatch.setattr(dialogs, "select_destination", select_destination)

    # Raw CSVs and XLSX exported from the zoomed view retain all original
    # rows and condition metadata. Reopen the four CSVs through the real bridge.
    monkeypatch.setattr(dialogs, "save_as", lambda _, data: data)
    csv_paths = []
    for i in ids:
        data = call(api, "csv", dict(ids=ids, index=i, o=deepcopy(graph_options)))
        path = tmp_path / f"LSV-{i + 1}.csv"
        path.write_bytes(data)
        csv_paths.append(path)
        restored_name, restored = portable_csv.read(path)[0]
        np.testing.assert_array_equal(restored[1], original[i][1][1])
        np.testing.assert_array_equal(restored[2], original[i][1][2])
        assert restored_name.metadata["测量条件"] == original[i][0].metadata["测量条件"]
    book = load_workbook(
        BytesIO(call(api, "xlsx", dict(ids=ids, o=deepcopy(graph_options)))), read_only=True
    )
    try:
        for i, (_, raw) in enumerate(original, 1):
            table = list(book[f"原始{i}"].values)
            assert table[1][:2] == ("E/V", "I/A")
            np.testing.assert_allclose([r[:2] for r in table[2:]], np.column_stack(raw[1:3]), rtol=1e-12)
            table = list(book[f"结果{i}"].values)
            assert len(table) == len(raw[1]) + 2
            np.testing.assert_allclose([r[0] for r in table[2:]], raw[1] + offset)
    finally:
        book.close()

    open_files = dialogs.open_files
    monkeypatch.setattr(dialogs, "open_files", lambda *args, **kwargs: csv_paths)
    reopened, errors = call(other, "open")
    assert len(reopened) == 4 and errors == []
    monkeypatch.setattr(dialogs, "open_files", open_files)
    before = call(other, "metadata", dict(ids=ids))
    assert before["plot"]["settings"] == dict(basis="original", area="")
    # Save an independent A-window analysis draft without applying it to B or
    # rewriting the raw VLT/CSV inputs; reopen the actual project state.
    a_state = state(4)
    a_state.update(
        selection=ids,
        options={"mode": "raw", "basis": "raw", "currentSign": "record"},
        styles={"wave": {}, "curve": {k: str(v) for k, v in graph_options["paper"].items()}},
        analysisConditions=[
            [
                "0,1,2,3",
                {
                    "basis": "raw",
                    "ref": saved["ref"],
                    "area": saved["area"],
                    "conditionMode": "confirmed",
                },
            ]
        ],
        recipes=[
            ["0", {"original": False, "steps": [{"op": "multiply", "value": 3}], "undo": [], "redo": []}]
        ],
    )
    api._window.path = tmp_path / "A-draft.vlproj"
    call(api, "projectChanged", True)
    call(api, "projectSave", a_state)
    assert call(other, "metadata", dict(ids=ids)) == before
    assert not other._dirty
    api._window.path = tmp_path / "A-draft.vlproj"
    call(api, "projectOpen")
    third = host._windows[3]
    assert call(third, "projectBoot")["state"] == a_state
    for f, payload in file_bytes.items():
        assert (home / f).read_bytes() == payload


def test_trial_title_and_archive_filename_follow_exact_record_not_duplicate_sample(
    host, monkeypatch, tmp_path
):
    """An archive label changes presentation only, including a fresh VLT open."""
    home = tmp_path / "Sessions"
    monkeypatch.setattr(sessions, "home", lambda: home)
    api = host.create()
    row = plan("lsv")
    row.update(name="duplicate", basis="raw", area="", ref={})
    opts = {"mode": "raw", "conditionMode": "recorded", "paper": {"unit": "mA"}}
    records = []
    for i in range(2):
        inspected = call(api, "captureInspect", {"source": "sweeps", "row": row})
        start = call(
            api, "captureStart", dict(token=inspected["token"], channel=0, seconds=0, options=opts)
        )
        end = read_finished(api, start)
        assert end["frame"][-1]["traces"][0]["defaultLabel"] == "duplicate"
        records.append(start["record"])
    before = deepcopy(api._items)
    result = call(api, "preview", {"ids": [0, 1], "o": deepcopy(opts)})
    assert [t["defaultLabel"] for t in result[-1]["traces"]] == ["duplicate", "duplicate (2)"]
    second_bytes = (home / records[1]).read_bytes()
    target = tmp_path / "Chosen-sample.vlt"
    monkeypatch.setattr(dialogs, "select_destination", lambda _: target)
    receipt = call(api, "archiveRecord", {"file": records[0]})
    assert receipt["moved"] and target.exists() and not (home / records[0]).exists()
    result = call(api, "preview", {"ids": [0, 1], "o": deepcopy(opts)})
    assert [t["defaultLabel"] for t in result[-1]["traces"]] == ["Chosen-sample", "duplicate"]
    assert [str(n) for n, _ in api._items] == [str(n) for n, _ in before]
    for current, previous in zip(api._items, before, strict=True):
        np.testing.assert_array_equal(current[1][1], previous[1][1])
        np.testing.assert_array_equal(current[1][2], previous[1][2])
    assert (home / records[1]).read_bytes() == second_bytes
    original_name, original_data = sessions.load(target)[0][0]
    assert original_name.metadata == before[0][0].metadata
    np.testing.assert_array_equal(original_data[1], before[0][1][1])
    reopened = host.create()
    (_, ids), _, status = call(reopened, "restore", records[0])
    assert status == "complete"
    result = call(reopened, "preview", {"ids": ids, "o": deepcopy(opts)})
    assert result[-1]["traces"][0]["defaultLabel"] == "Chosen-sample"


def test_default_name_editor_protects_manual_input_and_method_sequences():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is needed for the real name editor")
    source = Path(__file__).resolve().parents[2] / "voltlab/ui/scripts/shell/state.js"
    subprocess.run(
        [
            node,
            "-e",
            """
            const fs = require('node:fs'), vm = require('node:vm'), assert = require('node:assert/strict')
            const field = {value:'CV-1'}
            const ctx = vm.createContext({assert, $: () => field})
            vm.runInContext(fs.readFileSync(process.argv[1], 'utf8'), ctx)
            vm.runInContext(`
              codes = {lsv:'LSV', cv:'CV', it:'i-t'}
              tech = 'lsv'
              setPlanName(nextPlanName(), true)
              assert.equal(refreshPlanName(), 'LSV-1')
              files = [['ignored · raw', 'E', 500, 50, 'LSV', 'trial', {sample:'LSV-1'}]]
              assert.equal(refreshPlanName(), 'LSV-2')
              queue = [{tech:'lsv',name:'LSV-2'}]
              assert.equal(refreshPlanName(), 'LSV-3')
              assert.equal(nextPlanName(tech,[{tech:'lsv',name:'LSV-3'}]), 'LSV-4')
              setPlanName('catalyst A')
              files.push(['LSV-3.bin','E',500,50,'LSV'])
              assert.equal(refreshPlanName(),'catalyst A')
              assert.equal(nextPlanName('cv'),'CV-1')
              assert.equal(nextPlanName('it'),'i-t-1')
              $('name').value=''
              assert.equal(refreshPlanName(),'LSV-4')
              // A queued experiment already has a fixed identity.
              edit = 0
              setPlanName('LSV-2')
              assert.equal(refreshPlanName(),'LSV-2')
            `,ctx)
            """,
            str(source),
        ],
        check=True,
        timeout=10,
    )
