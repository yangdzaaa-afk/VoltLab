"""Live finish and reopened history use one source of completeness evidence."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.desktop import test_capture, test_we1_live
from tests.desktop.test_capture import call, setup_file, wait
from tests.desktop.test_record_quality import make_record
from tests.fixtures.we1 import saved_driver, simulate, synthetic
from voltlab.acquisition import we1_check
from voltlab.workflow import sessions

desk = test_capture.desk
we1_api = test_we1_live.api


def test_terminal_it_status_survives_reopen_and_preserves_original_data(desk, tmp_path, monkeypatch):
    path, remainder, start = setup_file(desk, tmp_path, monkeypatch, 65)
    running = wait(desk, lambda s: s["points"] == 28 and s["capture"]["waiting"])
    assert "recordSummary" not in running
    with path.open("ab") as fp:
        fp.write(remainder)
    final = wait(desk, lambda s: s["state"] == "complete")
    record = desk._session.path
    old = record.read_bytes()
    summary = final["recordSummary"]
    assert summary == sessions.describe(record)
    assert summary["state"] == "complete" and summary["points"] == 1000
    assert summary["integrity"]["plan"] == "matched"
    reopened = call(desk, "restore", start["record"])
    assert reopened[2] == "complete" and reopened[0][0][reopened[0][1][0]][2] == 1000
    assert record.read_bytes() == old


def test_variable_psa_end_never_uses_observed_count_as_planned(we1_api, monkeypatch):
    trace = synthetic(simulate(monkeypatch), "PSA")
    monkeypatch.setattr(we1_check, "acquire", saved_driver(trace))
    started = call(we1_api, "instrumentWe1Start", dict(test_we1_live.PAYLOAD, method="PSA"))
    run = we1_api._session
    run.thread.join(4)
    assert not run.thread.is_alive()
    final = call(we1_api, "poll")
    assert final["state"] == "complete"
    row = final["recordSummary"]
    assert row == sessions.describe(run.path)
    assert row["integrity"]["plan"] == "variable" and row["expected"] is None
    assert row["integrity"]["device"] == {"exit": "sent", "port": "closed"}
    entries = call(we1_api, "recordings")
    assert len(entries) == 1
    assert all(
        entries[0][key] == row[key] for key in ("file", "state", "points", "expected", "integrity")
    )
    assert call(we1_api, "restore", started["record"])[2] == "complete"


def test_terminal_summary_read_failure_keeps_published_data(desk, tmp_path, monkeypatch):
    path, remainder, _ = setup_file(desk, tmp_path, monkeypatch, 65)
    wait(desk, lambda s: s["points"] == 28 and s["capture"]["waiting"])

    def unavailable(_):
        raise OSError("不可读")

    monkeypatch.setattr(sessions, "describe", unavailable)
    with path.open("ab") as fp:
        fp.write(remainder)
    final = wait(desk, lambda s: s["state"] == "complete")
    assert final["points"] == 1000 and final["library"]["ids"]
    assert "recordSummary" not in final and "无法核对" in final["recordSummaryIssue"]
    assert sessions.load(desk._session.path)[2] == "complete"


def test_actual_terminal_ui_formatter_matches_history_partial_and_unknown(tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js required")
    short = sessions.describe(
        make_record(
            tmp_path / "14-of-21.vlt", [14], [21], infos=[{"端口关闭": True, "退出序列": "未发送"}]
        )
    )
    unknown = sessions.describe(make_record(tmp_path / "no-plan.vlt", [14], [None]))
    matched = sessions.describe(
        make_record(tmp_path / "full.vlt", [21], [21], infos=[{"端口关闭": True, "退出序列": "已发送"}])
    )
    base = Path(__file__).resolve().parents[2] / "voltlab/ui/scripts/workflow"
    subprocess.run(
        [
            node,
            "-e",
            r"""
        const assert = require('node:assert/strict'), vm = require('node:vm'), fs = require('node:fs')
        const rows=JSON.parse(fs.readFileSync(0,'utf8'))
        const ctx=vm.createContext({rows})
        for (const p of process.argv.slice(1)) vm.runInContext(fs.readFileSync(p,'utf8'),ctx)
        const results=vm.runInContext(`rows.map(row=>({
          terminal: terminalMeasurementText({state:'complete',recordSummary:row}),
          history: recordBrowser.badgeText(row),
          device: recordBrowser.deviceQuality(row)
        }))`,ctx)
        assert.match(results[0].terminal.text,/流程已结束.*点数不足计划.*14 \/ 21 点.*退出未确认/)
        assert.match(results[0].terminal.detail,/退出未确认.*端口已关闭/)
        assert.match(results[1].terminal.text,/计划点数未记录/)
        assert.match(results[2].terminal.text,/点数符合计划.*21 \/ 21 点/)
        assert.equal(results[0].terminal.review,true)
        assert.equal(results[1].terminal.review,true)
        assert.equal(results[2].terminal.review,false)
        for (const x of results) {
          assert.ok(x.terminal.text.startsWith(x.history))
          assert.equal(x.terminal.detail,x.device)
          assert.doesNotMatch(x.terminal.text,/已收齐/)
        }
        const missing=vm.runInContext("terminalMeasurementText({state:'complete', recordSummaryIssue:'读取失败'})",ctx)
        assert.match(missing.text,/完整性待核对/)
        assert.equal(missing.detail,'读取失败')
        """,
            *[str(base / filename) for filename in ("live.js", "record_browser.js", "stream.js")],
        ],
        input=json.dumps([short, unknown, matched], ensure_ascii=False),
        text=True,
        check=True,
        timeout=15,
    )
